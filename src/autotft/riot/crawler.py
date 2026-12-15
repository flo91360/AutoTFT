"""Collect recent ranked matches of players of every rank, from a minimum tier up, into the local store."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone

from autotft.config import (
    APEX_TIERS,
    DEFAULT_PLATFORMS,
    DOUBLE_UP,
    KEPT_QUEUES,
    LEAGUE_QUEUES,
    MODES,
    tiers_at_or_above,
)
from autotft.riot.client import RiotApiError, RiotClient
from autotft.riot.routing import region_for
from autotft.store.db import Store

log = logging.getLogger(__name__)
DIVISIONS = ("I", "II", "III", "IV")
RANKED_QUEUE = "RANKED_TFT"
MIN_KNOWN_RANKS = 4  # ranks known in a lobby before its elo band counts as settled (median of 8)


@dataclass
class CrawlOptions:
    platforms: Sequence[str] = DEFAULT_PLATFORMS
    min_tier: str = "GOLD"
    players_per_platform: int = 200
    matches_per_player: int = 10
    max_new_matches_per_platform: int = 1000
    since: datetime | None = None
    queue_ids: tuple[int, ...] = KEPT_QUEUES  # ranked and Double Up, each game stored with its queue
    double_up_share: float = 0.5  # players taken from the Double Up ladder, so Double Up gets games too
    set_number: int | None = None
    concurrency: int = 6
    rank_lookups_per_platform: int = 300  # TFT-LEAGUE-V1 reads of opponents' ranks, on the platform host
    focus_tier: str | None = None  # the player's own tier: its group and the next ones get more players

    def since_epoch(self) -> int:
        since = self.since or datetime.now(timezone.utc) - timedelta(days=10)
        return int(since.timestamp())


@dataclass
class PlatformReport:
    platform: str
    players: int = 0
    new_match_ids: int = 0
    fetched: int = 0
    kept: int = 0
    ranks_read: int = 0
    errors: list[str] = field(default_factory=list)


FOCUS_WEIGHT = 3  # players taken from the focus tier's group for one of the other groups
NEAR_WEIGHT = 2  # the groups just above and below it


def _interleave(groups: Sequence[Sequence[dict]], limit: int, weights: Sequence[int] | None = None) -> list[dict]:
    """``weights[i]`` entries of group ``i`` in turn (one each by default): shares in proportion to the
    weights, and a short group leaves its share to the others."""
    out: list[dict] = []
    weights = list(weights) if weights is not None else [1] * len(groups)
    queues = [(list(g), max(1, w), [0]) for g, w in zip(groups, weights) if g]
    while queues and len(out) < limit:
        for entry in list(queues):
            queue, weight, position = entry
            for _ in range(weight):
                if position[0] >= len(queue) or len(out) >= limit:
                    break
                out.append(queue[position[0]])
                position[0] += 1
            if position[0] >= len(queue):
                queues.remove(entry)
            if len(out) >= limit:
                break
    return out


def focus_weights(group_tiers: Sequence[Sequence[str]], focus_tier: str | None) -> list[int]:
    """More players near ``focus_tier``: its group weighs FOCUS_WEIGHT, the adjacent ones NEAR_WEIGHT."""
    focus = next((i for i, tiers in enumerate(group_tiers) if focus_tier and focus_tier.upper() in tiers), None)
    if focus is None:
        return [1] * len(group_tiers)
    return [FOCUS_WEIGHT if i == focus else NEAR_WEIGHT if abs(i - focus) == 1 else 1 for i in range(len(group_tiers))]


def _least_recent_first(players: list[dict], crawled: dict[str, int]) -> list[dict]:
    """Players never read first, then the ones read longest ago; the order is kept otherwise."""
    return sorted(players, key=lambda e: crawled.get(e.get("puuid") or "", 0))


async def _apex_players(client: RiotClient, platform: str, tiers: Sequence[str], limit: int) -> list[dict]:
    """Master and above together, best LP first: Challenger, then Grandmaster, then Master."""
    players: list[dict] = []
    for tier in tiers:
        if len(players) >= limit:
            break
        entries = await client.league_apex(platform, tier)
        players.extend(sorted(entries, key=lambda e: e.get("leaguePoints", 0), reverse=True))
    return players


async def _tier_players(client: RiotClient, platform: str, tier: str) -> list[dict]:
    """A tier's players across its divisions (I, II, III, IV in turn), from each division's first page."""
    divisions = []
    for division in DIVISIONS:
        entries = await client.league_entries(platform, tier, division, 1)
        for entry in entries:
            entry.setdefault("tier", tier)
        divisions.append(sorted(entries, key=lambda e: e.get("leaguePoints", 0), reverse=True))
    return _interleave(divisions, sum(len(d) for d in divisions))


DOUBLE_UP_TIERS = ("CHALLENGER", "GRANDMASTER", "MASTER", "DIAMOND")


async def collect_double_up_players(
    client: RiotClient, platform: str, limit: int, *, crawled: dict[str, int] | None = None
) -> list[dict]:
    """Players of the Double Up ladder, Diamond and up, whose games were read longest ago first.

    Only their puuids are used: their Double Up rank is never stored as a player's rank, the elo
    bands read every player's ranked tier."""
    if limit <= 0:
        return []
    queue = LEAGUE_QUEUES[DOUBLE_UP]
    groups: list[list[dict]] = []
    for tier in DOUBLE_UP_TIERS:
        try:
            if tier in APEX_TIERS:
                entries = await client.league_apex(platform, tier, queue=queue)
            else:
                entries = []
                for division in DIVISIONS:
                    entries += await client.league_entries(platform, tier, division, 1, queue=queue)
        except RiotApiError as exc:
            if exc.status in (401, 403):
                raise
            log.debug("%s: Double Up %s ladder not read: %s", platform, tier, exc)
            continue
        groups.append(sorted(entries, key=lambda e: e.get("leaguePoints", 0), reverse=True))
    if crawled:
        groups = [_least_recent_first(g, crawled) for g in groups]
    seen: set[str] = set()
    out: list[dict] = []
    for player in _interleave(groups, sum(len(g) for g in groups)):
        puuid = player.get("puuid")
        if puuid and puuid not in seen and len(out) < limit:
            seen.add(puuid)
            out.append({"puuid": puuid})
    return out


