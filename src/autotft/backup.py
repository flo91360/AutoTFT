"""Copies of your data, and bringing one back.

* **Before a new AutoTFT.exe is installed**: everything, the database of collected games included
  (SQLite's own backup, a consistent copy even while the app writes, then ``PRAGMA integrity_check``).
  If the copy cannot be made, the update waits for the next launch.
* **Once a day**, with the first update: your own files, the ones nobody can compute again (games and
  LP, journal, quiz, openings, starred comps, settings).
* **From the Settings page**: by hand, and before a backup is brought back, so that can be undone.

They live in ``data/backups/<date>-<why>/``: the last KEEP with the database, the last KEEP_FILES
without. The settings are copied from a list of names (KEPT_SETTINGS): the Riot API key and the
phone's secret link are never in a backup.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from autotft.config import KEPT_SETTINGS, MODES, Settings, load_dotenv, save_dotenv
from autotft.files import copy_of, save_own
from autotft.me import MY_GAMES_LOCK, load_cache, merge_games

log = logging.getLogger(__name__)

KEEP = 5  # backups with the database
KEEP_FILES = 14  # backups of your files only, a few megabytes
DAILY, BY_HAND, BEFORE_RESTORE = "daily", "by-hand", "before-restore"
SETTINGS_FILE = "settings.env"
NAME = re.compile(r"(\d{8}-\d{6})(?:-([\w-]+))?")
LOCK_WAIT = 20.0  # seconds to wait for a refresh of My games to end
FILE_LABELS = {
    "my_matches.json": "games and LP",
    "journal.json": "journal",
    "quiz.json": "quiz",
    "openings.json": "openings",
    "doubleup/openings.json": "Double Up openings",
    "favorites.json": "starred comps",
    SETTINGS_FILE: "settings",
}


class BackupError(RuntimeError):
    pass


@dataclass
class Backup:
    folder: Path
    database_ok: bool | None = None  # None: no database in it
    files: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


@dataclass
class Saved:
    """A backup on the disk, as the Settings page lists it."""

    name: str
    at: datetime  # this computer's time
    why: str
    files: list[str]
    database: bool
    size: int

    @property
    def contents(self) -> list[str]:
        return [FILE_LABELS[name] for name in self.files]


def integrity(path: Path) -> str:
    """SQLite's verdict on a database file: ``"ok"`` or the first problem found."""
    conn = sqlite3.connect(path)
    try:
        return str(conn.execute("PRAGMA integrity_check").fetchone()[0])
    except sqlite3.DatabaseError as exc:
        return str(exc)
    finally:
        conn.close()


def _own_files(settings: Settings) -> dict[str, Path]:
    """Your files, by their path in the data folder (and in a backup)."""
    paths = [
        settings.my_matches_path,
        settings.journal_path,
        settings.quiz_path,
        *(settings.for_mode(mode).openings_path for mode in MODES),
        settings.favorites_path,
    ]
    return {path.relative_to(settings.data_dir).as_posix(): path for path in paths}


def _copy_database(source: Path, target: Path) -> None:
    here, there = sqlite3.connect(source), sqlite3.connect(target, timeout=LOCK_WAIT)
    try:
        here.backup(there)
    finally:
        there.close()
        here.close()


def _readable(path: Path) -> object:
    return json.loads(path.read_text(encoding="utf-8"))


def backup_data(
    settings: Settings, label: str = "", *, database: bool = True, now: datetime | None = None, spare: str | None = None
) -> Backup:
    """Copy your files, and the database unless ``database`` is off; raises BackupError when the
    copy itself fails. The oldest backups then make room, never the one named ``spare``."""
    root, at = backups_dir(settings), now or datetime.now()
    while (folder := root / "-".join(filter(None, (f"{at:%Y%m%d-%H%M%S}", label)))).exists():  # a double click
        at += timedelta(seconds=1)
    result = Backup(folder)
    try:
        folder.mkdir(parents=True)
        if database and settings.db_path.is_file():
            target = folder / settings.db_path.name
            try:
                _copy_database(settings.db_path, target)
                verdict = integrity(target)
            except sqlite3.OperationalError:  # busy, or no room left: no backup
                raise
            except sqlite3.DatabaseError as exc:  # broken already: there is nothing to copy
                target.unlink(missing_ok=True)
                verdict = str(exc)
            result.database_ok = verdict == "ok"
            if not result.database_ok:
                result.problems.append(f"database: {verdict}")
        for name, path in _own_files(settings).items():
            if not path.is_file():
                continue
            copy = folder / name
            copy.parent.mkdir(exist_ok=True)
            for source in (path, copy_of(path)):  # the version before it, when the file itself is broken
                if not source.is_file():
                    continue
                shutil.copy2(source, copy)
                try:
                    _readable(copy)
                except ValueError as exc:
                    result.problems.append(f"{source.name}: {exc}")
                    copy.unlink()
                else:
                    result.files.append(name)
                    break
        kept = _kept_settings(settings)
        if kept:
            save_dotenv(folder / SETTINGS_FILE, dict(kept))
            result.files.append(SETTINGS_FILE)
    except (OSError, sqlite3.Error) as exc:
        shutil.rmtree(folder, ignore_errors=True)
        raise BackupError(f"Could not back up the data ({exc})") from exc
    prune(root, spare=spare)
    return result


def _kept_settings(settings: Settings) -> dict[str, str]:
    values = load_dotenv(settings.env_file) if settings.env_file else {}
    return {name: values[name] for name in KEPT_SETTINGS if values.get(name)}


def backups_dir(settings: Settings) -> Path:
    return settings.data_dir / "backups"


