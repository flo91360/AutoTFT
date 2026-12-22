from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft import cli
from autotft.config import Settings
from autotft.meta.livepatch import LivePatch, is_live, load_live_patch, parse_patch, read_live_patches
from autotft.meta.metatft import MetaTFTError
from autotft.meta.stats import build_stats, save_stats
from autotft.store.db import Store
from autotft.web.app import create_app

from conftest import synthetic_boards, synthetic_matches

NOW = datetime(2026, 12, 22, 12, tzinfo=timezone.utc)
HOUR_MS = 3600 * 1000
DAY_MS = 24 * HOUR_MS


def ms(text: str) -> int:
    return int(datetime.fromisoformat(text + "+00:00").timestamp() * 1000)


B_START, BIG_START = ms("2026-12-18T20:05:47"), ms("2026-12-15T20:41:35")


def entry(number: str, letter: str, start: str, count: int = 1000) -> dict:
    """A patch as MetaTFT writes it."""
    return {"patch": number, "b_patch_version": letter, "count": count, "start": f"{start}.000Z"}


SMALL = entry("19.2", "b", "2026-12-18T20:05:47")
WEEK = [SMALL, entry("19.2", "", "2026-12-15T20:41:35"), entry("19.1", "c", "2026-12-15T00:00:00")]


def metatft(live: dict | None = SMALL, week: list | None = WEEK) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/patch"):
            return httpx.Response(200, json=live) if live else httpx.Response(503)
        if request.url.path.endswith("/games") and week is not None:
            return httpx.Response(200, json={"games": [], "patch": {"patch_data": week}})
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler))


def played(match_id: str, when_ms: int) -> dict:
    match = synthetic_matches(1)[0]
    match["metadata"]["match_id"] = match_id
    match["info"].update(game_version="TFT Unreal Version ?.?.?.?", game_datetime=when_ms)
    return match


# -- reading the file -------------------------------------------------------------------
def test_the_patch_number_its_letter_and_its_start():
    assert parse_patch(SMALL) == LivePatch("19.2b", B_START, 1000)
    assert parse_patch(WEEK[1]).label == "19.2" and parse_patch(SMALL).set_number == 19
    for broken in (None, {}, {**SMALL, "patch": "next"}, {**SMALL, "start": "soon"}, {**SMALL, "b_patch_version": "??"}):
        with pytest.raises(MetaTFTError):
            parse_patch(broken)


def test_a_new_patch_comes_with_those_missed_before_it(tmp_path):
    path = tmp_path / "patch.json"
    patches = read_live_patches(path, 19, client=metatft(), now=NOW)
    # 19.1c opens the list, so its start is only the first day listed: it is not taken.
    assert [p.label for p in patches] == ["19.2", "19.2b"]
    assert load_live_patch(path)["label"] == "19.2b" and is_live(load_live_patch(path), now=NOW)
    # Once known, the small file alone is read.
    assert read_live_patches(path, 19, ["19.2b"], client=metatft(week=None), now=NOW) == [parse_patch(SMALL)]
    assert read_live_patches(path, 19, client=metatft(week=None), now=NOW) == [parse_patch(SMALL)]
    assert read_live_patches(path, 20, client=metatft(), now=NOW) == []  # a patch of another set


def test_without_an_answer_or_with_a_dead_file_autotft_guesses(tmp_path):
    path = tmp_path / "patch.json"
    assert read_live_patches(path, 19, client=metatft(live=None), now=NOW) == [] and load_live_patch(path) is None
    assert read_live_patches(path, 19, client=metatft(), now=NOW)
    later = NOW + timedelta(days=3)
    assert not is_live(load_live_patch(path), now=later)  # not read for three days
    assert read_live_patches(path, 19, client=metatft(), now=later) == []  # the same count of games as three days ago
    moving = {**SMALL, "count": 2000}
    assert read_live_patches(path, 19, ["19.2b"], client=metatft(moving), now=later)
    assert is_live(load_live_patch(path), now=later)