async def collect_players(
    client: RiotClient,
    platform: str,
    min_tier: str,
    limit: int,
    *,
    focus_tier: str | None = None,
    crawled: dict[str, int] | None = None,
) -> list[dict]:
    """Players of every rank from ``min_tier`` up, so each elo band gets its own games.

    Master and above count as one group (their lobbies mix), each tier below is a group
    of its own. The groups share ``limit`` (more for ``focus_tier`` and its neighbours) and
    the list takes from each group in turn, so a cap on new matches still covers every rank.
    Within a group, players whose games were read longest ago (``crawled``) come first, so
    successive runs reach new players instead of the same top of each ladder.
    """
    tiers = tiers_at_or_above(min_tier)
    apex = [t for t in tiers if t in APEX_TIERS]
    groups: list[list[dict]] = []
    group_tiers: list[list[str]] = []
    if apex:
        groups.append(await _apex_players(client, platform, apex, max(limit, 1000)))
        group_tiers.append(apex)
    for tier in tiers:
        if tier not in APEX_TIERS:
            groups.append(await _tier_players(client, platform, tier))
            group_tiers.append([tier])
    if crawled:
        groups = [_least_recent_first(g, crawled) for g in groups]
    players = _interleave(groups, limit, focus_weights(group_tiers, focus_tier))
    for entry in players:
        if not entry.get("puuid") and entry.get("summonerId"):
            summoner = await client.summoner_by_id(platform, entry["summonerId"])
            if summoner:
                entry["puuid"] = summoner.get("puuid")
    return [p for p in players if p.get("puuid")]


async def fill_lobby_ranks(
    client: RiotClient, store: Store, platform: str, *, set_number: int | None, budget: int
) -> int:
    """Read the rank of players in stored games until each has ``MIN_KNOWN_RANKS`` known, newest
    game first, within ``budget`` requests. Returns the requests made.

    The rank is the player's current one, read after the game, from the official ladder; it only
    sorts finished games into elo bands. An unranked player is remembered too, not asked again.
    """
    if budget <= 0:
        return 0
    known = store.known_players()
    lookups = 0
    for match_id in store.matches_short_of_ranks(platform.upper(), set_number, MIN_KNOWN_RANKS, budget):
        puuids = store.match_puuids(match_id)
        ranked = store.ranked_count(puuids)
        for puuid in puuids:
            if ranked >= MIN_KNOWN_RANKS or lookups >= budget:
                break
            if puuid in known or not puuid:
                continue
            try:
                entries = await client.league_by_puuid(platform, puuid)
            except RiotApiError as exc:
                if exc.status in (401, 403):
                    raise
                log.debug("%s: rank of a player not read: %s", platform, exc)
                entries = []
            lookups += 1
            entry = next((e for e in entries if e.get("queueType") == RANKED_QUEUE), None)
            store.upsert_players(platform, [{**(entry or {}), "puuid": puuid}])
            known.add(puuid)
            ranked += bool(entry and entry.get("tier"))
        if lookups >= budget:
            break
    return lookups