def _has_database(folder: Path) -> bool:
    return any(folder.glob("*.sqlite"))


def prune(root: Path, keep: int = KEEP, keep_files: int = KEEP_FILES, *, spare: str | None = None) -> None:
    """Keep the last backups of each kind: the small daily ones never push out one with the database."""
    folders = sorted((p for p in root.iterdir() if p.is_dir()), key=lambda p: p.name, reverse=True)
    full = [p for p in folders if _has_database(p)]
    small = [p for p in folders if p not in full]
    for old in full[keep:] + small[keep_files:]:
        if old.name != spare:
            shutil.rmtree(old, ignore_errors=True)


def daily_backup(settings: Settings, *, now: datetime | None = None) -> Backup | None:
    """The copy of your files made once a day; ``None`` when today's is there, or on a failure
    (an update never stops for it)."""
    now = now or datetime.now()
    try:
        if any(settings.data_dir.joinpath("backups").glob(f"{now:%Y%m%d}-*-{DAILY}")):
            return None
        if not any(path.is_file() for path in _own_files(settings).values()):
            return None  # nothing of yours yet
        return backup_data(settings, DAILY, database=False, now=now)
    except (BackupError, OSError) as exc:
        log.warning("Your files were not backed up today: %s", exc)
        return None


# -- bringing one back ------------------------------------------------------------
def _why(label: str) -> str:
    known = {DAILY: "Daily", BY_HAND: "By hand", BEFORE_RESTORE: "Before a backup was restored", "": "Backup"}
    if label in known:
        return known[label]
    return f"Before version {label.removeprefix('before-')}" if label.startswith("before-") else label


def backups(settings: Settings) -> list[Saved]:
    """Every backup there is, the newest first."""
    root = backups_dir(settings)
    found = []
    for folder in sorted(root.iterdir(), key=lambda p: p.name, reverse=True) if root.is_dir() else ():
        match = NAME.fullmatch(folder.name)
        if not match or not folder.is_dir():
            continue
        try:
            at = datetime.strptime(match.group(1), "%Y%m%d-%H%M%S")
            size = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())
        except (ValueError, OSError):  # another folder, or one being deleted
            continue
        files = [name for name in (*_own_files(settings), SETTINGS_FILE) if (folder / name).is_file()]
        found.append(Saved(folder.name, at, _why(match.group(2) or ""), files, _has_database(folder), size))
    return found


def restore(settings: Settings, name: str, *, database: bool = False) -> list[str]:
    """Bring the backup ``name`` back, after a copy of what is there now. Your files and settings go
    back to that day; games and LP read since stay. ``database``: the collected games too. Returns
    the files brought back; raises BackupError, with nothing changed, when it cannot be done."""
    saved = next((b for b in backups(settings) if b.name == name), None)
    if saved is None:
        raise BackupError("This backup is not there any more")
    folder = backups_dir(settings) / name
    try:
        contents = {n: _readable(folder / n) for n in saved.files if n != SETTINGS_FILE}
    except (OSError, ValueError) as exc:
        raise BackupError(f"This backup has a broken file: {exc}") from exc
    copy = next(iter(folder.glob("*.sqlite")), None) if database else None
    if copy is not None and (verdict := integrity(copy)) != "ok":
        raise BackupError(f"The database in this backup is broken: {verdict}")
    if not MY_GAMES_LOCK.acquire(timeout=LOCK_WAIT):
        raise BackupError("AutoTFT is reading your games right now: try again in a minute")
    try:
        backup_data(settings, BEFORE_RESTORE, database=copy is not None, spare=name)
        if copy is not None:
            _bring_back_database(copy, settings.db_path)
        for file, path in _own_files(settings).items():
            if file not in contents:
                continue  # an older backup without it: yours stays
            data = contents[file]
            if path == settings.my_matches_path:
                data = merge_games(data, load_cache(path))
            save_own(path, data, indent=None if path == settings.my_matches_path else 1)
        if SETTINGS_FILE in saved.files and settings.env_file:
            values = load_dotenv(folder / SETTINGS_FILE)
            save_dotenv(settings.env_file, {key: values.get(key) for key in KEPT_SETTINGS})
            settings.reread()
        for mode in MODES:  # computed again from the games
            with suppress(OSError):  # a page is reading it: the next game check replaces it
                settings.for_mode(mode).me_path.unlink()
    except (OSError, sqlite3.Error) as exc:
        raise BackupError(f"Could not bring the backup back ({exc})") from exc
    finally:
        MY_GAMES_LOCK.release()
    return saved.files


def _bring_back_database(copy: Path, live: Path) -> None:
    try:
        _copy_database(copy, live)  # in one transaction: the pages read the old one, then the new one
    except sqlite3.DatabaseError as exc:
        if isinstance(exc, sqlite3.OperationalError):  # busy: nothing was changed
            raise
        for suffix in ("-wal", "-shm"):
            live.with_name(live.name + suffix).unlink(missing_ok=True)
        live.replace(live.with_name(live.name + ".broken"))
        shutil.copy2(copy, live)


def backup_before_update(settings: Settings, build: str = "", *, say: Callable[[str], None] = print) -> bool:
    """Called before a new AutoTFT.exe is installed: ``False`` stops the update."""
    try:
        result = backup_data(settings, f"before-{build[:7]}" if build else "before-update")
    except BackupError as exc:
        say(f"{exc}. The update waits for the next launch.")
        return False
    if result.problems:
        # The copy is made; a problem in it was already in the data, not caused by the update.
        say("Data backed up, but the check found: " + "; ".join(result.problems))
    else:
        say(f"Data backed up and checked in {result.folder}.")
    return True
