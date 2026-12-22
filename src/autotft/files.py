"""Files written in one piece, and a copy of the ones nobody can compute again.

A file is written beside its place, then moved over the old one: a page never reads half a file,
and a crash or a power cut leaves the old version whole. Your own files (journal, quiz, starred
comps, games and LP) also keep the version before them as ``<name>.bak``: it is read when the
file itself is broken.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path

log = logging.getLogger(__name__)

RETRY_AFTER = (0.05, 0.2, 0.5)  # Windows refuses to replace a file another program is reading


def write_text(path: Path, text: str) -> None:
    """Write a whole file, or nothing."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # One temporary file per writer: the updater, the game watcher and the page may write at once.
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())  # on the disk before the old version goes
        if path.exists():
            shutil.copymode(path, tmp)  # a file only you can read stays so
        for wait in RETRY_AFTER:
            try:
                tmp.replace(path)
                return
            except PermissionError:
                time.sleep(wait)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def write_json(path: Path, data: object, *, indent: int | None = 1) -> None:
    write_text(path, json.dumps(data, ensure_ascii=False, indent=indent))


def copy_of(path: Path) -> Path:
    return path.with_name(f"{path.name}.bak")


def _read(path: Path, kind: type) -> object | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, kind) else None


def save_own(path: Path, data: object, *, indent: int | None = 1) -> None:
    """Save one of your files, and keep the version before it. A broken file never takes the
    place of a good copy."""
    if _read(path, type(data)) is not None:
        write_text(copy_of(path), path.read_text(encoding="utf-8"))
    write_json(path, data, indent=indent)


def load_own(path: Path, kind: type = dict) -> object | None:
    """Read one of your files: the copy when the file is there but broken, ``None`` without either."""
    data = _read(path, kind)
    if data is None and path.is_file():
        data = _read(copy_of(path), kind)
        log.warning("%s cannot be read: %s", path.name, "the copy before it is used" if data is not None else "no good copy")
    return data
