"""The "My games" page: fetch a player's games and compare them with the meta (fake data only)."""

import asyncio
import html
import json
import random
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.me import (
    RiotIdError,
    analyze_my_games,
    fetch_my_games,
    ladder_points,
    lp_by_match,
    record_rank,
    save_me,
    split_riot_id,
)
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import make_match, make_participant, synthetic_boards

ME = "puuid-me"
RANKED = {"queueType": "RANKED_TFT", "tier": "GOLD", "rank": "II", "leaguePoints": 40, "wins": 5, "losses": 5}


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
    assert game["carry"] and game["carry_items"] and report["summary"]["carry_full"] == 1.0
    assert isinstance(report["insights"], list)


def test_fetch_uses_cache(gamedata):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if "/accounts/by-riot-id/" in request.url.path:
            return httpx.Response(200, json={"puuid": ME, "gameName": "Tester", "tagLine": "EUW"})
        if request.url.path.endswith("/ids"):
            return httpx.Response(200, json=["EUW1_1", "EUW1_2"])
        if "/tft/league/v1/" in request.url.path:
            return httpx.Response(200, json=[RANKED])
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
    assert result["lp_history"][-1]["tier"] == "GOLD" and result["lp_history"][-1]["games"] == 10


def test_fetch_walks_back_through_history_and_keeps_old_games():
    history = [f"EUW1_{n}" for n in range(120, 0, -1)]  # newest first
    pages = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "/accounts/by-riot-id/" in request.url.path:
            return httpx.Response(200, json={"puuid": ME, "gameName": "Tester", "tagLine": "EUW"})
        if request.url.path.endswith("/ids"):
            start, count = int(request.url.params["start"]), int(request.url.params["count"])
            pages.append(start)
            return httpx.Response(200, json=history[start : start + count])
        if "/tft/league/v1/" in request.url.path:
            return httpx.Response(404, json={})
        match_id = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=make_match(match_id, []))

    from conftest import fake_riot_client

    async def run(cache):
        async with fake_riot_client(handler) as client:
            return await fetch_my_games(client, "Tester#EUW", "euw1", cache)

    first = asyncio.run(run({}))
    assert len(first["matches"]) == 120 and pages == [0, 50, 100]
    assert first["lp_history"] == []  # no rank, the games still count
    pages.clear()
    old = {"puuid": ME, "matches": {**first["matches"], "EUW1_0": make_match("EUW1_0", [])}}
    again = asyncio.run(run(old))
    assert pages == [0]  # nothing new: one request
    assert "EUW1_0" in again["matches"]  # older than what Riot lists, still kept


def test_ladder_points():
    assert ladder_points("IRON", "IV", 0) == 0
    assert ladder_points("GOLD", "I", 50) == 3 * 400 + 300 + 50  # Iron, Bronze, Silver below
    assert ladder_points("DIAMOND", "I", 99) + 1 == ladder_points("MASTER", "I", 0) == 2800
    assert ladder_points("CHALLENGER", "I", 1200) == 4000
    assert ladder_points(None, None, None) is None


def test_record_rank_and_lp_by_match():
    t0 = datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc)
    history: list[dict] = []
    entry = {**RANKED, "queueType": "RANKED_TFT"}
    record_rank(history, [{"queueType": "RANKED_TFT_DOUBLE_UP"}, entry], now=t0)
    record_rank(history, [entry], now=t0 + timedelta(minutes=5))  # unchanged: no new snapshot
    assert len(history) == 1
    promoted = {**entry, "rank": "I", "leaguePoints": 10, "wins": 6}
    record_rank(history, [promoted], now=t0 + timedelta(minutes=45))
    two_more = {**promoted, "leaguePoints": 0, "wins": 7, "losses": 6}
    record_rank(history, [two_more], now=t0 + timedelta(hours=2))
    ms = int(t0.timestamp() * 1000)
    ranked = [("A", ms + 40 * 60_000), ("B", ms + 80 * 60_000), ("C", ms + 100 * 60_000)]
    assert lp_by_match(history, ranked) == {"A": 70}  # Gold II 40 to Gold I 10; B and C not split
    assert record_rank(history, []) is None


