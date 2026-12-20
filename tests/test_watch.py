"""The game watcher: a finished game is analysed within minutes, at one request per check otherwise."""

import json
import random
import time
from datetime import timedelta

import httpx
import pytest

import autotft.cli as cli
from autotft.config import Settings
from autotft.meta.stats import build_stats, save_stats
from autotft.updater import Repeater

from conftest import fake_riot_client, make_match, make_participant, synthetic_boards

ME = "puuid-me"


@pytest.fixture
def riot(monkeypatch, tmp_path, gamedata):
    """A fake Riot API with one account; returns its mutable state and the settings."""
    for name in ("AUTOTFT_DATA_DIR", "AUTOTFT_MY_PLATFORM"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RIOT_API_KEY", "RGAPI-test")
    monkeypatch.setenv("AUTOTFT_RIOT_ID", "Tester#EUW")
    settings = Settings.from_env(None)
    settings.data_dir = tmp_path
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    rng = random.Random(5)
    state = {
        "ids": ["EUW1_2", "EUW1_1"],
        "entry": {"queueType": "RANKED_TFT", "tier": "GOLD", "rank": "II", "leaguePoints": 40, "wins": 5, "losses": 5},
        "calls": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        state["calls"].append(path)
        if "/accounts/by-riot-id/" in path:
            return httpx.Response(200, json={"puuid": ME, "gameName": "Tester", "tagLine": "EUW"})
        if path.endswith("/ids"):
            start, count = int(request.url.params["start"]), int(request.url.params["count"])
            return httpx.Response(200, json=state["ids"][start : start + count])
        if "/tft/league/v1/" in path:
            return httpx.Response(200, json=[state["entry"]])
        match_id = path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=make_match(match_id, [make_participant(rng, "pentakill", ME)]))

    monkeypatch.setattr(cli, "RiotClient", lambda key, **_: fake_riot_client(handler, key))
    return state, settings


def test_watch_analyses_a_new_game_and_pins_its_lp(riot):
    state, settings = riot
    watch = cli.MyGamesWatch(settings)
    assert watch() == "new"  # first look: the whole history
    assert json.loads(settings.me_path.read_text())["summary"]["games"] == 2

    state["calls"].clear()
    assert watch() == "none"  # nothing new; the rank is read again in case it lags
    assert sum(p.endswith("/ids") for p in state["calls"]) == 1

    state["entry"] = {**state["entry"], "leaguePoints": 75, "wins": 6}
    assert watch() == "rank"  # the LP moved: snapshot kept, page analysed again
    history = json.loads(settings.my_matches_path.read_text())["lp_history"]
    assert [h["lp"] for h in history] == [40, 75]

    state["calls"].clear()
    assert watch() == "none"
    assert len(state["calls"]) == 1 and state["calls"][0].endswith("/ids")  # one request when idle

    state["ids"].insert(0, "EUW1_3")
    assert watch() == "new"
    assert "EUW1_3" in json.loads(settings.my_matches_path.read_text())["matches"]


def test_watch_waits_for_a_riot_id(riot, monkeypatch):
    state, settings = riot
    monkeypatch.delenv("AUTOTFT_RIOT_ID")
    assert cli.MyGamesWatch(settings)() == "none"
    assert state["calls"] == []


def test_repeater_survives_errors():
    runs = []

    def job():
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("boom")
        if len(runs) == 3:
            repeater.stop()  # from its own thread: no join

    repeater = Repeater(job, timedelta(seconds=0.01))
    repeater.start()
    repeater._thread.join(2)
    assert len(runs) >= 3


def _wait(refresh: cli.MyGamesRefresh) -> dict:
    for _ in range(500):
        status = refresh.status()
        if status["state"] != "running":
            return status
        time.sleep(0.01)
    raise AssertionError("the refresh never finished")


def test_refresh_button_reads_the_games_now(riot):
    state, settings = riot
    refresh = cli.MyGamesRefresh(settings)
    assert refresh.status()["state"] == "idle"
    assert refresh.start() is None
    status = _wait(refresh)
    assert status["state"] == "idle" and status["error"] is None and status["games"] == 2
    assert json.loads(settings.me_path.read_text())["summary"]["games"] == 2

    state["ids"].insert(0, "EUW1_3")  # a game just ended
    assert refresh.start() is None
    assert _wait(refresh)["games"] == 3


def test_refresh_button_says_what_is_missing(riot, monkeypatch):
    state, settings = riot
    monkeypatch.delenv("AUTOTFT_RIOT_ID")
    assert "Riot ID" in cli.MyGamesRefresh(settings).start()
    assert state["calls"] == []


def test_refresh_button_reports_a_failure(riot):
    _, settings = riot

    def job(_settings):
        raise cli.RiotIdError("Riot ID not found: Tester#EUW")

    refresh = cli.MyGamesRefresh(settings, job)
    assert refresh.start() is None
    status = _wait(refresh)
    assert status["state"] == "error" and "not found" in status["error"]
