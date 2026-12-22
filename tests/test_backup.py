import json
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta

import pytest

from fastapi.testclient import TestClient

from autotft import backup, selfupdate
from autotft.backup import (
    BEFORE_RESTORE, BY_HAND, DAILY, KEEP, KEEP_FILES, BackupError, backup_before_update, backup_data, backups,
    daily_backup, integrity, restore,
)
from autotft.config import DOUBLE_UP, Settings, load_dotenv
from autotft.me import merge_games
from autotft.store import Store
from autotft.web.app import create_app

from test_selfupdate import app, fake_github, started, yes  # noqa: F401 (two are fixtures)


@pytest.fixture
def settings(tmp_path):
    settings = Settings(data_dir=tmp_path / "data")
    settings.data_dir.mkdir()
    with Store(settings.db_path) as store:
        store.mark_crawled(["p1", "p2"], at=1)
    settings.journal_path.write_text(json.dumps({"EUW1_1": {"opener": "econ"}}), encoding="utf-8")
    return settings


def test_backup_copies_and_checks_the_data(settings):
    result = backup_data(settings, "before-abc1234", now=datetime(2026, 12, 14, 18, 0))
    assert result.folder.name == "20261214-180000-before-abc1234"
    assert result.database_ok and result.files == ["journal.json"] and not result.problems
    copy = result.folder / settings.db_path.name
    assert integrity(copy) == "ok"
    with sqlite3.connect(copy) as conn:
        assert conn.execute("SELECT COUNT(*) FROM crawled").fetchone()[0] == 2


def test_only_the_last_backups_are_kept(settings):
    start = datetime(2026, 12, 1)
    for day in range(KEEP + 2):
        backup_data(settings, now=start + timedelta(days=day))
    names = sorted(p.name for p in (settings.data_dir / "backups").iterdir())
    assert len(names) == KEEP and names[0].startswith("20261203")


def test_a_damaged_file_is_reported_not_hidden(settings):
    settings.favorites_path.write_text("{not json", encoding="utf-8")
    result = backup_data(settings)
    assert result.problems and result.problems[0].startswith("favorites.json")
    assert result.files == ["journal.json"] and not (result.folder / "favorites.json").exists()
    assert backup_before_update(settings, "abc1234")  # the copy exists: the update may go on
    # The version before it, kept beside the file, goes in the backup instead.
    settings.favorites_path.with_name("favorites.json.bak").write_text('["jazz-jinx"]', encoding="utf-8")
    result = backup_data(settings, "again")
    assert result.problems and json.loads((result.folder / "favorites.json").read_text()) == ["jazz-jinx"]


def test_no_update_without_a_backup(settings, app, started, monkeypatch, capsys):  # noqa: F811
    def broken(*args, **kwargs):
        raise BackupError("Could not back up the data (disk full)")

    monkeypatch.setattr("autotft.backup.backup_data", broken)
    assert not selfupdate.offer_update(app, [], client=fake_github(), confirm=yes,
                                       before_install=lambda build: backup_before_update(settings, build))
    assert app.exe.read_bytes() == b"MZ old exe" and started == []
    assert "waits for the next launch" in capsys.readouterr().out


def test_backup_runs_before_the_install(settings, app, started):  # noqa: F811
    assert selfupdate.offer_update(app, [], client=fake_github(), confirm=yes,
                                   before_install=lambda build: backup_before_update(settings, build))
    folders = list((settings.data_dir / "backups").iterdir())
    assert len(folders) == 1 and folders[0].name.split("-before-")[1]
    assert (folders[0] / settings.db_path.name).is_file()


# -- your files and settings, and bringing them back -------------------------------
SECRET_KEY, SECRET_LINK = "RGAPI-not-a-real-key", "phone-secret"


@pytest.fixture
def mine(settings, tmp_path):
    """Files of every kind, with a settings file that holds secrets."""
    settings.env_file = tmp_path / "settings.env"
    settings.env_file.write_text(
        f"RIOT_API_KEY={SECRET_KEY}\nAUTOTFT_RIOT_ID=Me#EUW\nAUTOTFT_COACH_TIER=MASTER\n"
        f"AUTOTFT_LAN_ACCESS=1\nAUTOTFT_LAN_TOKEN={SECRET_LINK}\nAUTOTFT_DATA_DIR=elsewhere\n", encoding="utf-8")
    settings.riot_id, settings.coach_tier, settings.api_key = "Me#EUW", "MASTER", SECRET_KEY
    settings.quiz_path.write_text(json.dumps({"tier:jinx": {"box": 2}}), encoding="utf-8")
    settings.openings_path.write_text(json.dumps({"asked": 7}), encoding="utf-8")
    pairs = settings.for_mode(DOUBLE_UP)
    pairs.openings_path.parent.mkdir()
    pairs.openings_path.write_text(json.dumps({"asked": 3}), encoding="utf-8")
    settings.favorites_path.write_text(json.dumps(["jazz-jinx"]), encoding="utf-8")
    settings.my_matches_path.write_text(json.dumps({
        "puuid": "me", "matches": {"A": {"n": 1}}, "lobby_ranks": {}, "week_plan": {"week": "2026-W51"},
        "lp_history": [{"at": "2026-12-20T10:00:00+00:00", "lp": 10}],
    }), encoding="utf-8")
    return settings