def test_analysis_reads_lp_and_rank(stats, gamedata):
    games = my_matches()
    t0 = 1765000000000
    for n, match_id in enumerate(sorted(games["matches"])):
        games["matches"][match_id]["info"]["game_datetime"] = t0 + n * 3_600_000  # an hour apart
    end = t0 + 2_100_000  # EUW1_90, the oldest, ends after 35 minutes
    iso = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()  # noqa: E731
    games["lp_history"] = [
        {"at": iso(t0 - 60_000), "tier": "GOLD", "division": "II", "lp": 40, "games": 10},
        {"at": iso(end + 60_000), "tier": "GOLD", "division": "II", "lp": 75, "games": 11},
    ]
    report = analyze_my_games(games, stats, gamedata)
    oldest = next(g for g in report["games"] if g["match_id"] == "EUW1_90")
    assert oldest["lp_delta"] == 35
    assert report["rank"]["tier"] == "GOLD" and report["rank"]["recent_lp"] == 35
    assert report["by_comp"][0]["lp"] == 35 and report["history"]["games"] == 6


def test_my_games_page(tmp_path, stats, gamedata):
    settings = Settings(data_dir=tmp_path)
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    empty = html.unescape(client.get("/me").text)
    assert "AUTOTFT_RIOT_ID" in empty

    save_me(analyze_my_games(my_matches(), stats, gamedata), settings.me_path)
    page = html.unescape(client.get("/me").text)
    assert "Tester#EUW" in page and "By comp" in page and "Avg place" in page
    assert "LP over" not in page  # no rank read yet
    report = analyze_my_games(my_matches(), stats, gamedata)
    report["focus"] = {
        "title": "Your board has empty slots", "advice": "Fill them.", "label": "Empty slots", "goal": "Empty slots: at most 0",
        "games": [{"placement": 3, "value": 0, "hit": True}, {"placement": 5, "value": 2, "hit": False}],
        "hits": 1, "checked": 2,
    }
    save_me(report, settings.me_path)
    page = html.unescape(client.get("/me").text)
    top, _, folded = page.partition('<div class="folds">')
    assert "For your next game" in top and 'href="/me/games/EUW1_90?' in top  # the results and one tip on top
    for section in ("week-plan", "games", "by-comp", "more"):  # the rest: one line each, opened on a click
        assert f'<details class="fold" id="{section}" data-fold>' in folded
    assert "For your next game" in page and "Reached in 1 of your last 2 games" in page
    save_me(analyze_my_games(my_matches(), stats, gamedata), settings.me_path)
    gamedata.save(settings.gamedata_path)
    page = html.unescape(client.get("/me").text)
    assert 'class="champ ' in page and "tft_item_" in page  # each carry and its items, with their icons
    assert json.loads(settings.me_path.read_text())["summary"]["games"] == 6


def test_coach_speaks_of_the_chosen_rank(stats, gamedata):
    report = analyze_my_games(my_matches(), {**stats, "coach_ref": "Master+"}, gamedata)
    assert report["coach_ref"] == "Master+"
    texts = " ".join([*report["insights"], *report["strengths"], *(t["evidence"] for t in report["coach"])])
    assert "Diamond+" not in texts


def test_game_sheet(tmp_path, stats, gamedata):
    from autotft.gamesheet import game_sheet
    from autotft.me import save_cache

    games = my_matches()
    match = games["matches"]["EUW1_91"]
    sheet = game_sheet(match, ME, stats, gamedata, level_baseline={p: 9 for p in range(1, 9)})
    assert sheet["comp"] and sheet["units"] and sheet["value"] > 0
    assert sheet["peers"] is None or sheet["peers"]["players"] >= 1
    assert len(sheet["gaps"]) <= 3
    assert any("below the reference" in line for line in sheet["gaps"])  # level 9 expected everywhere
    assert game_sheet(match, "someone-else", stats, gamedata) is None
    me_raw = next(p for p in match["info"]["participants"] if p["puuid"] == ME)
    richer = {**stats, "round_baseline": {str(me_raw["last_round"]): {"boards": 50, "level": 9, "value": 500, "items": 6}}}
    sheet = game_sheet(match, ME, richer, gamedata)
    assert sheet["same_round"]["value"] == 500
    assert any("out at the same round had 500" in line for line in sheet["gaps"])

    settings = Settings(data_dir=tmp_path)
    save_stats(stats, settings.stats_path)
    gamedata.save(settings.gamedata_path)
    save_cache(settings.my_matches_path, games)
    save_me(analyze_my_games(games, stats, gamedata), settings.me_path)
    client = TestClient(create_app(settings))
    assert "/me/games/EUW1_91" in client.get("/me").text
    page = html.unescape(client.get("/me/games/EUW1_91").text)
    assert "Game sheet" in page and "Your final board" in page and "Board value" in page
    assert client.get("/me/games/EUW1_404").status_code == 404