# -- dating the games -------------------------------------------------------------------
def test_the_exact_patches_replace_the_guesses(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        assert store.follow_patches(19, [("19.2b", B_START)]) is None  # no game data yet
        store.record_game_data(19, "aaa", source="ddragon:16.23.1", now_ms=ms("2026-12-08T10:00:00"))
        for day, name in ((10, "A"), (16, "B"), (18, "C"), (19, "D")):
            store.add_match(played(name, ms(f"2026-12-{day}T12:00:00")), "europe", set_number=19)
        store.record_game_data(19, "bbb", source="ddragon:16.24.1", now_ms=ms("2026-12-16T09:00:00"))
        store.start_hotfix(19, at_ms=ms("2026-12-17T00:00:00"), detected=True)
        assert len(store.patches(19)) == 3

        patch, new = store.follow_patches(19, [("19.2", BIG_START), ("19.2b", B_START)])
        assert new and patch.exact and patch.start_ms == B_START and patch.source == "metatft ddragon:16.24.1"
        assert [(p.label, p.start_ms) for p in store.patches(19)] == [("Set 19", 0), ("19.2", BIG_START), ("19.2b", B_START)]
        assert store.patch_counts(19) == [("19.2b", 1), ("19.2", 2), ("Set 19", 1)]
        assert store.follow_patches(19, [("19.2b", B_START)]) == (patch, False)

        # A change of the game files belongs to the exact patch, and starts nothing.
        same, new = store.record_game_data(19, "ccc", source="ddragon:16.25.1", guess=False)
        assert not new and (same.label, same.fingerprint, same.source) == ("19.2b", "ccc", "metatft ddragon:16.25.1")
        # Without MetaTFT, the next one is a guess again, until it answers.
        guess, new = store.record_game_data(19, "ddd", source="ddragon:16.26.1", now_ms=ms("2027-01-06T11:00:00"))
        assert new and not guess.exact
        patch, new = store.follow_patches(19, [("19.3", ms("2027-01-05T20:30:00"))])
        assert new and [p.label for p in store.patches(19)] == ["Set 19", "19.2", "19.2b", "19.3"]
        assert patch.fingerprint == "ddd"


def test_a_corrected_start_and_a_patch_taken_back(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        store.record_game_data(19, "aaa", now_ms=1)
        store.follow_patches(19, [("19.2b", B_START)])
        patch, new = store.follow_patches(19, [("19.2b", B_START - HOUR_MS)])
        assert not new and patch.start_ms == B_START - HOUR_MS
        store.follow_patches(19, [("19.3", B_START + 9 * DAY_MS)])
        patch, new = store.follow_patches(19, [("19.2b", B_START)])
        assert not new and patch.label == "19.2b" and [p.label for p in store.patches(19)] == ["Set 19", "19.2b"]


def test_the_first_patch_of_a_set_covers_it_all(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        store.record_game_data(20, "aaa", now_ms=ms("2027-03-01T08:00:00"))
        store.follow_patches(20, [("20.1", ms("2027-03-01T10:00:00"))])
        assert [(p.label, p.start_ms) for p in store.patches(20)] == [("20.1", 0)]


# -- a patch started by hand --------------------------------------------------------------
def test_a_patch_started_by_mistake_is_undone(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        store.record_game_data(19, "aaa", source="ddragon:16.24.1", now_ms=1)
        assert store.undo_hotfix(19) is None  # nothing started by hand
        store.follow_patches(19, [("19.2b", B_START)])
        store.add_match(played("A", B_START + 2 * DAY_MS), "europe", set_number=19)
        by_hand = store.start_hotfix(19, at_ms=B_START + DAY_MS)
        assert by_hand.by_hand and store.patch_counts(19) == [(by_hand.label, 1)]
        # MetaTFT still names the same patch: the one started by hand stays, until it is undone.
        assert store.follow_patches(19, [("19.2b", B_START)]) == (by_hand, False)
        store.record_game_data(19, "bbb", source="ddragon:16.25.1", guess=False)
        patch = store.undo_hotfix(19)
        assert patch.label == "19.2b" and patch.source == "metatft ddragon:16.25.1" and patch.fingerprint == "bbb"
        assert store.patch_counts(19) == [("19.2b", 1)] and store.undo_hotfix(19) is None
        # A small patch that MetaTFT names later replaces the one started by hand for it.
        store.start_hotfix(19, at_ms=B_START + 5 * DAY_MS + 3 * HOUR_MS)
        patch, new = store.follow_patches(19, [("19.2c", B_START + 5 * DAY_MS)])
        assert new and [p.label for p in store.patches(19)] == ["Set 19", "19.2b", "19.2c"]


def test_the_pages_show_the_live_patch_or_the_undo_button(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    gamedata.save(settings.gamedata_path)
    with Store(settings.db_path) as store:
        store.record_game_data(19, "aaa", source="ddragon:16.24.1", now_ms=1)
    stats = build_stats(synthetic_boards(60), gamedata, patches=["Set 19"])
    stats["patch_info"] = {"current": "Set 19", "current_matches": 60, "min_matches": 300, "hotfix_hint": {
        "at": "2026-12-17T00:00:00+00:00", "at_ms": ms("2026-12-17T00:00:00"), "shifted": 3, "units": []}}
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    # Without MetaTFT: the hint, and the button.
    assert "Likely hotfix" in client.get("/").text and "data-hotfix>" in client.get("/settings").text
    # A wrong click shows what it did, on every page, with the way back.
    assert client.post("/api/hotfix").status_code == 200
    page = client.get("/").text
    assert "New patch started by hand" in page and "Undo, back to Set 19" in page and "Likely hotfix" not in page
    assert client.post("/api/hotfix/undo", headers={"origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/hotfix/undo").json() == {"patch": "Set 19"}
    assert client.post("/api/hotfix/undo").status_code == 409
    assert "started by hand" not in client.get("/").text
    # With MetaTFT: the exact patch, nothing to press.
    read_live_patches(settings.patch_path, 19, client=metatft())
    page = client.get("/settings").text
    assert "The live patch is 19.2b, since 2026-12-18 20:05 UTC" in page and "data-hotfix" not in page
    assert "Likely hotfix" not in client.get("/").text


def test_an_update_dates_the_games_with_the_exact_patch(tmp_path, gamedata, monkeypatch):
    from dataclasses import replace

    settings, told = Settings(data_dir=tmp_path), []
    monkeypatch.setattr(cli, "notify", lambda title, text: told.append(text))
    now = datetime.now(timezone.utc)
    recent = (now - timedelta(hours=5)).strftime("%Y-%m-%dT%H:%M:%S")
    data = replace(gamedata, fingerprint="aaa", source="ddragon:16.24.1")
    cli._record_patch(settings, data, client=metatft(live=None))
    cli._record_patch(settings, data, client=metatft())
    with Store(settings.db_path) as store:
        assert store.current_patch(19).label == "19.2b"
    before = len(told)
    cli._record_patch(settings, data, client=metatft(entry("19.3", "", recent), week=None))
    with Store(settings.db_path) as store:
        assert store.current_patch(19).label == "19.3" and store.current_patch(19).start_ms == ms(recent)
    assert len(told) == before + 1 and "19.3" in told[-1]
    cli._record_patch(settings, replace(data, fingerprint="bbb"), client=metatft(entry("19.3", "", recent, 1001), week=None))
    assert len(told) == before + 1  # the same patch is announced once
