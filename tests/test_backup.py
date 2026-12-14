import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from autotft import selfupdate
from autotft.backup import KEEP, BackupError, backup_before_update, backup_data, integrity
from autotft.config import Settings
from autotft.store import Store

from test_selfupdate import EXE, OLD, fake_github, make_exe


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
    assert backup_before_update(settings, "abc1234")  # the copy exists: the update may go on


def test_no_update_without_a_backup(settings, tmp_path, monkeypatch, capsys):
    exe = make_exe(tmp_path)
    monkeypatch.setattr(selfupdate, "restart", lambda *a: (_ for _ in ()).throw(AssertionError("restarted")))

    def broken(*args, **kwargs):
        raise BackupError("Could not back up the data (disk full)")

    monkeypatch.setattr("autotft.backup.backup_data", broken)
    assert not selfupdate.offer_update([], client=fake_github(), exe=exe, current=OLD, confirm=lambda q: True,
                                       before_install=lambda build: backup_before_update(settings, build))
    assert exe.read_bytes() != EXE  # the old exe stays
    assert "waits for the next launch" in capsys.readouterr().out


def test_backup_runs_before_the_install(settings, tmp_path, monkeypatch):
    exe = make_exe(tmp_path)
    monkeypatch.setattr(selfupdate, "restart", lambda *a: None)
    assert selfupdate.offer_update([], client=fake_github(), exe=exe, current=OLD, confirm=lambda q: True,
                                   before_install=lambda build: backup_before_update(settings, build))
    folders = list((settings.data_dir / "backups").iterdir())
    assert len(folders) == 1 and folders[0].name.split("-before-")[1]
    assert (folders[0] / settings.db_path.name).is_file()
