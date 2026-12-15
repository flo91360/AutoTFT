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


def test_focus_tier_gets_more_players_and_runs_rotate_players():
    async def main(limit: int, **kwargs):
        async with fake_riot_client(fake_riot({}, euw_players=6)) as client:
            return await collect_players(client, "euw1", "EMERALD", limit=limit, **kwargs)

    # Diamond is the focus: three of its players a turn, two for the groups next to it (Master+ and
    # Emerald); Master+ has only two players, so Diamond takes the rest.
    players = asyncio.run(main(9, focus_tier="DIAMOND"))
    tiers = [p.get("tier") for p in players]
    assert tiers[:7] == ["CHALLENGER", "MASTER", "DIAMOND", "DIAMOND", "DIAMOND", "EMERALD", "EMERALD"]
    assert tiers.count("DIAMOND") == 5

    # Players read longest ago (or never) come first in their group.
    crawled = {"dia-5": 300, "dia-4": 200, "dia-3": 100}
    players = asyncio.run(main(9, crawled=crawled))
    dia = [p["puuid"] for p in players if p.get("tier") == "DIAMOND"]
    assert dia[:3] == ["dia-2", "dia-1", "dia-0"]  # never read
    assert dia[3:] == ["dia-3"]


def test_focus_weights():
    from autotft.riot.crawler import focus_weights

    groups = [["CHALLENGER", "GRANDMASTER", "MASTER"], ["DIAMOND"], ["EMERALD"], ["PLATINUM"]]
    assert focus_weights(groups, "emerald") == [1, 2, 3, 2]
    assert focus_weights(groups, "MASTER") == [3, 2, 1, 1]
    assert focus_weights(groups, None) == focus_weights(groups, "IRON") == [1, 1, 1, 1]


def test_crawl_remembers_whose_games_it_read():
    async def main(store: Store):
        async with fake_riot_client(fake_riot({})) as client:
            options = CrawlOptions(platforms=("euw1",), min_tier="DIAMOND", players_per_platform=3, double_up_share=0)
            return await crawl(client, store, options)

    with Store(":memory:") as store:
        asyncio.run(main(store))
        first = set(store.last_crawled())
        assert len(first) == 3
        asyncio.run(main(store))
        assert set(store.last_crawled()) - first  # the second run reached other players


def test_my_tier_comes_from_the_last_rank_read(tmp_path):
    import json

    from autotft.cli import my_tier
    from autotft.config import Settings

    settings = Settings(data_dir=tmp_path)
    assert my_tier(settings) is None
    settings.my_matches_path.write_text(json.dumps({"lp_history": [{"tier": "GOLD"}, {"tier": "platinum"}]}))
    assert my_tier(settings) == "PLATINUM"


def test_lobby_ranks_are_read_until_each_game_has_enough():
    from autotft.riot.crawler import MIN_KNOWN_RANKS, fill_lobby_ranks

    ranked = synthetic_matches(2)
    asked = []

    def handler(request: httpx.Request) -> httpx.Response:
        found = re.search(r"/tft/league/v1/by-puuid/([^/]+)$", request.url.path)
        if found:
            asked.append(found.group(1))
            if len(asked) == 2:  # one unranked player: remembered, not asked again
                return httpx.Response(200, json=[])
            return httpx.Response(200, json=[{"queueType": "RANKED_TFT", "tier": "PLATINUM", "rank": "I", "leaguePoints": 3}])
        return httpx.Response(404)

    async def main(store: Store, budget: int):
        async with fake_riot_client(handler) as client:
            return await fill_lobby_ranks(client, store, "euw1", set_number=None, budget=budget)

    with Store(":memory:") as store:
        for match in ranked:
            store.add_match(match, "europe")
        assert asyncio.run(main(store, 3)) == 3  # the budget caps the requests
        done = asyncio.run(main(store, 100))
        assert 3 + done == 2 * MIN_KNOWN_RANKS + 1  # four ranked per game, plus one unranked player on the way
        assert asyncio.run(main(store, 100)) == 0  # every game has enough
        assert len(set(asked)) == len(asked)
        tiers = {t for _, t in store.player_tiers(ranked[0]["info"]["tft_set_number"])}
        assert tiers == {"PLATINUM"}


def test_servers_of_one_region_share_its_budget():
    from autotft.riot.crawler import CrawlOptions, platform_options

    options = CrawlOptions(platforms=("euw1", "eun1", "kr"), players_per_platform=300, max_new_matches_per_platform=900)
    split = platform_options(options)
    assert split["euw1"].players_per_platform == 200 and split["eun1"].players_per_platform == 100
    assert split["euw1"].max_new_matches_per_platform + split["eun1"].max_new_matches_per_platform == 900
    assert split["kr"].players_per_platform == 300 and split["kr"].max_new_matches_per_platform == 900  # alone in Asia
    assert platform_options(CrawlOptions(platforms=("euw1",), players_per_platform=50))["euw1"].players_per_platform == 50