def test_an_off_meta_game_names_the_closest_comp(stats, gamedata):
    from autotft.gamesheet import game_sheet

    match = my_matches()["matches"]["EUW1_91"]
    raw = next(p for p in match["info"]["participants"] if p["puuid"] == ME)
    raw["units"] = [
        {"character_id": "TFT19_Karthus", "itemNames": ["TFT_Item_RabadonsDeathcap"], "tier": 1},
        {"character_id": "TFT19_Mordekaiser", "itemNames": [], "tier": 2},
    ]
    raw["level"] = 2
    sheet = game_sheet(match, ME, stats, gamedata)
    assert sheet["comp"] is None and sheet["closest"] is not None
    assert sheet["missing"] and "Karthus" not in sheet["missing"]
    first = sheet["gaps"][0]
    assert first.startswith("The board matches no meta comp. The closest is ") and "it lacked" in first
    assert any(u["in_comp"] for u in sheet["units"]) and sheet["low_stars"] == []

    raw["units"] = [{"character_id": "TFT19_Jhin", "itemNames": [], "tier": 1}]
    alone = game_sheet(match, ME, stats, gamedata)
    assert alone["closest"] is None and "none is close" in " ".join(alone["gaps"])


def test_a_game_without_a_full_carry_says_so(stats, gamedata):
    from autotft.gamesheet import game_sheet

    match = my_matches()["matches"]["EUW1_91"]
    raw = next(p for p in match["info"]["participants"] if p["puuid"] == ME)
    carry = next(u for u in raw["units"] if u["character_id"] == "TFT19_Karthus")
    carry["itemNames"] = carry["itemNames"][:2]
    for unit in raw["units"]:
        if unit is not carry:
            unit["itemNames"] = []
    sheet = game_sheet(match, ME, stats, gamedata)
    assert sheet["comp"] and sheet["carry"] == "Karthus" and len(sheet["carry_items"]) == 2
    assert any("Your carry, Karthus, held 2 finished items" in line for line in sheet["gaps"])


def test_fetch_stops_at_the_previous_set():
    history = [f"EUW1_{n}" for n in range(80, 0, -1)]  # newest first; EUW1_40 and older are Set 18
    fetched = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "/accounts/by-riot-id/" in request.url.path:
            return httpx.Response(200, json={"puuid": ME, "gameName": "Tester", "tagLine": "EUW"})
        if request.url.path.endswith("/ids"):
            start, count = int(request.url.params["start"]), int(request.url.params["count"])
            return httpx.Response(200, json=history[start : start + count])
        if "/tft/league/v1/" in request.url.path:
            return httpx.Response(200, json=[])
        match_id = request.url.path.rsplit("/", 1)[-1]
        fetched.append(match_id)
        return httpx.Response(200, json=make_match(match_id, [], set_number=18 if int(match_id[5:]) <= 40 else 19))

    from conftest import fake_riot_client

    async def run():
        async with fake_riot_client(handler) as client:
            return await fetch_my_games(client, "Tester#EUW", "euw1", {}, set_number=19)

    result = asyncio.run(run())
    assert len(result["matches"]) == 40 and "EUW1_40" not in result["matches"]
    assert len(fetched) == 41  # one game of Set 18 tells where to stop


def test_mastery_and_week_plan(stats, gamedata):
    from autotft.me import make_week_plan, mastery, week_of, week_review

    assert mastery(3, 2.0, 4.0, 0.5) == "learning"  # too few games
    assert mastery(9, 3.0, 4.0, 1.0) == "solid"  # nine good games are not mastery yet
    assert mastery(10, 3.0, 4.0, 1.0) == "mastered"
    assert mastery(8, 3.9, 4.0, 1.5) == "solid"
    assert mastery(8, 5.0, 4.0, 1.0) == "learning"

    report = analyze_my_games(my_matches(), stats, gamedata)
    row = report["by_comp"][0]
    assert row["mastery"] in ("learning", "solid", "mastered") and row["margin"] > 0
    plan = report["week_plan"]
    assert plan["week"] == week_of(datetime.now(timezone.utc)) and plan["goal_top4"] >= 0.5
    assert 1 <= len(plan["comps"]) <= 3 and all(c["tier"] in ("S", "A", "B") for c in plan["comps"])

    # The plan is kept all week, even when the comps' numbers move.
    kept = analyze_my_games({**my_matches(), "week_plan": {**plan, "comps": plan["comps"][:1]}}, stats, gamedata)
    assert kept["week_plan"]["comps"] == plan["comps"][:1]
    old = analyze_my_games({**my_matches(), "week_plan": {**plan, "week": "2020-W01"}}, stats, gamedata)
    assert old["week_plan"]["week"] != "2020-W01"

    now = datetime.now(timezone.utc).isoformat(timespec="minutes")
    games = [
        {"played_at": now, "placement": 2, "comp": {"id": plan["comps"][0]["id"]}, "lp_delta": 30},
        {"played_at": now, "placement": 7, "comp": None, "lp_delta": -20},
        {"played_at": "2020-01-01T10:00+00:00", "placement": 1, "comp": None},
    ]
    review = week_review(plan, games)
    assert review["games"] == 2 and review["on_plan"] == 1 and review["lp"] == 10 and review["top4_rate"] == 0.5
    assert make_week_plan([], {"comps": [], "learn_first": []}, {}, datetime.now(timezone.utc))["comps"] == []


