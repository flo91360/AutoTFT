"""Async client for the TFT endpoints of the Riot API."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from urllib.parse import quote
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from autotft.riot.ratelimit import RateLimiter
from autotft.riot.routing import platform_host, region_host
from autotft.riot.usage import ApiUsage, limit_kind

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {500, 502, 503, 504}
# A 429 from the service behind an endpoint (shared by every key, usually without Retry-After)
# gets a longer pause than one from this key's own limits.
SERVICE_BACKOFF = 10.0
MAX_BACKOFF = 120.0


def backoff_delay(status: int, headers, failures: int) -> float:
    """How long to wait before trying again: Riot's Retry-After when it gives one, else a doubling
    pause, longer for a service 429."""
    retry_after = headers.get("Retry-After")
    given = float(retry_after) if retry_after and retry_after.replace(".", "", 1).isdigit() else 0.0
    if status == 429 and limit_kind(headers.get("X-Rate-Limit-Type")) == "service":
        return max(given, min(SERVICE_BACKOFF * 2.0 ** (failures - 1), MAX_BACKOFF))
    return given or min(2.0**failures, 30.0)


class RiotApiError(RuntimeError):
    def __init__(self, status: int, url: str, message: str = ""):
        self.status = status
        self.url = url
        hint = ""
        if status in (401, 403):
            hint = " (Riot API key missing, invalid or expired)"
        super().__init__(f"Riot API error {status}{hint} for {url}: {message}".rstrip(": "))


class RiotClient:
    """Rate-limited TFT client.

    ``api_key`` may be ``None`` when a network proxy adds the ``X-Riot-Token`` header,
    as in a cloud environment with a network secret.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 15.0,
        max_retries: int = 4,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        limiter_factory: Callable[[], RateLimiter] | None = None,
        usage_path: Path | None = None,
    ):
        headers = {"User-Agent": "AutoTFT/0.1 (personal TFT stats)"}
        if api_key:
            headers["X-Riot-Token"] = api_key
        self._http = httpx.AsyncClient(headers=headers, timeout=timeout, transport=transport)
        self._limiters: dict[str, RateLimiter] = {}
        self._limiter_factory = limiter_factory or RateLimiter
        self._max_retries = max_retries
        self._sleep = sleep
        self.usage = ApiUsage()
        self._usage_path = usage_path

    async def __aenter__(self) -> "RiotClient":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.close()

    async def close(self) -> None:
        await self._http.aclose()
        if self._usage_path is not None:
            try:
                self.usage.save(self._usage_path)
            except OSError as exc:  # the counters are a convenience: never fail a run for them
                log.warning("API usage not saved (%s)", exc)

    def limiter(self, host: str) -> RateLimiter:
        if host not in self._limiters:
            self._limiters[host] = self._limiter_factory()
        return self._limiters[host]

    async def get_json(self, host: str, path: str, *, method: str, params: dict | None = None) -> Any | None:
        """GET a JSON resource. Returns ``None`` on 404; retries 429 and 5xx answers."""
        url = f"https://{host}{path}"
        limiter = self.limiter(host)
        failures = 0
        while True:
            await limiter.acquire(method)
            try:
                response = await self._http.get(url, params=params)
            except httpx.TransportError as exc:
                self.usage.record(host, 0)
                failures += 1
                if failures > self._max_retries:
                    raise RiotApiError(0, url, str(exc)) from exc
                await self._sleep(min(2.0**failures, 30.0))
                continue
            limiter.update_from_headers(response.headers, method)
            status = response.status_code
            self.usage.record(host, status, response.headers)
            if status == 200:
                return response.json()
            if status == 404:
                return None
            if status == 429 or status in RETRYABLE_STATUS:
                failures += 1
                if failures > self._max_retries:
                    raise RiotApiError(status, url, response.text[:200])
                delay = backoff_delay(status, response.headers, failures)
                if status == 429:
                    kind = limit_kind(response.headers.get("X-Rate-Limit-Type"))
                    log.info("Riot %s rate limit on %s (%s): pausing %.0f s", kind, host, method, delay)
                    limiter.block_for(delay)
                else:
                    await self._sleep(delay)
                continue
            raise RiotApiError(status, url, response.text[:200])

    # -- TFT-LEAGUE-V1 -------------------------------------------------------
    async def league_apex(self, platform: str, tier: str, queue: str = "RANKED_TFT") -> list[dict]:
        """Entries of the Challenger, Grandmaster or Master league (of ``RANKED_TFT_DOUBLE_UP`` too)."""
        tier_path = {"CHALLENGER": "challenger", "GRANDMASTER": "grandmaster", "MASTER": "master"}[tier.upper()]
        data = await self.get_json(
            platform_host(platform),
            f"/tft/league/v1/{tier_path}",
            method=f"league-{tier_path}",
            params={"queue": queue},
        )
        entries = (data or {}).get("entries") or []
        for entry in entries:
            entry.setdefault("tier", tier.upper())
        return entries

    async def league_entries(
        self, platform: str, tier: str, division: str, page: int = 1, queue: str = "RANKED_TFT"
    ) -> list[dict]:
        data = await self.get_json(
            platform_host(platform),
            f"/tft/league/v1/entries/{tier.upper()}/{division.upper()}",
            method="league-entries",
            params={"queue": queue, "page": page},
        )
        return data or []

    async def league_by_puuid(self, platform: str, puuid: str) -> list[dict]:
        """A player's league entries (ranked TFT and the other ranked queues): tier, rank, LP, wins, losses."""
        host = platform_host(platform)
        for path in (f"/tft/league/v1/by-puuid/{puuid}", f"/tft/league/v1/entries/by-puuid/{puuid}"):
            data = await self.get_json(host, path, method="league-by-puuid")
            if isinstance(data, list):
                return data
        return []

    # -- TFT-SUMMONER-V1 (only to resolve old entries without a puuid) -------
    async def summoner_by_id(self, platform: str, summoner_id: str) -> dict | None:
        return await self.get_json(
            platform_host(platform), f"/tft/summoner/v1/summoners/{summoner_id}", method="summoner"
        )

    # -- ACCOUNT-V1 ----------------------------------------------------------
    async def account_by_riot_id(self, region: str, game_name: str, tag_line: str) -> dict | None:
        path = f"/riot/account/v1/accounts/by-riot-id/{quote(game_name, safe='')}/{quote(tag_line, safe='')}"
        return await self.get_json(region_host(region), path, method="account")

    # -- TFT-MATCH-V1 --------------------------------------------------------
    async def match_ids(
        self, region: str, puuid: str, *, count: int = 20, start: int = 0, start_time: int | None = None
    ) -> list[str]:
        params: dict[str, int] = {"start": start, "count": count}
        if start_time is not None:
            params["startTime"] = start_time
        data = await self.get_json(
            region_host(region), f"/tft/match/v1/matches/by-puuid/{puuid}/ids", method="match-ids", params=params
        )
        return data or []

    async def match(self, region: str, match_id: str) -> dict | None:
        return await self.get_json(region_host(region), f"/tft/match/v1/matches/{match_id}", method="match")
