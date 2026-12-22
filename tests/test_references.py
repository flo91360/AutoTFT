import asyncio
import random

import httpx
from fastapi.testclient import TestClient

from autotft.config import Settings, parse_reference_players
from autotft.files import write_json
from autotft.meta.stats import build_stats, save_stats
from autotft.references import fetch_references, load_references
from autotft.web.app import create_app

from conftest import fake_riot_client, make_match, make_participant, synthetic_boards, text

PRO = "puuid-pro"


def pro_match(match_id, placement, *, queue_id=1100):
    rng = random.Random(match_id)
    lobby = [make_participant(rng, "pentakill", PRO)] + [make_participant(rng, "sniper", f"o{i}") for i in range(7)]
    lobby[0]["placement"], lobby[placement - 1]["placement"] = placement, 1
    return make_match(match_id, lobby, queue_id=queue_id)


def test_parse_reference_players():
    assert parse_reference_players("A#EUW, b#1; a#euw, nope, C#X, D#X, E#X, F#X") == ("A#EUW", "b#1", "C#X", "D#X", "E#X")


def test_fetch_references_and_page(tmp_path, gamedata):
    calls = []
    matches = {"EUW1_1": pro_match("EUW1_1", 1), "EUW1_2": pro_match("EUW1_2", 3, queue_id=1160), "EUW1_3": pro_match("EUW1_3", 2)}

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if "/accounts/by-riot-id/Pro/" in request.url.path:
            return httpx.Response(200, json={"puuid": PRO, "gameName": "Pro", "tagLine": "EUW"})
        if "/accounts/by-riot-id/" in request.url.path:
            return httpx.Response(404, json={})
        if request.url.path.endswith("/ids"):
            return httpx.Response(200, json=list(matches))
        return httpx.Response(200, json=matches[request.url.path.rsplit("/", 1)[-1]])

    async def run(cache):
        async with fake_riot_client(handler) as client:
            return await fetch_references(client, ("Pro#EUW", "Ghost#EUW"), "euw1", cache)

    refs = asyncio.run(run({}))
    pro = refs["players"]["Pro#EUW"]
    assert [g["match_id"] for g in pro["games"]] == ["EUW1_1", "EUW1_3"]  # Double Up left out
    assert pro["games"][0]["placement"] == 1 and refs["players"]["Ghost#EUW"]["error"]
    calls.clear()
    asyncio.run(run(refs))
    assert not any(path.endswith("/EUW1_1") for path in calls)  # cached

    settings = Settings(data_dir=tmp_path, reference_players=("Pro#EUW",))
    save_stats(build_stats(synthetic_boards(60), gamedata), settings.stats_path)
    gamedata.save(settings.gamedata_path)
    write_json(settings.references_path, refs)
    assert load_references(settings.references_path)["players"]["Pro#EUW"]
    client = TestClient(create_app(settings))
    page = text(client.get("/refs"))
    assert "Pro#EUW" in page and "2 games, average 1.50" in page and 'href="/refs"' in page
    assert 'href="/refs"' not in text(TestClient(create_app(Settings(data_dir=tmp_path))).get("/"))


def test_revision_sheet_and_patch_review(tmp_path, gamedata):
    from autotft.meta.trends import attach_trends
    from autotft.review import patch_review, trusted_comps

    stats = build_stats(synthetic_boards(60), gamedata)
    comps = stats["comps"]
    me = {"by_comp": [{"id": comps[-1]["id"], "mastery": "mastered", "my_avg": 2.0, "games": 6}], "week_plan": {"comps": []}}
    chosen = trusted_comps(stats, me)
    assert chosen[0]["id"] == comps[-1]["id"] and chosen[0]["why"] == "you play it well" and len(chosen) <= 4
    assert patch_review(stats, me) is None  # no previous patch
    attach_trends(comps, gamedata, previous=synthetic_boards(160, seed=11))
    comps[0]["trend"]["patch"]["place_change"] = -0.6
    comps[0]["trend"]["patch"]["avg_placement"] = comps[0]["avg_placement"] + 0.6
    review = patch_review(stats, {"by_comp": [{"id": comps[0]["id"], "games": 4}]})
    assert review["rising"][0]["id"] == comps[0]["id"] and review["yours"][0]["id"] == comps[0]["id"]

    settings = Settings(data_dir=tmp_path)
    save_stats(stats, settings.stats_path)
    gamedata.save(settings.gamedata_path)
    page = TestClient(create_app(settings)).get("/sheet").text
    assert "Revision sheet" in page and "Patch review" in page and comps[0]["name"] in page
