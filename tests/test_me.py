"""The "My games" page: fetch a player's games and compare them with the meta (fake data only)."""

import asyncio
import html
import json
import random

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.me import RiotIdError, analyze_my_games, fetch_my_games, save_me, split_riot_id
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import make_match, make_participant, synthetic_boards

ME = "puuid-me"


def my_matches(n: int = 6) -> dict:
    """``n`` ranked games where the player plays the meta's best archetype, plus one Double Up game."""
    rng = random.Random(3)
    matches = {}
    for m in range(n):
        lobby = [make_participant(rng, "pentakill", ME)] + [
            make_participant(rng, "sniper", f"other-{m}-{p}") for p in range(7)
        ]
        for placement, participant in enumerate(lobby, start=1):
            participant["placement"] = placement if m % 2 else 8 - placement + 1
        matches[f"EUW1_9{m}"] = make_match(f"EUW1_9{m}", lobby)
    matches["EUW1_DU"] = make_match("EUW1_DU", [make_participant(rng, "pentakill", ME)], queue_id=1160)
    return {"riot_id": "Tester#EUW", "puuid": ME, "matches": matches}


@pytest.fixture
def stats(gamedata):
    return build_stats(synthetic_boards(60), gamedata, patches=["16.24"])


def test_split_riot_id():
    assert split_riot_id(" Some Name#EUW ") == ("Some Name", "EUW")
    with pytest.raises(RiotIdError):
        split_riot_id("NoTag")


def test_stats_keep_level_baseline(stats):
    assert set(stats["level_baseline"]) <= {str(p) for p in range(1, 9)}
    assert stats["level_baseline"]


def test_analysis_matches_comps_and_skips_other_queues(stats, gamedata):
    report = analyze_my_games(my_matches(), stats, gamedata)
    assert report["summary"]["games"] == 6  # the Double Up game is left out
    assert all(g["comp"] for g in report["games"])
    assert report["by_comp"][0]["games"] == 6
    game = report["games"][0]
    assert game["level_delta"] is not None
    assert game["carry"] and len(game["meta_items"]) <= 3
    assert isinstance(report["insights"], list)


def test_fetch_uses_cache(gamedata):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if "/accounts/by-riot-id/" in request.url.path:
            return httpx.Response(200, json={"puuid": ME, "gameName": "Tester", "tagLine": "EUW"})
        if request.url.path.endswith("/ids"):
            return httpx.Response(200, json=["EUW1_1", "EUW1_2"])
        match_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=make_match(match_id, []))

    from conftest import fake_riot_client

    async def run(cache):
        async with fake_riot_client(handler) as client:
            return await fetch_my_games(client, "Tester#EUW", "euw1", cache)

    cache = {"puuid": ME, "matches": {"EUW1_1": make_match("EUW1_1", [])}}
    result = asyncio.run(run(cache))
    assert set(result["matches"]) == {"EUW1_1", "EUW1_2"}
    assert sum(1 for path in calls if path.endswith("/EUW1_1")) == 0  # cached, not fetched again
    assert any("/by-riot-id/Tester/EUW" in path for path in calls)


def test_my_games_page(tmp_path, stats, gamedata):
    settings = Settings(data_dir=tmp_path)
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    empty = html.unescape(client.get("/me").text)
    assert "AUTOTFT_RIOT_ID" in empty

    save_me(analyze_my_games(my_matches(), stats, gamedata), settings.me_path)
    page = html.unescape(client.get("/me").text)
    assert "Tester#EUW" in page and "By comp" in page and "Avg place" in page
    gamedata.save(settings.gamedata_path)
    page = html.unescape(client.get("/me").text)
    assert 'class="champ ' in page and "tft_item_" in page  # each carry and its items, with their icons
    assert json.loads(settings.me_path.read_text())["summary"]["games"] == 6