def test_the_week_plan_follows_comps_put_together_since_monday():
    from autotft.me import follow_plan

    comps = [
        {"id": "karthus", "name": "Pentakill Karthus", "tier": "A", "also_known_as": ["viego"]},
        {"id": "ahri", "name": "K/DA Ahri", "tier": "S"},
    ]
    plan = {"week": "2026-W52", "goal_top4": 0.6, "comps": [
        {"id": "viego", "name": "Pentakill Viego", "tier": "S", "reason": "works for you"},
        {"id": "karthus", "name": "Pentakill Karthus", "tier": "S", "reason": "strong"},
        {"id": "gone", "name": "Left the tier list", "tier": "B", "reason": "strong"},
    ]}
    kept = follow_plan(plan, comps)
    assert [(c["id"], c["tier"]) for c in kept["comps"]] == [("karthus", "A"), ("gone", "B")]
    assert kept["comps"][0]["reason"] == "works for you" and kept["goal_top4"] == 0.6
    assert follow_plan(None, comps) is None and follow_plan(plan, []) == plan


def test_loss_profile_lobby_and_new_metrics(stats, gamedata):
    from autotft.gamesheet import game_sheet
    from autotft.me import loss_kind, loss_profile

    rounds = {"30": {"boards": 40, "level": 8, "value": 100, "items": 6}}
    assert loss_kind({"placement": 3, "last_round": 30}, rounds) is None
    assert loss_kind({"placement": 7, "last_round": 15}, rounds) == "early"
    assert loss_kind({"placement": 6, "last_round": 30, "value": 60, "level": 8}, rounds) == "weaker"
    assert loss_kind({"placement": 5, "last_round": 30, "value": 110, "level": 8}, rounds) == "late"
    games = [{"placement": 7, "loss_kind": "early"}, {"placement": 6, "loss_kind": "early"}, {"placement": 5, "loss_kind": "late"}, {"placement": 8}, {"placement": 2}]
    profile = loss_profile(games)
    assert profile["worst"] == "early" and profile["counts"] == {"early": 2, "weaker": 0, "late": 1}
    assert profile["games"] == 3 and profile["unread"] == 1

    report = analyze_my_games(my_matches(), stats, gamedata)
    metrics = report["games"][0]["metrics"]
    assert {"damage", "eliminated", "big_twostars"} <= set(metrics)

    match = my_matches()["matches"]["EUW1_91"]
    sheet = game_sheet(match, ME, stats, gamedata)
    assert [row["placement"] for row in sheet["lobby"]] == list(range(1, 9))
    assert sum(row["me"] for row in sheet["lobby"]) == 1
    assert "puuid" not in str(sheet["lobby"]) and "other-" not in str(sheet["lobby"])  # nobody is named
    assert sheet["contested"] is not None


def test_game_journal(tmp_path, stats, gamedata):
    from autotft.journal import journal_stats, load_journal, save_entry
    from autotft.me import save_cache

    augment = next(iter(gamedata.augments.values()))
    path = tmp_path / "journal.json"
    entry = save_entry(path, "M1", {"augment1": augment.name.upper(), "augment2": "Something new", "streak": "loss",
                                    "pivot": "on", "opener": " Jinx "}, gamedata)
    assert entry["augments"] == [augment.api_name, "Something new"] and entry["opener"] == "Jinx" and entry["pivot"]
    save_entry(path, "M2", {"augment1": augment.api_name, "streak": "bogus"}, gamedata)
    save_entry(path, "M3", {"augment1": augment.name}, gamedata)
    journal = load_journal(path)
    assert journal["M2"]["streak"] is None
    games = [{"match_id": "M1", "placement": 1}, {"match_id": "M2", "placement": 3}, {"match_id": "M3", "placement": 8}]
    report = journal_stats(journal, games, gamedata)
    assert report["games"] == 3 and report["augments"][0]["label"] == augment.name and report["augments"][0]["games"] == 3
    assert report["openers"] == []  # one note: under the 3 needed

    games_data = my_matches()
    settings = Settings(data_dir=tmp_path / "app")
    save_stats(stats, settings.stats_path)
    gamedata.save(settings.gamedata_path)
    save_cache(settings.my_matches_path, games_data)
    save_me(analyze_my_games(games_data, stats, gamedata), settings.me_path)
    client = TestClient(create_app(settings))
    response = client.post("/me/games/EUW1_91/journal", data={"augment1": augment.name, "streak": "win"}, follow_redirects=False)
    assert response.status_code == 303 and load_journal(settings.journal_path)["EUW1_91"]["streak"] == "win"
    assert augment.name in client.get("/me/games/EUW1_91").text
    assert "Your journal" in client.get("/me").text
    assert client.post("/me/games/EUW1_404/journal", data={}).status_code == 404


