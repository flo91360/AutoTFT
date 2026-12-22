import argparse
import json
import time
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft.cli import crawl_since
from autotft.config import Settings
from autotft.gamedata.cdragon import fetch_gamedata
from autotft.meta.stats import build_stats, save_stats
from autotft.riot.client import RiotApiError
from autotft.store.db import Store
from autotft.updater import AutoUpdater, read_status, write_status
from autotft.web.app import create_app

from conftest import cdragon_json, planner_json, synthetic_boards, synthetic_matches

UNREAL = "TFT Unreal Version ?.?.?.?"


def wait_until(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return bool(predicate())
DAY_MS = 24 * 3600 * 1000


def unreal_match(match_id: str, when_ms: int) -> dict:
    match = synthetic_matches(1)[0]
    match["metadata"]["match_id"] = match_id
    match["info"]["game_version"] = UNREAL
    match["info"]["game_datetime"] = when_ms
    return match


# -- patches seen in the game data -------------------------------------------------
def test_first_version_covers_earlier_games_and_changes_start_new_patches(tmp_path):
    t0 = 1_765_000_000_000
    with Store(tmp_path / "db.sqlite") as store:
        store.add_match(unreal_match("M1", t0 - DAY_MS), "europe", set_number=19)
        first, new = store.record_game_data(19, "aaa", source="ddragon:16.23.1", now_ms=t0)
        assert new and (first.label, first.start_ms) == ("Set 19", 0)

        same, new = store.record_game_data(19, "aaa", now_ms=t0 + 1000)
        assert not new and same.label == "Set 19" and same.last_seen_ms == t0 + 1000

        second, new = store.record_game_data(19, "bbb", now_ms=t0 + 5 * DAY_MS)
        assert new and second.start_ms == t0 + 5 * DAY_MS
        assert second.label.startswith("Set 19 · ")

        store.add_match(unreal_match("M2", t0 + 4 * DAY_MS), "europe", set_number=19)  # played before the change
        store.add_match(unreal_match("M3", t0 + 6 * DAY_MS), "europe", set_number=19)
        assert store.patch_counts(19) == [(second.label, 1), ("Set 19", 2)]  # newest patch first
        assert store.current_patch(19) == second


def test_tft_version_labels_and_relabelling(tmp_path):
    t0 = 1_765_000_000_000
    with Store(tmp_path / "db.sqlite") as store:
        store.add_match(unreal_match("M1", t0), "europe", set_number=19)  # no patch known yet
        assert store.patch_counts(19) == [("Set 19", 1)]
        store.record_game_data(19, "aaa", version_label="19.1", now_ms=t0 + 1)
        assert store.patch_counts(19) == [("19.1", 1)]  # earlier games re-dated
        patch, _ = store.record_game_data(19, "bbb", version_label="19.1", now_ms=t0 + DAY_MS)
        assert patch.label == "19.1 (2)"  # same number, new content (a b-patch)


def test_readable_versions_are_kept(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        store.record_game_data(19, "aaa", now_ms=1)
        store.add_match(synthetic_matches(1)[0], "europe", set_number=19)
        assert store.patch_counts(19) == [("16.24", 1)]


def test_crawl_starts_at_the_current_patch(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    args = argparse.Namespace(days=10, all_patches=False)
    now = datetime.now(timezone.utc)
    assert now - crawl_since(settings, args, gamedata) > timedelta(days=9)
    with Store(settings.db_path) as store:
        store.record_game_data(19, "aaa", now_ms=1)
        store.record_game_data(19, "bbb", now_ms=int((now - timedelta(hours=5)).timestamp() * 1000))
    since = crawl_since(settings, args, gamedata)
    assert timedelta(hours=4) < now - since < timedelta(hours=6)
    args.all_patches = True
    assert now - crawl_since(settings, args, gamedata) > timedelta(days=9)


# -- game data sources --------------------------------------------------------------
DDRAGON_19 = {
    "tft-champion": {"type": "tft-champion", "version": "16.23.1", "data": {
        "TFT19_Ahri": {"id": "TFT19_Ahri", "name": "Ahri", "cost": 4, "image": {"icon": "a.png"}},
        "TFT19_NewGuy": {"id": "TFT19_NewGuy", "name": "New Guy", "cost": 1, "image": {}},
    }},
    "tft-trait": {"data": {"TFT19_KDA": {"id": "TFT19_KDA", "name": "K/DA", "image": {}}}},
    "tft-item": {"data": {}},
    "tft-augments": {"data": {"TFT19_Augment_X": {"id": "TFT19_Augment_X", "name": "X", "description": "+1"}}},
}


def mock_client(
    cdragon: dict, planner: dict, ddragon: dict, version: str = "16.23.1", extra: dict | None = None
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        for suffix, payload in (extra or {}).items():
            if url.endswith(suffix):
                return httpx.Response(200, json=payload)
        if url.endswith("/cdragon/tft/en_us.json"):
            return httpx.Response(200, json=cdragon)
        if url.endswith("tftchampions-teamplanner.json"):
            return httpx.Response(200, json=planner)
        if url.endswith("/api/versions.json"):
            return httpx.Response(200, json=[version])
        for name, payload in ddragon.items():
            if url.endswith(f"/{name}.json"):
                return httpx.Response(200, json=payload)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def test_same_set_keeps_cdragon_data_with_ddragon_fingerprint():
    with mock_client(cdragon_json(), planner_json(), DDRAGON_19) as client:
        gd = fetch_gamedata(client=client)
    assert gd.set_number == 19 and gd.source.startswith("cdragon:")
    assert gd.champions["TFT19_Karthus"].traits  # CommunityDragon's traits kept
    assert "TFT19_NewGuy" in gd.champions  # only in Data Dragon: added
    with mock_client(cdragon_json(), planner_json(), DDRAGON_19) as client:
        assert fetch_gamedata(client=client).fingerprint == gd.fingerprint
    changed = json.loads(json.dumps(DDRAGON_19))
    changed["tft-augments"]["data"]["TFT19_Augment_X"]["description"] = "+2"  # a balance change
    with mock_client(cdragon_json(), planner_json(), changed) as client:
        assert fetch_gamedata(client=client).fingerprint != gd.fingerprint


def test_augment_names_in_the_game_language():
    french = {"data": {"TFT19_Augment_X": {"id": "TFT19_Augment_X", "name": "X en français", "description": "+1 <b>PO</b>"}}}
    extra = {"/cdn/16.23.1/data/fr_FR/tft-augments.json": french}
    with mock_client(cdragon_json(), planner_json(), DDRAGON_19, extra=extra) as client:
        gd = fetch_gamedata(client=client, game_locale="fr_fr")
    augment = gd.augments["TFT19_Augment_X"]
    assert (augment.name, augment.local_name, augment.local_description) == ("X", "X en français", "+1 PO")
    with mock_client(cdragon_json(), planner_json(), DDRAGON_19, extra=extra) as client:
        assert fetch_gamedata(client=client).fingerprint == gd.fingerprint  # the language is not a patch
    with mock_client(cdragon_json(), planner_json(), DDRAGON_19) as client:  # the file of another language
        assert fetch_gamedata(client=client, game_locale="de_de").augments["TFT19_Augment_X"].local_name == "X"


def test_newer_set_in_ddragon_uses_planner_file_when_it_has_the_set():
    old = cdragon_json()
    for entry in old["setData"]:
        entry["mutator"] = "TFTSet18"
    old["sets"] = {}
    dd = json.loads(json.dumps(DDRAGON_19))
    dd["tft-champion"]["data"]["TFT19_Karthus"] = {"id": "TFT19_Karthus", "name": "Karthus", "cost": 4, "image": {}}
    planner = planner_json()
    planner["TFTSet19"][0]["traits"] = [{"name": "K/DA", "id": "TFT19_KDA", "amount": 1}]  # TFT19_Ahri
    with mock_client(old, planner, dd, version="19.2.0") as client:
        gd = fetch_gamedata(client=client)
    assert gd.source == "ddragon:19.2.0" and gd.version_label == "19.2"
    assert gd.champions["TFT19_Ahri"].planner_code == 1
    assert gd.champions["TFT19_Ahri"].traits == ("TFT19_KDA",)
    assert gd.champions["TFT19_NewGuy"].planner_code is None


# -- background updates -------------------------------------------------------------
class Clock:
    def __init__(self):
        self.now = datetime(2026, 12, 7, 12, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


def test_updater_runs_when_due_and_records_status(tmp_path):
    clock, runs = Clock(), []
    updater = AutoUpdater(lambda: runs.append(clock.now), tmp_path / "status.json", interval=timedelta(hours=3), clock=clock)
    assert updater.due()  # never updated
    assert updater.run_once()
    status = read_status(tmp_path / "status.json")
    assert status["state"] == "idle" and status["last_success"].startswith("2026-12-07T12:00")
    assert not updater.due()
    clock.now += timedelta(hours=3)
    assert updater.due()


def test_updater_reports_a_rejected_key(tmp_path):
    def fail():
        raise RiotApiError(403, "https://euw1.api.riotgames.com/x", "Forbidden")

    updater = AutoUpdater(fail, tmp_path / "status.json", interval=timedelta(hours=3), clock=Clock())
    assert not updater.run_once()
    status = read_status(tmp_path / "status.json")
    assert status["state"] == "error" and ".env" in status["error"] and "403" in status["error"]


def test_updater_runs_its_start_up_job_once_and_survives_it(tmp_path):
    runs = []

    def broken():
        runs.append("start")
        raise ValueError("stats of an older version")

    path = tmp_path / "status.json"
    write_status(path, {"last_success": datetime.now(timezone.utc).isoformat()})
    updater = AutoUpdater(lambda: runs.append("update"), path, interval=timedelta(hours=3), at_start=broken)
    updater.start()
    try:
        updater.trigger()
        assert wait_until(lambda: "update" in runs, timeout=5)
    finally:
        updater.stop()
    assert runs == ["start", "update"]


def test_updater_thread_runs_on_trigger(tmp_path):
    runs = []
    path = tmp_path / "status.json"
    write_status(path, {"last_success": datetime.now(timezone.utc).isoformat()})
    updater = AutoUpdater(lambda: runs.append(1), path, interval=timedelta(hours=3))
    updater.start()
    try:
        assert not wait_until(lambda: runs, timeout=0.3)  # fresh data: no run
        updater.trigger()
        assert wait_until(lambda: runs, timeout=5)
    finally:
        updater.stop()


# -- web --------------------------------------------------------------------------
@pytest.fixture
def settings_with_stats(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    stats = build_stats(synthetic_boards(40), gamedata, patches=["Set 19 · 2026-12-16", "Set 19"],
                        sources={"regions": ["asia", "europe"], "min_tier": "DIAMOND"})
    stats["patch_info"] = {"current": "Set 19 · 2026-12-16", "current_matches": 42, "min_matches": 300,
                           "started_at": "2026-12-16T08:00:00+00:00"}
    save_stats(stats, settings.stats_path)
    return settings


def test_page_shows_new_patch_notice_regions_and_update_errors(settings_with_stats):
    write_status(settings_with_stats.status_path, {"state": "error", "error": "The Riot API refused the key"})
    page = TestClient(create_app(settings_with_stats)).get("/").text
    assert "only 42 games so far" in page and "Asia, Europe" in page
    assert "Last update failed: The Riot API refused the key" in page
    assert "Update now" not in page  # no background updater


def test_update_now_endpoint(settings_with_stats):
    plain = TestClient(create_app(settings_with_stats))
    assert plain.post("/api/update").status_code == 409

    triggered = []

    class FakeUpdater:
        def trigger(self):
            triggered.append(True)

        def status(self):
            return read_status(settings_with_stats.status_path)

    client = TestClient(create_app(settings_with_stats, updater=FakeUpdater()))
    assert "Update now" in client.get("/").text
    assert client.post("/api/update").json() == {"triggered": True} and triggered
    assert client.get("/api/status").json()["auto"] is True


def test_update_progress_is_reported_while_running(tmp_path):
    import logging

    path = tmp_path / "status.json"
    seen = []

    def run_update():
        logging.getLogger("autotft.riot.crawler").info("euw1: %d/%d matches fetched", 50, 300)
        seen.append(read_status(path))

    updater = AutoUpdater(run_update, path, interval=timedelta(hours=3))
    assert updater.run_once()
    assert seen[0]["state"] == "running"
    assert seen[0]["progress"] == "euw1: 50/300 matches fetched"
    final = read_status(path)
    assert final["state"] == "idle" and "progress" not in final
    assert not any(isinstance(h, logging.Handler) and type(h).__name__ == "_ProgressHandler"
                   for h in logging.getLogger("autotft").handlers)


def test_first_run_page_shows_progress(tmp_path):
    settings = Settings(data_dir=tmp_path, api_key="RGAPI-test")
    write_status(settings.status_path, {"state": "running", "progress": "kr: 120 players at DIAMOND or above"})
    updater = AutoUpdater(lambda: None, settings.status_path, interval=timedelta(hours=3))
    page = TestClient(create_app(settings, updater=updater)).get("/").text
    assert "kr: 120 players at DIAMOND or above" in page and "data-progress" in page
