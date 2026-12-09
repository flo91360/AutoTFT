import asyncio
import re

import httpx

from autotft.riot.crawler import CrawlOptions, collect_players, crawl
from autotft.store.db import Store

from conftest import fake_riot_client, make_match, synthetic_matches


def fake_riot(matches: dict[str, dict], *, euw_players: int = 3):
    """A tiny fake of the league and match endpoints."""

    def handler(request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if path.endswith("/challenger"):
            return httpx.Response(200, json={"entries": [{"puuid": "chall-1", "leaguePoints": 1200}]})
        if path.endswith("/grandmaster"):
            return httpx.Response(200, json={"entries": []})
        if path.endswith("/master"):
            # One legacy entry without puuid, resolved through tft-summoner-v1.
            return httpx.Response(200, json={"entries": [{"summonerId": "sum-1", "leaguePoints": 300}]})
        if "/tft/summoner/v1/summoners/" in path:
            return httpx.Response(200, json={"puuid": "master-1"})
        if "/entries/DIAMOND/" in path:
            page = int(request.url.params.get("page", "1"))
            if path.endswith("/I") and page == 1:
                return httpx.Response(
                    200, json=[{"puuid": f"dia-{i}", "leaguePoints": 50 + i} for i in range(euw_players)]
                )
            return httpx.Response(200, json=[])
        if "/entries/EMERALD/" in path:
            if path.endswith("/I"):
                return httpx.Response(200, json=[{"puuid": "eme-0", "leaguePoints": 10}, {"puuid": "eme-1", "leaguePoints": 20}])
            if path.endswith("/II"):
                return httpx.Response(200, json=[{"puuid": "eme-ii-0", "leaguePoints": 5}])
            return httpx.Response(200, json=[])
        match = re.search(r"/by-puuid/([^/]+)/ids$", path)
        if match:
            assert host == "europe.api.riotgames.com"
            # Every player shares the same recent games, to test de-duplication.
            return httpx.Response(200, json=list(matches))
        match = re.search(r"/matches/([^/]+)$", path)
        if match:
            payload = matches.get(match.group(1))
            return httpx.Response(200, json=payload) if payload else httpx.Response(404)
        return httpx.Response(404)

    return handler


def test_collect_players_shares_the_ladder_between_tiers():
    async def main(min_tier: str, limit: int):
        async with fake_riot_client(fake_riot({})) as client:
            return await collect_players(client, "euw1", min_tier, limit=limit)

    # One player of each group in turn: Master and above (best LP first), Diamond, Emerald.
    # Each tier takes its divisions in turn too (Emerald I, then II).
    players = asyncio.run(main("EMERALD", 7))
    assert [p["puuid"] for p in players] == ["chall-1", "dia-2", "eme-1", "master-1", "dia-1", "eme-ii-0", "dia-0"]
    assert {p["puuid"]: p["tier"] for p in players}["eme-ii-0"] == "EMERALD"
    assert {p["puuid"]: p["tier"] for p in players}["master-1"] == "MASTER"

    # A group without enough players leaves its share to the others.
    players = asyncio.run(main("DIAMOND", 5))
    assert [p["puuid"] for p in players] == ["chall-1", "dia-2", "master-1", "dia-1", "dia-0"]


def test_crawl_stores_ranked_games_of_the_current_set():
    ranked = synthetic_matches(3)
    normal = make_match("EUW1_9001", ranked[0]["info"]["participants"], queue_id=1090)
    old_set = make_match("EUW1_9002", ranked[1]["info"]["participants"], set_number=18)
    payloads = {m["metadata"]["match_id"]: m for m in ranked + [normal, old_set]}

    async def main(store: Store):
        async with fake_riot_client(fake_riot(payloads)) as client:
            options = CrawlOptions(platforms=("euw1",), min_tier="DIAMOND", players_per_platform=5, set_number=19)
            return await crawl(client, store, options)

    with Store(":memory:") as store:
        (report,) = asyncio.run(main(store))
        assert report.players == 5
        assert report.new_match_ids == 5  # de-duplicated across players
        assert report.fetched == 5 and report.kept == 3
        assert store.summary()["boards"] == 24
        assert store.has_match("EUW1_9001")  # remembered so it is not fetched again

        # A second run finds nothing new.
        (again,) = asyncio.run(main(store))
        assert again.new_match_ids == 0