def test_my_games_page_rebuilds_a_report_from_an_older_autotft(tmp_path, stats, gamedata):
    """A report saved by an older AutoTFT (no "lp" on its comp rows) crashed the page after an update."""
    from autotft.me import REPORT_VERSION, save_cache

    settings = Settings(data_dir=tmp_path)
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    games = my_matches()
    old = analyze_my_games(games, stats, gamedata)
    del old["version"]
    for row in old["by_comp"]:
        del row["lp"], row["lp_games"]
    save_me(old, settings.me_path)

    response = client.get("/me")  # no cached games to rebuild from: the empty page, not an error
    assert response.status_code == 200 and "AUTOTFT_RIOT_ID" in html.unescape(response.text)

    save_cache(settings.my_matches_path, games)
    response = client.get("/me")
    assert response.status_code == 200
    page = html.unescape(response.text)
    assert "Tester#EUW" in page and "By comp" in page
    saved = json.loads(settings.me_path.read_text())
    assert saved["version"] == REPORT_VERSION and "lp" in saved["by_comp"][0]
    assert json.loads(settings.my_matches_path.read_text())["week_plan"] == saved["week_plan"]
    assert client.get("/sheet").status_code == 200


def test_lobby_rank_read_after_the_game():
    from autotft.me import LOBBY_GAMES_PER_REFRESH, lobby_rank, lobby_split, points_label, read_lobby_ranks

    ranks = {f"p{i}": {"queueType": "RANKED_TFT", "tier": "DIAMOND", "rank": "II", "leaguePoints": 50} for i in range(5)}
    ranks["p5"] = {"queueType": "RANKED_TFT", "tier": "MASTER", "rank": "I", "leaguePoints": 120}
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        puuid = request.url.path.rsplit("/", 1)[-1]
        calls.append(puuid)
        return httpx.Response(200, json=[ranks[puuid]] if puuid in ranks else [])

    def match(i, others):
        m = make_match(f"EUW1_{i}", [{"puuid": p} for p in [ME, *others]])
        m["info"]["game_datetime"] = 1765000000000 + i
        return m

    matches = {f"EUW1_{i}": match(i, [f"p{j}" for j in range(7)]) for i in range(LOBBY_GAMES_PER_REFRESH + 2)}
    lobby: dict = {}
    from conftest import fake_riot_client

    async def run():
        async with fake_riot_client(handler) as client:
            return await read_lobby_ranks(client, "euw1", ME, matches, lobby)

    assert asyncio.run(run()) == LOBBY_GAMES_PER_REFRESH  # the newest games first, the rest later
    assert "EUW1_0" not in lobby and f"EUW1_{LOBBY_GAMES_PER_REFRESH + 1}" in lobby
    assert ME not in calls and len(calls) == 7  # each player read once per refresh, never you
    entry = lobby["EUW1_5"]
    assert entry["points"][-1] is None  # unranked
    rank = lobby_rank(entry)
    assert rank["known"] == 6 and rank["players"] == 7 and rank["label"] == "Diamond II"
    assert lobby_rank({"points": [2400, None, None, None]}) is None  # too few ranked players
    assert points_label(2950) == "Master+ 150 LP" and points_label(0) == "Iron IV"

    games = [{"placement": p, "lobby_rank": {"points": pts}} for p, pts in
             [(1, 2000), (2, 2100), (3, 2050), (2, 2000), (6, 2600), (7, 2700), (5, 2650), (8, 2600)]]
    split = lobby_split(games)
    assert split["weaker"]["avg_placement"] == 2.0 and split["stronger"]["avg_placement"] == 6.5
    assert lobby_split(games[:6]) is None
