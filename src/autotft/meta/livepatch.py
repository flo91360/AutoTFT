"""The patch being played on Riot's servers, and the moment it started, read from MetaTFT.

Since Set 19 a game carries no version, and a small patch between two big ones (``19.2b``)
changes nothing in the game files. Guessed from the results, its day was often off by one.
MetaTFT's pages read the exact patch and its start in a small file: AutoTFT reads it at each
update and dates every game against it, even when this computer was off that day.

MetaTFT has no public API: this is the address its own pages read. When it cannot be read, or
when its count of games no longer moves (a file left behind), AutoTFT goes by the game files
and the results, as it did before.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from autotft.meta.metatft import HEADERS, MetaTFTError

log = logging.getLogger(__name__)

PATCH_URL = "https://api-hc.metatft.com/tft-stat-api/patch"
RECENT_URL = "https://api-hc.metatft.com/tft-stat-api/games?days=7"  # the week's patches, among its counts of games
STALE_AFTER = timedelta(days=2)  # MetaTFT counts millions of games a day: a count that stands still is a dead file


@dataclass(frozen=True)
class LivePatch:
    """``19.2``, or ``19.2b`` for the small patch that came after it."""

    label: str
    start_ms: int
    games: int | None = None  # how many games MetaTFT counts on it

    @property
    def set_number(self) -> int:
        return int(self.label.split(".")[0])


def parse_patch(entry: object) -> LivePatch:
    """One patch as MetaTFT writes it: its number, its letter and its first game."""
    if not isinstance(entry, dict):
        raise MetaTFTError("no patch in MetaTFT's answer")
    number, letter = str(entry.get("patch") or ""), str(entry.get("b_patch_version") or "")
    if not re.fullmatch(r"\d+\.\d+", number) or not re.fullmatch(r"[a-z]?", letter):
        raise MetaTFTError(f"unknown patch number {number + letter!r}")
    try:
        start = datetime.fromisoformat(str(entry.get("start")).replace("Z", "+00:00"))
        start_ms = int(start.timestamp() * 1000)
    except ValueError as exc:
        raise MetaTFTError(f"no start for patch {number}{letter}") from exc
    games = entry.get("count")
    return LivePatch(f"{number}{letter}", start_ms, games if isinstance(games, int) else None)


def _get(client: httpx.Client, url: str) -> object:
    response = client.get(url, headers=HEADERS)
    response.raise_for_status()
    return response.json()


def fetch_live_patch(client: httpx.Client) -> LivePatch:
    """The patch on the live servers now."""
    return parse_patch(_get(client, PATCH_URL))


def fetch_recent_patches(client: httpx.Client) -> list[LivePatch]:
    """The other patches of the week, oldest first. The oldest one listed is left out: its start is
    only the first day of the list."""
    payload = _get(client, RECENT_URL)
    try:
        entries = payload["patch"]["patch_data"]
        patches = [parse_patch(entry) for entry in entries]
    except (KeyError, TypeError) as exc:
        raise MetaTFTError("no list of patches in MetaTFT's answer") from exc
    return sorted(patches, key=lambda p: p.start_ms)[1:]


def load_live_patch(path: Path) -> dict | None:
    """What MetaTFT said last: ``label``, ``start_ms``, ``read_at`` and ``moved_at``."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        datetime.fromisoformat(data["read_at"]), datetime.fromisoformat(data["moved_at"])
        return data if isinstance(data["label"], str) and isinstance(data["start_ms"], int) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def is_live(saved: dict | None, *, now: datetime | None = None) -> bool:
    """Whether the patch in use is MetaTFT's: read in the last days, from a file that still moves."""
    if not saved:
        return False
    now = now or datetime.now(timezone.utc)
    return all(now - datetime.fromisoformat(saved[key]) < STALE_AFTER for key in ("read_at", "moved_at"))


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


def read_live_patches(
    path: Path,
    set_number: int,
    known: Collection[str] = (),
    *,
    client: httpx.Client | None = None,
    now: datetime | None = None,
) -> list[LivePatch]:
    """The patches of this set to date the games with, oldest first: the live one last and, when it
    is not one of the ``known`` labels, those of the week before it (this computer may have been
    off for more than one). Empty when AutoTFT must do without MetaTFT."""
    now = now or datetime.now(timezone.utc)
    own = client is None
    client = client or httpx.Client(timeout=20.0, follow_redirects=True)
    try:
        live = fetch_live_patch(client)
        recent: list[LivePatch] = []
        if live.label not in known:
            try:
                recent = fetch_recent_patches(client)
            except (httpx.HTTPError, ValueError) as exc:
                log.info("Earlier patches not read from MetaTFT (%s)", exc)
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("Patch not read from MetaTFT (%s): AutoTFT goes by the game files", exc)
        return []
    finally:
        if own:
            client.close()
    stamp = now.isoformat(timespec="seconds")
    before = load_live_patch(path)
    still = before is not None and live.games is not None and before.get("games") == live.games and before["label"] == live.label
    saved = {
        "label": live.label,
        "start_ms": live.start_ms,
        "games": live.games,
        "read_at": stamp,
        "moved_at": before["moved_at"] if still else stamp,
    }
    _save(path, saved)
    if not is_live(saved, now=now):
        log.warning("MetaTFT's patch file has not moved since %s: AutoTFT goes by the game files", saved["moved_at"][:10])
        return []
    if live.set_number != set_number:
        return []  # the next set is out, and the game files do not have it yet
    return [p for p in recent if p.set_number == set_number and p.start_ms < live.start_ms] + [live]
