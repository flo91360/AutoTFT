"""A copy of the database and of your own files before AutoTFT.exe installs a new version.

The copy goes to ``data/backups/<date>-<build>/``: the SQLite database through SQLite's own
backup (a consistent copy even while the app writes), then ``PRAGMA integrity_check`` on the
copy, and your files (My games, journal, favourites, references) checked as JSON. The last
``KEEP`` backups are kept. If the copy cannot be made, the update waits for the next launch.
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from autotft.config import Settings

log = logging.getLogger(__name__)

KEEP = 5


class BackupError(RuntimeError):
    pass


@dataclass
class Backup:
    folder: Path
    database_ok: bool | None = None  # None: no database yet
    files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def integrity(path: Path) -> str:
    """SQLite's verdict on a database file: ``"ok"`` or the first problem found."""
    conn = sqlite3.connect(path)
    try:
        return str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    finally:
        conn.close()


def _own_files(settings: Settings) -> list[Path]:
    return [settings.my_matches_path, settings.journal_path, settings.favorites_path,
            settings.references_path, settings.me_path, settings.unlocks_path]


def backup_data(settings: Settings, label: str = "", *, now: datetime | None = None) -> Backup:
    """Copy the database and your files; raises BackupError when the copy itself fails."""
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    root = settings.data_dir / "backups"
    folder = root / (f"{stamp}-{label}" if label else stamp)
    result = Backup(folder)
    try:
        folder.mkdir(parents=True, exist_ok=False)
        if settings.db_path.is_file():
            target = folder / settings.db_path.name
            source = sqlite3.connect(settings.db_path)
            copy = sqlite3.connect(target)
            try:
                source.backup(copy)
            finally:
                copy.close()
                source.close()
            verdict = integrity(target)
            result.database_ok = verdict == "ok"
            if not result.database_ok:
                result.problems.append(f"database: {verdict}")
        for path in _own_files(settings):
            if not path.is_file():
                continue
            shutil.copy2(path, folder / path.name)
            try:
                json.loads((folder / path.name).read_text(encoding="utf-8"))
                result.files.append(path.name)
            except ValueError as exc:
                result.problems.append(f"{path.name}: {exc}")
    except (OSError, sqlite3.Error) as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise BackupError(f"Could not back up the data ({exc})") from exc
    prune(root)
    return result


def prune(root: Path, keep: int = KEEP) -> None:
    folders = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name)
    for old in folders[:-keep] if keep else folders:
        shutil.rmtree(old, ignore_errors=True)


def backup_before_update(settings: Settings, build: str = "") -> bool:
    """Called before a new AutoTFT.exe is installed: ``False`` stops the update."""
    try:
        result = backup_data(settings, f"before-{build[:7]}" if build else "before-update")
    except BackupError as exc:
        print(f"{exc}. The update waits for the next launch.")
        return False
    if result.problems:
        # The copy is made; a problem in it was already in the data, not caused by the update.
        print("Data backed up, but the check found: " + "; ".join(result.problems))
    else:
        print(f"Data backed up and checked in {result.folder}.")
    return True
