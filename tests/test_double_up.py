"""Double Up: its own games, stats and My games report, never mixed with ranked."""

import asyncio
import html
import json
import random
import re

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft.cli import main, newest_game_mode
from autotft.config import DOUBLE_UP, SOLO, Settings
from autotft.me import analyze_my_games, record_rank, save_me
from autotft.meta.stats import build_stats, save_stats
from autotft.riot.crawler import CrawlOptions, crawl
from autotft.store.db import Store
from autotft.web.app import create_app

from conftest import fake_riot_client, make_match, make_participant, synthetic_boards, synthetic_matches

DOUBLE_UP_QUEUE = 1160


def double_up_matches(n: int, prefix: str = "EUW1_DU") -> list[dict]:
    """Synthetic games moved to the Double Up queue, with ids of their own."""
    out = []
    for i, match in enumerate(synthetic_matches(n, seed=11)):
        match_id = f"{prefix}{i}"
        match["metadata"]["match_id"] = match_id
        match["info"]["queue_id"] = DOUBLE_UP_QUEUE
        for participant in match["info"]["participants"]:
            participant["puuid"] = f"du-{participant['puuid']}"
            participant["partner_group_id"] = (participant["placement"] + 1) // 2
        out.append(match)
    return out


def test_settings_point_each_mode_to_its_own_files(tmp_path):
    solo = Settings(data_dir=tmp_path)
    pairs = solo.for_mode(DOUBLE_UP)
    assert solo.queue_id == 1100 and pairs.queue_id == DOUBLE_UP_QUEUE
    assert solo.stats_path == tmp_path / "stats.json"
    assert pairs.stats_path == tmp_path / "doubleup" / "stats.json"
    assert pairs.band_stats_path("MASTER") == tmp_path / "doubleup" / "stats-master.json"
    assert pairs.me_path == tmp_path / "doubleup" / "me.json"
    assert pairs.my_matches_path == solo.my_matches_path  # one cache of your games, read per mode
    assert solo.for_mode("nonsense").mode == SOLO


def test_store_keeps_both_queues_apart():
    with Store(":memory:") as store:
        for match in synthetic_matches(3):
            store.add_match(match, "europe", queue_id=(1100, DOUBLE_UP_QUEUE), set_number=19)
        for match in double_up_matches(2):
            store.add_match(match, "europe", queue_id=(1100, DOUBLE_UP_QUEUE), set_number=19)
        assert len(list(store.iter_boards(19))) == 24
        pairs = list(store.iter_boards(19, queue_id=DOUBLE_UP_QUEUE))
        assert len(pairs) == 16 and all(b.match_id.startswith("EUW1_DU") for b in pairs)
        patch = store.patch_counts(19)[0][0]
        assert store.region_counts(19, [patch]) == {"europe": 3}
        assert store.region_counts(19, [patch], queue_id=DOUBLE_UP_QUEUE) == {"europe": 2}
        teams = store.teams(["EUW1_DU0", "EUW1_0"])
        assert len(teams) == 8 and set(teams.values()) == {1, 2, 3, 4}  # solo games have no teams
        store.conn.execute("DELETE FROM teams")
        assert store.backfill_teams(DOUBLE_UP_QUEUE) == 2 and len(store.teams(["EUW1_DU1"])) == 8


def test_skipped_double_up_games_are_fetched_again():
    with Store(":memory:") as store:
        (match,) = double_up_matches(1)
        assert not store.add_match(match, "europe", set_number=19)  # an older AutoTFT: ranked only
        assert store.has_match("EUW1_DU0")
        assert store.forget_skipped(DOUBLE_UP_QUEUE, 19) == 1
        assert not store.has_match("EUW1_DU0")


@pytest.fixture
def data_dir(tmp_path, monkeypatch, gamedata):
    monkeypatch.chdir(tmp_path)
    for name in ("RIOT_API_KEY", "AUTOTFT_DATA_DIR", "AUTOTFT_PLATFORMS", "AUTOTFT_MIN_TIER"):
        monkeypatch.delenv(name, raising=False)
    data = tmp_path / "data"
    gamedata.save(data / "gamedata.json")
    return data


def test_stats_of_each_mode_from_its_own_games(data_dir):
    with Store(data_dir / "autotft.sqlite") as store:
        for match in synthetic_matches(60):
            store.add_match(match, "europe", queue_id=(1100, DOUBLE_UP_QUEUE), set_number=19)
    assert main(["--data-dir", str(data_dir), "stats"]) == 0
    assert (data_dir / "stats.json").is_file()
    assert not (data_dir / "doubleup").exists()  # no Double Up games yet: no Double Up stats

    with Store(data_dir / "autotft.sqlite") as store:
        for match in double_up_matches(40):
            store.add_match(match, "europe", queue_id=(1100, DOUBLE_UP_QUEUE), set_number=19)
    assert main(["--data-dir", str(data_dir), "stats"]) == 0
    solo = json.loads((data_dir / "stats.json").read_text())
    pairs = json.loads((data_dir / "doubleup" / "stats.json").read_text())
    assert solo["matches"] == 60 and solo["mode"] == SOLO and solo["sources"]["queue_id"] == 1100
    assert pairs["matches"] == 40 and pairs["mode"] == DOUBLE_UP and pairs["sources"]["queue_id"] == DOUBLE_UP_QUEUE
    # Which comps do well together: one pair per team whose two boards match comps.
    assert "duo" not in solo
    duo = pairs["duo"]
    assert 0 < duo["teams"] <= 40 * 4
    best = next(c for c in pairs["comps"] if c["id"] in duo["comps"])
    entry = duo["comps"][best["id"]]
    assert 1 <= entry["team_avg"] <= 4 and entry["partners"]
    assert all(1 <= p["team_avg"] <= 4 and p["games"] >= duo["min_games"] for p in entry["partners"])

    settings = Settings(data_dir=data_dir).for_mode(DOUBLE_UP)
    client = TestClient(create_app(settings))
    page = html.unescape(client.get(f"/comp/{best['id']}?mode=doubleup").text)
    assert "With your partner" in page and "Partner plays" in page
    assert "With your partner" not in html.unescape(client.get(f"/comp/{best['id']}?mode=solo").text)


