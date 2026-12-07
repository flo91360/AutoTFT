import asyncio

import httpx
import pytest

from autotft.riot.client import RiotApiError

from conftest import fake_riot_client


def call(handler, coroutine, api_key="RGAPI-test"):
    async def main():
        async with fake_riot_client(handler, api_key) as client:
            return await coroutine(client)

    return asyncio.run(main())


def test_sends_key_and_parses_json():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["token"] = request.headers.get("X-Riot-Token")
        seen["url"] = str(request.url)
        return httpx.Response(200, json=["EUW1_1", "EUW1_2"])

    ids = call(handler, lambda c: c.match_ids("europe", "abc", count=5, start_time=100))
    assert ids == ["EUW1_1", "EUW1_2"]
    assert seen["token"] == "RGAPI-test"
    assert seen["url"].startswith("https://europe.api.riotgames.com/tft/match/v1/matches/by-puuid/abc/ids")
    assert "startTime=100" in seen["url"] and "count=5" in seen["url"]


def test_no_key_header_without_key():
    def handler(request: httpx.Request) -> httpx.Response:
        assert "X-Riot-Token" not in request.headers
        assert request.url.host == "euw1.api.riotgames.com"
        assert request.url.params["queue"] == "RANKED_TFT"
        return httpx.Response(200, json={"entries": [{"puuid": "p1", "leaguePoints": 10}]})

    entries = call(handler, lambda c: c.league_apex("euw1", "MASTER"), api_key=None)
    assert entries == [{"puuid": "p1", "leaguePoints": 10, "tier": "MASTER"}]


def test_retries_429_after_the_announced_delay():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "3"})
        return httpx.Response(200, json={"metadata": {"match_id": "EUW1_1"}})

    match = call(handler, lambda c: c.match("europe", "EUW1_1"))
    assert match["metadata"]["match_id"] == "EUW1_1"
    assert calls["n"] == 2


def test_404_is_none_and_403_raises():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("missing"):
            return httpx.Response(404)
        return httpx.Response(403, text="Forbidden")

    assert call(handler, lambda c: c.match("europe", "missing")) is None
    with pytest.raises(RiotApiError) as info:
        call(handler, lambda c: c.match("europe", "EUW1_9"))
    assert info.value.status == 403
    assert "expired" in str(info.value)


def test_gives_up_after_repeated_server_errors():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    with pytest.raises(RiotApiError) as info:
        call(handler, lambda c: c.match("europe", "EUW1_1"))
    assert info.value.status == 503
    assert calls["n"] == 5  # first try + 4 retries