async def crawl_platform(client: RiotClient, store: Store, platform: str, options: CrawlOptions) -> PlatformReport:
    report = PlatformReport(platform)
    region = region_for(platform)
    players = await collect_players(
        client,
        platform,
        options.min_tier,
        options.players_per_platform,
        focus_tier=options.focus_tier,
        crawled=store.last_crawled(),
    )
    store.upsert_players(platform, players)
    log.info("%s: %d players at %s or above", platform, len(players), options.min_tier)
    if MODES[DOUBLE_UP] in options.queue_ids and options.double_up_share > 0:
        if options.set_number is not None:
            store.forget_skipped(MODES[DOUBLE_UP], options.set_number)
        wanted = max(1, round(options.players_per_platform * options.double_up_share))
        pairs = await collect_double_up_players(client, platform, wanted * 2, crawled=store.last_crawled())
        have = {p["puuid"] for p in players}
        pairs = [p for p in pairs if p["puuid"] not in have][:wanted]
        log.info("%s: %d Double Up players", platform, len(pairs))
        # Ranked players and Double Up players in turn, so a cap on new matches reaches both.
        players = _interleave([players, pairs], len(players) + len(pairs))
    report.players = len(players)

    since = options.since_epoch()
    queued: list[str] = []
    seen: set[str] = set()
    read: list[str] = []
    for player in players:
        if len(queued) >= options.max_new_matches_per_platform:
            break
        ids = await client.match_ids(region, player["puuid"], count=options.matches_per_player, start_time=since)
        read.append(player["puuid"])
        for match_id in ids:
            if match_id not in seen and not store.has_match(match_id):
                seen.add(match_id)
                queued.append(match_id)
    store.mark_crawled(read)
    queued = queued[: options.max_new_matches_per_platform]
    report.new_match_ids = len(queued)
    log.info("%s: %d new matches to fetch", platform, len(queued))

    semaphore = asyncio.Semaphore(max(1, options.concurrency))

    async def fetch(match_id: str) -> None:
        async with semaphore:
            try:
                match = await client.match(region, match_id)
            except RiotApiError as exc:
                if exc.status in (401, 403):
                    raise
                report.errors.append(f"{match_id}: {exc}")
                return
            if match is None:
                return
            report.fetched += 1
            if store.add_match(match, region, queue_id=options.queue_ids, set_number=options.set_number):
                report.kept += 1
            if report.fetched % 100 == 0:
                log.info("%s: %d/%d matches fetched", platform, report.fetched, len(queued))

    await asyncio.gather(*(fetch(m) for m in queued))
    report.ranks_read = await fill_lobby_ranks(
        client, store, platform, set_number=options.set_number, budget=options.rank_lookups_per_platform
    )
    if report.ranks_read:
        log.info("%s: read the rank of %d players in the stored games", platform, report.ranks_read)
    log.info("%s: done, %d matches kept", platform, report.kept)
    return report


# Servers that share a region share its budget: match data comes from the region's host, so
# EUNE takes a third of what EUW alone would read, and EUW keeps the rest.
PLATFORM_WEIGHT = {"eun1": 1}
DEFAULT_WEIGHT = 2


def platform_options(options: CrawlOptions) -> dict[str, CrawlOptions]:
    """Each platform's players and new matches: a region's budget split between its servers."""
    by_region: dict[str, list[str]] = {}
    for platform in options.platforms:
        by_region.setdefault(region_for(platform), []).append(platform)
    out: dict[str, CrawlOptions] = {}
    for platforms in by_region.values():
        total = sum(PLATFORM_WEIGHT.get(p, DEFAULT_WEIGHT) for p in platforms)
        for platform in platforms:
            share = PLATFORM_WEIGHT.get(platform, DEFAULT_WEIGHT) / total
            out[platform] = replace(
                options,
                players_per_platform=max(1, round(options.players_per_platform * share)),
                max_new_matches_per_platform=max(1, round(options.max_new_matches_per_platform * share)),
                rank_lookups_per_platform=options.rank_lookups_per_platform,  # league reads use each server's own host
            )
    return out


async def crawl(client: RiotClient, store: Store, options: CrawlOptions) -> list[PlatformReport]:
    """Crawl every platform concurrently; each region has its own rate limit, shared by its servers."""
    per_platform = platform_options(options)
    results = await asyncio.gather(
        *(crawl_platform(client, store, p, per_platform[p]) for p in options.platforms), return_exceptions=True
    )
    reports: list[PlatformReport] = []
    for platform, result in zip(options.platforms, results):
        if isinstance(result, BaseException):
            if isinstance(result, RiotApiError) and result.status in (401, 403):
                raise result
            log.error("%s: crawl failed: %s", platform, result)
            reports.append(PlatformReport(platform, errors=[str(result)]))
        else:
            reports.append(result)
    return reports
