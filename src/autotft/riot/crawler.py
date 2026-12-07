"""Collect recent ranked matches of high-elo players into the local store."""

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
    min_tier: str = "DIAMOND"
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


async def collect_players(client: RiotClient, platform: str, min_tier: str, limit: int) -> list[dict]:
    """Highest-ranked players first: Challenger, Grandmaster, Master, then Diamond I to IV..."""
    players: list[dict] = []
    for tier in tiers_at_or_above(min_tier):
        if len(players) >= limit:
            break
        if tier in APEX_TIERS:
            entries = await client.league_apex(platform, tier)
            players.extend(sorted(entries, key=lambda e: e.get("leaguePoints", 0), reverse=True))
            continue
        for division in DIVISIONS:
            page = 1
            while len(players) < limit:
                entries = await client.league_entries(platform, tier, division, page)
                if not entries:
                    break
                players.extend(sorted(entries, key=lambda e: e.get("leaguePoints", 0), reverse=True))
                page += 1
            if len(players) >= limit:
                break
    players = players[:limit]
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