def test_a_backup_holds_your_choices_but_no_secret(mine):
    result = backup_data(mine)
    assert set(result.files) == {
        "my_matches.json", "journal.json", "quiz.json", "openings.json", "doubleup/openings.json", "favorites.json", "settings.env",
    }
    assert load_dotenv(result.folder / "settings.env") == {"AUTOTFT_RIOT_ID": "Me#EUW", "AUTOTFT_COACH_TIER": "MASTER"}
    everything = b"".join(p.read_bytes() for p in result.folder.rglob("*") if p.is_file())
    assert SECRET_KEY.encode() not in everything and SECRET_LINK.encode() not in everything


def test_once_a_day_your_files_only(mine):
    first = daily_backup(mine, now=datetime(2026, 12, 20, 9, 0))
    assert first and first.database_ok is None and not (first.folder / mine.db_path.name).exists()
    assert daily_backup(mine, now=datetime(2026, 12, 20, 21, 0)) is None  # today's is there
    assert daily_backup(mine, now=datetime(2026, 12, 21, 9, 0))
    assert [(b.why, b.database) for b in backups(mine)] == [("Daily", False), ("Daily", False)]


def test_nothing_to_copy_or_a_full_disk_never_stops_an_update(tmp_path, mine, monkeypatch):
    assert daily_backup(Settings(data_dir=tmp_path / "new")) is None
    monkeypatch.setattr(backup.shutil, "copy2", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    assert daily_backup(mine) is None and backups(mine) == []


def test_daily_copies_never_push_out_the_ones_with_the_database(mine):
    start = datetime(2026, 12, 1)
    full = backup_data(mine, "before-abc1234", now=start)
    for day in range(KEEP_FILES + 3):
        daily_backup(mine, now=start + timedelta(days=day + 1))
    saves = backups(mine)
    assert len(saves) == KEEP_FILES + 1 and saves[-1].name == full.folder.name
    assert saves[-1].why == "Before version abc1234" and saves[-1].database


def test_a_restore_brings_everything_back_and_can_be_undone(mine):
    saved = backup_data(mine, DAILY, database=False, now=datetime(2026, 12, 20, 9, 0)).folder.name
    mine.journal_path.write_text(json.dumps({"EUW1_9": {"opener": "oops"}}), encoding="utf-8")
    mine.quiz_path.unlink()
    mine.favorites_path.write_text("{broken", encoding="utf-8")
    mine.for_mode(DOUBLE_UP).me_path.write_text("{}", encoding="utf-8")
    mine.env_file.write_text(f"RIOT_API_KEY={SECRET_KEY}\nAUTOTFT_RIOT_ID=Other#EUW\nAUTOTFT_STATS_REGION=asia\n", encoding="utf-8")

    assert "settings.env" in restore(mine, saved)
    assert json.loads(mine.journal_path.read_text())["EUW1_1"] == {"opener": "econ"}
    assert json.loads(mine.quiz_path.read_text()) == {"tier:jinx": {"box": 2}}
    assert json.loads(mine.favorites_path.read_text()) == ["jazz-jinx"]
    # The settings of that day, used at once; the key and what is not in a backup stay.
    assert mine.riot_id == "Me#EUW" and mine.coach_tier == "MASTER" and mine.stats_region == "auto"
    assert load_dotenv(mine.env_file) == {
        "RIOT_API_KEY": SECRET_KEY, "AUTOTFT_RIOT_ID": "Me#EUW", "AUTOTFT_COACH_TIER": "MASTER",
    }
    assert not mine.for_mode(DOUBLE_UP).me_path.exists()  # the report is made again from the games
    with Store(mine.db_path) as store:
        assert store.conn.execute("SELECT COUNT(*) FROM crawled").fetchone()[0] == 2

    before = next(b for b in backups(mine) if b.name.endswith(BEFORE_RESTORE))
    restore(mine, before.name)  # undone
    assert json.loads(mine.journal_path.read_text()) == {"EUW1_9": {"opener": "oops"}} and mine.riot_id == "Other#EUW"


def test_games_and_lp_read_since_the_backup_stay():
    old = {"puuid": "me", "riot_id": "Old#1", "matches": {"A": 1, "B": 2}, "lp_history": [{"at": "1", "lp": 5}, {"at": "2", "lp": 9}]}
    now = {"puuid": "me", "riot_id": "New#1", "matches": {"B": 2, "C": 3}, "lp_history": [{"at": "2", "lp": 9}, {"at": "3", "lp": 12}],
           "lp_history_doubleup": [{"at": "3", "lp": 1}]}
    merged = merge_games(old, now)
    assert set(merged["matches"]) == {"A", "B", "C"} and merged["riot_id"] == "New#1"
    assert [s["lp"] for s in merged["lp_history"]] == [5, 9, 12] and len(merged["lp_history_doubleup"]) == 1
    assert merge_games(old, {}) is old and merge_games(old, {"puuid": "someone else", "matches": {"Z": 1}}) is old


def players_read(settings) -> int:
    with closing(sqlite3.connect(settings.db_path)) as conn:  # an open file cannot be replaced on Windows
        return conn.execute("SELECT COUNT(*) FROM crawled").fetchone()[0]


def test_the_collected_games_come_back_when_asked(mine):
    saved = backup_data(mine, BY_HAND, now=datetime(2026, 12, 20, 9, 0)).folder.name
    with Store(mine.db_path) as store:
        store.mark_crawled(["p3"], at=2)
    restore(mine, saved)
    assert players_read(mine) == 3  # your files only
    restore(mine, saved, database=True)
    assert players_read(mine) == 2
    # A database too broken to be read is put aside, and the copy takes its place.
    for suffix in ("", "-wal", "-shm"):
        mine.db_path.with_name(mine.db_path.name + suffix).unlink(missing_ok=True)
    mine.db_path.write_bytes(b"not a database at all" * 100)
    restore(mine, saved, database=True)
    assert players_read(mine) == 2 and integrity(mine.db_path) == "ok"


@pytest.mark.parametrize("database, kept", [(True, KEEP), (False, KEEP_FILES)])
def test_the_oldest_backup_can_be_restored(mine, database, kept):
    """The copy made just before a restore takes the place of the oldest one: never while it is read."""
    start = datetime(2026, 12, 1, 9, 0)
    for day in range(kept):
        backup_data(mine, BY_HAND, database=database, now=start + timedelta(days=day))
    oldest = backups(mine)[-1].name
    mine.journal_path.write_text("{}", encoding="utf-8")
    mine.env_file.write_text("AUTOTFT_RIOT_ID=Other#EUW\n", encoding="utf-8")
    with Store(mine.db_path) as store:
        store.mark_crawled(["p3"], at=2)

    restore(mine, oldest, database=database)
    assert "EUW1_1" in mine.journal_path.read_text(encoding="utf-8") and mine.riot_id == "Me#EUW"
    assert players_read(mine) == (2 if database else 3)


def test_a_broken_backup_changes_nothing(mine):
    folder = backup_data(mine, now=datetime(2026, 12, 20, 9, 0)).folder
    (folder / "quiz.json").write_text("{", encoding="utf-8")
    mine.journal_path.write_text("{}", encoding="utf-8")
    for name in (folder.name, "../../etc", "20260101-000000", ""):
        with pytest.raises(BackupError):
            restore(mine, name)
    assert mine.journal_path.read_text(encoding="utf-8") == "{}" and len(backups(mine)) == 1


def test_backups_on_the_settings_page(mine):
    client = TestClient(create_app(mine), follow_redirects=False)
    assert "None yet" in client.get("/settings").text
    assert client.post("/settings/backup").headers["location"].startswith("/settings")
    (saved,) = backups(mine)
    page = client.get("/settings").text
    assert "By hand · everything, " in page and SECRET_KEY not in page

    mine.journal_path.write_text("{}", encoding="utf-8")
    answer = client.post("/settings/restore", data={"name": saved.name, "database": "on"})
    assert answer.status_code == 303 and f"restored={saved.name}" in answer.headers["location"]
    assert "EUW1_1" in mine.journal_path.read_text(encoding="utf-8")
    page = client.get(answer.headers["location"]).text
    assert "is back: games and LP, journal, quiz" in page and "settings, the collected games." in page

    assert client.post("/settings/restore", data={"name": "nope"}).status_code == 409