def test_crawl_reads_the_double_up_ladder_without_storing_its_ranks():
    solo = synthetic_matches(2)
    pairs = double_up_matches(1)
    payloads = {m["metadata"]["match_id"]: m for m in solo + pairs}

    def handler(request: httpx.Request) -> httpx.Response:
        path, queue = request.url.path, request.url.params.get("queue")
        if path.endswith(("/challenger", "/grandmaster", "/master")):
            if queue == "RANKED_TFT_DOUBLE_UP":
                return httpx.Response(200, json={"entries": [{"puuid": "pair-1", "leaguePoints": 400}]})
            if path.endswith("/challenger"):
                return httpx.Response(200, json={"entries": [{"puuid": "chall-1", "leaguePoints": 900}]})
            return httpx.Response(200, json={"entries": []})
        if "/entries/" in path and "/by-puuid/" not in path:
            return httpx.Response(200, json=[])
        if "/by-puuid/" in path and path.startswith("/tft/league"):
            return httpx.Response(200, json=[])
        found = re.search(r"/by-puuid/([^/]+)/ids$", path)
        if found:
            mine = [m["metadata"]["match_id"] for m in (pairs if found.group(1) == "pair-1" else solo)]
            return httpx.Response(200, json=mine)
        found = re.search(r"/matches/([^/]+)$", path)
        if found and found.group(1) in payloads:
            return httpx.Response(200, json=payloads[found.group(1)])
        return httpx.Response(404)

    async def run(store: Store):
        async with fake_riot_client(handler) as client:
            options = CrawlOptions(platforms=("euw1",), min_tier="MASTER", players_per_platform=5, set_number=19)
            return await crawl(client, store, options)

    with Store(":memory:") as store:
        (report,) = asyncio.run(run(store))
        assert report.players == 2 and report.kept == 3
        assert len(list(store.iter_boards(19, queue_id=DOUBLE_UP_QUEUE))) == 8
        assert len(list(store.iter_boards(19))) == 16
        tiers = dict(store.conn.execute("SELECT puuid, tier FROM players").fetchall())
        assert tiers.get("chall-1") == "CHALLENGER" and tiers.get("pair-1") is None


ME = "puuid-me"


def my_games() -> dict:
    rng = random.Random(5)
    matches = {}
    for m in range(4):
        queue = DOUBLE_UP_QUEUE if m == 3 else 1100
        lobby = [make_participant(rng, "pentakill", ME)] + [make_participant(rng, "sniper", f"o-{m}-{p}") for p in range(7)]
        for placement, participant in enumerate(lobby, start=1):
            participant["placement"] = placement
        match = make_match(f"EUW1_{m}", lobby, queue_id=queue)
        match["info"]["game_datetime"] += m * 3_600_000
        matches[f"EUW1_{m}"] = match
    return {"riot_id": "Tester#EUW", "puuid": ME, "matches": matches}


def test_my_games_report_per_mode(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    games = my_games()
    assert analyze_my_games(games, stats, gamedata)["summary"]["games"] == 3
    report = analyze_my_games(games, stats, gamedata, DOUBLE_UP)
    assert report["mode"] == DOUBLE_UP and [g["match_id"] for g in report["games"]] == ["EUW1_3"]
    assert report["games"][0]["team_place"] == 1 and report["summary"]["team_avg"] == 1
    assert "team_avg" not in analyze_my_games(games, stats, gamedata)["summary"]
    assert newest_game_mode(games) == DOUBLE_UP
    history: list[dict] = []
    entries = [{"queueType": "RANKED_TFT", "tier": "GOLD"}, {"queueType": "RANKED_TFT_DOUBLE_UP", "tier": "PLATINUM"}]
    assert record_rank(history, entries, queue="RANKED_TFT_DOUBLE_UP")["tier"] == "PLATINUM"


def test_mode_switch_on_every_page(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    client = TestClient(create_app(settings))

    page = html.unescape(client.get("/").text)
    assert '<a href="/?mode=doubleup">Double Up</a>' in page and "No Double Up stats yet" not in page

    response = client.get("/?mode=doubleup")
    assert response.cookies.get("mode") == DOUBLE_UP
    assert "No Double Up stats yet" in html.unescape(response.text)
    assert "No Double Up stats yet" in html.unescape(client.get("/items").text)  # remembered

    pairs = settings.for_mode(DOUBLE_UP)
    save_stats(build_stats(synthetic_boards(30), gamedata, patches=["16.24"]), pairs.stats_path)
    assert client.get("/api/stats").json()["boards"] == 30 * 8
    assert "only Double Up games" in html.unescape(client.get("/").text)
    assert client.get("/api/stats?mode=solo").json()["boards"] == 60 * 8

    # My games: the Double Up report, built from the cached games once Double Up has stats.
    settings.riot_id = "Tester#EUW"
    (tmp_path / "my_matches.json").write_text(json.dumps(my_games()))
    save_me(analyze_my_games(my_games(), json.loads(settings.stats_path.read_text()), gamedata), settings.me_path)
    page = html.unescape(client.get("/me?mode=doubleup").text)
    assert "Your last 1 Double Up games" in page and "Team place" in page
    assert json.loads(pairs.me_path.read_text())["mode"] == DOUBLE_UP
    assert "Your last 3 ranked games" in html.unescape(client.get("/me?mode=solo").text)
