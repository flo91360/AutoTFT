"""Collect recent ranked matches of players of every rank, from a minimum tier up, into the local store."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from autotft.config import APEX_TIERS, DEFAULT_PLATFORMS, RANKED_TFT_QUEUE_ID, tiers_at_or_above
from autotft.riot.client import RiotApiError, RiotClient
from autotft.riot.routing import region_for
from autotft.store.db import Store

log = logging.getLogger(__name__)
DIVISIONS = ("I", "II", "III", "IV")


@dataclass
class CrawlOptions:
    platforms: Sequence[str] = DEFAULT_PLATFORMS
    min_tier: str = "GOLD"
    players_per_platform: int = 200
    matches_per_player: int = 10
    max_new_matches_per_platform: int = 1000
    since: datetime | None = None
    queue_id: int = RANKED_TFT_QUEUE_ID
    set_number: int | None = None
    concurrency: int = 6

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
    errors: list[str] = field(default_factory=list)


def _interleave(groups: Sequence[Sequence[dict]], limit: int) -> list[dict]:
    """One entry of each group in turn: equal shares, and a short group leaves its share to the others."""
    out: list[dict] = []
    queues = [list(g) for g in groups if g]
    position = 0
    while queues and len(out) < limit:
        for queue in list(queues):
            if position < len(queue):
                out.append(queue[position])
                if len(out) >= limit:
                    break
            else:
                queues.remove(queue)
        position += 1
    return out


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


async def collect_players(client: RiotClient, platform: str, min_tier: str, limit: int) -> list[dict]:
    """Players of every rank from ``min_tier`` up, so each elo band gets its own games.

    Master and above count as one group (their lobbies mix), each tier below is a group
    of its own. The groups share ``limit`` equally and the list takes one player of each
    group in turn, so a cap on new matches still covers every rank.
    """
    tiers = tiers_at_or_above(min_tier)
    apex = [t for t in tiers if t in APEX_TIERS]
    groups: list[list[dict]] = []
    if apex:
        groups.append(await _apex_players(client, platform, apex, limit))
    for tier in tiers:
        if tier not in APEX_TIERS:
            groups.append(await _tier_players(client, platform, tier))
    players = _interleave(groups, limit)
    for entry in players:
        if not entry.get("puuid") and entry.get("summonerId"):
            summoner = await client.summoner_by_id(platform, entry["summonerId"])
            if summoner:
                entry["puuid"] = summoner.get("puuid")
    return [p for p in players if p.get("puuid")]


async def crawl_platform(client: RiotClient, store: Store, platform: str, options: CrawlOptions) -> PlatformReport:
    report = PlatformReport(platform)
    region = region_for(platform)
    players = await collect_players(client, platform, options.min_tier, options.players_per_platform)
    report.players = len(players)
    store.upsert_players(platform, players)
    log.info("%s: %d players at %s or above", platform, len(players), options.min_tier)

    since = options.since_epoch()
    queued: list[str] = []
    seen: set[str] = set()
    for player in players:
        if len(queued) >= options.max_new_matches_per_platform:
            break
        ids = await client.match_ids(region, player["puuid"], count=options.matches_per_player, start_time=since)
        for match_id in ids:
            if match_id not in seen and not store.has_match(match_id):
                seen.add(match_id)
                queued.append(match_id)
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
            if store.add_match(match, region, queue_id=options.queue_id, set_number=options.set_number):
                report.kept += 1
            if report.fetched % 100 == 0:
                log.info("%s: %d/%d matches fetched", platform, report.fetched, len(queued))

    await asyncio.gather(*(fetch(m) for m in queued))
    log.info("%s: done, %d matches kept", platform, report.kept)
    return report


async def crawl(client: RiotClient, store: Store, options: CrawlOptions) -> list[PlatformReport]:
    """Crawl every platform concurrently; each region has its own rate limit."""
    results = await asyncio.gather(
        *(crawl_platform(client, store, p, options) for p in options.platforms), return_exceptions=True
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
