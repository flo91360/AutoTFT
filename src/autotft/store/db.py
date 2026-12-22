"""SQLite storage for crawled matches and their final boards."""

from __future__ import annotations

import json
import re
import sqlite3
import time
import zlib
from collections import defaultdict
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import astuple, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from autotft.config import RANKED_TFT_QUEUE_ID
from autotft.meta.boards import Board, TraitState, Unit, parse_participant, patch_from_version, patch_sort_key

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    match_id      TEXT PRIMARY KEY,
    region        TEXT NOT NULL,
    game_datetime INTEGER NOT NULL,
    game_version  TEXT NOT NULL,
    patch         TEXT NOT NULL,
    set_number    INTEGER,
    queue_id      INTEGER,
    kept          INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS matches_by_set ON matches(set_number, queue_id, patch);
CREATE TABLE IF NOT EXISTS boards (
    match_id  TEXT NOT NULL,
    puuid     TEXT NOT NULL,
    placement INTEGER NOT NULL,
    level     INTEGER NOT NULL,
    augments  TEXT NOT NULL,
    units     TEXT NOT NULL,
    traits    TEXT NOT NULL,
    PRIMARY KEY (match_id, puuid)
);
CREATE TABLE IF NOT EXISTS raw_matches (
    match_id TEXT PRIMARY KEY,
    data     BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS patches (
    set_number    INTEGER NOT NULL,
    label         TEXT NOT NULL,
    start_ms      INTEGER NOT NULL,
    fingerprint   TEXT NOT NULL,
    source        TEXT,
    last_seen_ms  INTEGER NOT NULL,
    PRIMARY KEY (set_number, label)
);
CREATE TABLE IF NOT EXISTS players (
    puuid         TEXT PRIMARY KEY,
    platform      TEXT NOT NULL,
    tier          TEXT,
    division      TEXT,
    league_points INTEGER,
    updated_at    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS finishes (
    match_id           TEXT NOT NULL,
    puuid              TEXT NOT NULL,
    placement          INTEGER NOT NULL,
    last_round         INTEGER,
    time_eliminated    REAL,
    gold_left          INTEGER,
    damage_to_players  INTEGER,
    players_eliminated INTEGER,
    level              INTEGER,
    game_length        REAL,
    PRIMARY KEY (match_id, puuid)
);
CREATE TABLE IF NOT EXISTS player_ranks (
    puuid TEXT NOT NULL,
    at    INTEGER NOT NULL,
    tier  TEXT,
    PRIMARY KEY (puuid, at)
);
CREATE TABLE IF NOT EXISTS teams (
    match_id TEXT NOT NULL,
    puuid    TEXT NOT NULL,
    team     INTEGER NOT NULL,
    PRIMARY KEY (match_id, puuid)
);
CREATE TABLE IF NOT EXISTS crawled (
    puuid TEXT PRIMARY KEY,
    at    INTEGER NOT NULL
);
"""


@dataclass(frozen=True)
class Patch:
    """A patch of the game and its first moment: the exact one, a guess from the game files (the
    moment AutoTFT saw them change), or one started by hand."""

    set_number: int
    label: str
    start_ms: int
    fingerprint: str
    source: str | None
    last_seen_ms: int

    @property
    def started_at(self) -> datetime | None:
        return datetime.fromtimestamp(self.start_ms / 1000, timezone.utc) if self.start_ms else None

    @property
    def exact(self) -> bool:
        """Named and dated by MetaTFT (see ``autotft.meta.livepatch``)."""
        return (self.source or "").startswith(EXACT)

    @property
    def by_hand(self) -> bool:
        """Started with the hotfix button."""
        return (self.source or "").startswith(BY_HAND)


EXACT, BY_HAND = "metatft", "hotfix:"
# A guess this close before an exact patch was that patch: the game files change up to a day early,
# and the results only point to a day.
GUESS_MARGIN_MS = 2 * 24 * 3600 * 1000
_PUBLISHED = re.compile(r"ddragon:(\d+(?:\.\d+)+)")


def published_version(source: str | None) -> str | None:
    """The version Riot published in its version list (``16.24.1``), read from a game data source."""
    match = _PUBLISHED.search(source or "")
    return match.group(1) if match else None


def _with_version(source: str | None, version: str | None) -> str | None:
    """A patch's source with the version Riot published last, so the next check of the game files
    sees nothing new."""
    if not version:
        return source
    if published_version(source):
        return _PUBLISHED.sub(f"ddragon:{version}", source, count=1)
    return f"{source} ddragon:{version}" if source else f"ddragon:{version}"


def _now_ms() -> int:
    return int(time.time() * 1000)


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path))
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    # -- writes ----------------------------------------------------------------
    def has_match(self, match_id: str) -> bool:
        return self.conn.execute("SELECT 1 FROM matches WHERE match_id = ?", (match_id,)).fetchone() is not None

    def add_match(
        self,
        match: dict,
        region: str,
        *,
        queue_id: int | Iterable[int] = RANKED_TFT_QUEUE_ID,
        set_number: int | None = None,
        keep_raw: bool = True,
    ) -> bool:
        """Store a TFT-MATCH-V1 payload. Boards are kept only for the wanted queues and set; each
        game keeps its queue, so ranked and Double Up boards are always read apart.

        Returns ``True`` when the match's boards were kept.
        """
        metadata = match.get("metadata") or {}
        info = match.get("info") or {}
        match_id = metadata.get("match_id") or info.get("gameId")
        if not match_id:
            raise ValueError("Match payload without a match id")
        match_id = str(match_id)
        game_version = str(info.get("game_version") or "")
        patch = patch_from_version(game_version)
        match_queue = info.get("queue_id") or info.get("queueId")
        match_set = info.get("tft_set_number")
        game_datetime = int(info.get("game_datetime") or 0)
        if patch == "unknown" and match_set:
            # Since Set 19 the version string carries no number ("TFT Unreal Version ?.?.?.?"):
            # date the match against the game data versions AutoTFT has seen.
            patch = self.patch_label_at(match_set, game_datetime)
        wanted = {queue_id} if isinstance(queue_id, int) else set(queue_id)
        kept = match_queue in wanted and (set_number is None or match_set == set_number)
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO matches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    match_id,
                    region,
                    game_datetime,
                    game_version,
                    patch,
                    match_set,
                    match_queue,
                    int(kept),
                ),
            )
            if not kept:
                return False
            for raw in info.get("participants") or []:
                board = parse_participant(raw, match_id=match_id, patch=patch)
                self.conn.execute(
                    "INSERT OR REPLACE INTO boards VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        match_id,
                        board.puuid,
                        board.placement,
                        board.level,
                        json.dumps(board.augments),
                        json.dumps([[u.character_id, u.stars, list(u.items)] for u in board.units]),
                        json.dumps(
                            [[t.name, t.num_units, t.style, t.tier_current, t.tier_total] for t in board.traits]
                        ),
                    ),
                )
            self._add_finishes(match_id, info)
            self._add_teams(match_id, info)
            if keep_raw:
                payload = zlib.compress(json.dumps(match, separators=(",", ":")).encode("utf-8"), 6)
                self.conn.execute("INSERT OR REPLACE INTO raw_matches VALUES (?, ?)", (match_id, payload))
        return True

    def _add_finishes(self, match_id: str, info: dict) -> None:
        """How each player's game ended, in columns of their own: the round, gold, damage, kills."""

        def num(value, kind=int):
            return kind(value) if isinstance(value, (int, float)) else None

        self.conn.executemany(
            "INSERT OR REPLACE INTO finishes VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    match_id,
                    raw.get("puuid") or "",
                    int(raw.get("placement") or 8),
                    num(raw.get("last_round")),
                    num(raw.get("time_eliminated"), float),
                    num(raw.get("gold_left")),
                    num(raw.get("total_damage_to_players")),
                    num(raw.get("players_eliminated")),
                    num(raw.get("level")),
                    num(info.get("game_length"), float),
                )
                for raw in info.get("participants") or []
            ],
        )

    def forget_skipped(self, queue_id: int, set_number: int) -> int:
        """Forget the games of ``queue_id`` and ``set_number`` that were read but not kept (an
        older AutoTFT kept ranked games only), so the next crawl fetches them again. Returns them."""
        with self.conn:
            cursor = self.conn.execute(
                "DELETE FROM matches WHERE kept = 0 AND queue_id = ? AND set_number = ?", (queue_id, set_number)
            )
        return cursor.rowcount

    def _add_teams(self, match_id: str, info: dict) -> None:
        """The team of each player of a Double Up game (``partner_group_id``); nothing for solo games."""
        rows = [
            (match_id, raw.get("puuid") or "", int(raw["partner_group_id"]))
            for raw in info.get("participants") or []
            if isinstance(raw.get("partner_group_id"), int)
        ]
        self.conn.executemany("INSERT OR REPLACE INTO teams VALUES (?, ?, ?)", rows)

    def backfill_teams(self, queue_id: int) -> int:
        """Fill ``teams`` for kept games of ``queue_id`` stored before it existed, from their raw payloads."""
        rows = self.conn.execute(
            "SELECT r.match_id, r.data FROM raw_matches r JOIN matches m ON m.match_id = r.match_id "
            "WHERE m.kept = 1 AND m.queue_id = ? AND NOT EXISTS (SELECT 1 FROM teams t WHERE t.match_id = r.match_id)",
            (queue_id,),
        ).fetchall()
        with self.conn:
            for match_id, blob in rows:
                self._add_teams(match_id, json.loads(zlib.decompress(blob)).get("info") or {})
        return len(rows)

    def teams(self, match_ids: Iterable[str]) -> dict[tuple[str, str], int]:
        """``(match_id, puuid) -> team`` for the Double Up games among ``match_ids``."""
        ids = list(match_ids)
        out: dict[tuple[str, str], int] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            rows = self.conn.execute(
                f"SELECT match_id, puuid, team FROM teams WHERE match_id IN ({','.join('?' * len(chunk))})", chunk
            )
            out.update({(m, p): t for m, p, t in rows})
        return out

    def backfill_finishes(self) -> int:
        """Fill ``finishes`` for kept games stored before it existed, from their raw payloads."""
        rows = self.conn.execute(
            "SELECT r.match_id, r.data FROM raw_matches r JOIN matches m ON m.match_id = r.match_id "
            "WHERE m.kept = 1 AND NOT EXISTS (SELECT 1 FROM finishes f WHERE f.match_id = r.match_id)"
        ).fetchall()
        with self.conn:
            for match_id, blob in rows:
                self._add_finishes(match_id, json.loads(zlib.decompress(blob)).get("info") or {})
        return len(rows)

    def prune_raw(self, set_number: int, keep_patches: Iterable[str], keep_ids: Iterable[str] = ()) -> int:
        """Drop the raw payloads of games outside ``keep_patches`` of ``set_number`` (older sets too),
        except ``keep_ids``. Boards and end-of-game fields stay. Returns the payloads dropped."""
        self.backfill_finishes()  # the end-of-game fields come from the raw payloads: read them first
        keep_patches, keep_ids = list(keep_patches), set(keep_ids)
        marks = ",".join("?" * len(keep_patches)) or "''"
        rows = self.conn.execute(
            "SELECT r.match_id FROM raw_matches r JOIN matches m ON m.match_id = r.match_id "
            f"WHERE m.set_number IS NOT ? OR m.patch NOT IN ({marks})",
            [set_number, *keep_patches],
        ).fetchall()
        drop = [(m,) for (m,) in rows if m not in keep_ids]
        with self.conn:
            self.conn.executemany("DELETE FROM raw_matches WHERE match_id = ?", drop)
        return len(drop)

    def field_survey(self, set_number: int | None = None, limit: int = 500) -> dict[str, dict[str, int]]:
        """Which fields Riot's payloads carry, and in how many of the latest ``limit`` raw games:
        ``{"info": {...}, "participant": {...}, "unit": {...}}``, counted once per game."""
        query = "SELECT r.data FROM raw_matches r JOIN matches m ON m.match_id = r.match_id"
        params: list = []
        if set_number is not None:
            query += " WHERE m.set_number = ?"
            params.append(set_number)
        query += " ORDER BY m.game_datetime DESC LIMIT ?"
        survey: dict[str, dict[str, int]] = {"info": {}, "participant": {}, "unit": {}}
        for (blob,) in self.conn.execute(query, [*params, limit]):
            info = json.loads(zlib.decompress(blob)).get("info") or {}
            seen = {
                "info": set(info),
                "participant": {k for p in info.get("participants") or [] for k in p},
                "unit": {k for p in info.get("participants") or [] for u in p.get("units") or [] for k in u},
            }
            for part, keys in seen.items():
                for key in keys:
                    survey[part][key] = survey[part].get(key, 0) + 1
        return survey

    def matches_short_of_ranks(self, prefix: str, set_number: int | None, min_known: int, limit: int) -> list[str]:
        """Kept games of one platform (match ids ``EUW1_...``) with fewer than ``min_known`` ranked
        players known and someone left to ask, newest first: the ones whose elo band is still a guess."""
        query = (
            "SELECT m.match_id FROM matches m JOIN boards b ON b.match_id = m.match_id "
            "LEFT JOIN players p ON p.puuid = b.puuid "
            "WHERE m.kept = 1 AND m.match_id LIKE ? AND (? IS NULL OR m.set_number = ?) "
            "GROUP BY m.match_id HAVING COUNT(p.tier) < ? AND COUNT(p.puuid) < COUNT(*) "
            "ORDER BY m.game_datetime DESC LIMIT ?"
        )
        rows = self.conn.execute(query, (f"{prefix}_%", set_number, set_number, min_known, limit))
        return [r[0] for r in rows]

    def match_puuids(self, match_id: str) -> list[str]:
        rows = self.conn.execute("SELECT puuid FROM boards WHERE match_id = ? ORDER BY placement", (match_id,))
        return [r[0] for r in rows]

    def ranked_count(self, puuids: Iterable[str]) -> int:
        """How many of these players have a known tier."""
        puuids = list(puuids)
        if not puuids:
            return 0
        marks = ",".join("?" * len(puuids))
        query = f"SELECT COUNT(*) FROM players WHERE tier IS NOT NULL AND puuid IN ({marks})"
        return int(self.conn.execute(query, puuids).fetchone()[0])

    def known_players(self) -> set[str]:
        return {r[0] for r in self.conn.execute("SELECT puuid FROM players")}

    def upsert_players(self, platform: str, entries: Iterable[dict]) -> None:
        """The latest rank of each player, plus a dated snapshot when it changed: a game is then
        ranked with the tier its players had when it was played, not their tier today."""
        now = int(time.time())
        entries = [e for e in entries if e.get("puuid")]
        latest = self._latest_tiers([e["puuid"] for e in entries])
        with self.conn:
            self.conn.executemany(
                "INSERT OR IGNORE INTO player_ranks VALUES (?, ?, ?)",
                [(e["puuid"], now, e.get("tier")) for e in entries
                 if e["puuid"] not in latest or latest[e["puuid"]] != e.get("tier")],
            )
            self.conn.executemany(
                "INSERT OR REPLACE INTO players VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (e["puuid"], platform, e.get("tier"), e.get("rank"), e.get("leaguePoints"), now)
                    for e in entries
                    if e.get("puuid")
                ],
            )

    def _latest_tiers(self, puuids: list[str]) -> dict[str, str | None]:
        out: dict[str, str | None] = {}
        for start in range(0, len(puuids), 500):
            chunk = puuids[start : start + 500]
            rows = self.conn.execute(
                "SELECT r.puuid, r.tier FROM player_ranks r JOIN (SELECT puuid, MAX(at) AS at FROM player_ranks "
                f"WHERE puuid IN ({','.join('?' * len(chunk))}) GROUP BY puuid) l ON l.puuid = r.puuid AND l.at = r.at",
                chunk,
            )
            out.update(dict(rows.fetchall()))
        return out

    def mark_crawled(self, puuids: Iterable[str], *, at: int | None = None) -> None:
        """Remember when each player's match list was last read, so the next run starts with others."""
        at = int(time.time()) if at is None else at
        with self.conn:
            self.conn.executemany("INSERT OR REPLACE INTO crawled VALUES (?, ?)", [(p, at) for p in puuids])

    def last_crawled(self) -> dict[str, int]:
        return dict(self.conn.execute("SELECT puuid, at FROM crawled").fetchall())

    # -- reads -----------------------------------------------------------------
    def patch_counts(self, set_number: int, queue_id: int = RANKED_TFT_QUEUE_ID) -> list[tuple[str, int]]:
        """Kept matches per patch, newest patch first (the one with the most recent game)."""
        rows = self.conn.execute(
            "SELECT patch, COUNT(*), MAX(game_datetime) FROM matches "
            "WHERE kept = 1 AND set_number = ? AND queue_id = ? GROUP BY patch",
            (set_number, queue_id),
        ).fetchall()
        rows.sort(key=lambda r: (r[2] or 0, patch_sort_key(r[0])), reverse=True)
        return [(p, n) for p, n, _ in rows]

    def input_marks(self, set_number: int) -> list:
        """What the stats are computed from, in a few numbers: the games, the ranks read and the
        patches. Two equal marks mean the stats would come out the same."""
        q = self.conn.execute
        return [
            q("SELECT COUNT(*), MAX(game_datetime) FROM matches WHERE set_number = ? AND kept = 1", (set_number,)).fetchone(),
            q("SELECT COUNT(*), MAX(updated_at), COUNT(tier) FROM players").fetchone(),
            q("SELECT COUNT(*) FROM player_ranks").fetchone(),
            q("SELECT label, start_ms FROM patches WHERE set_number = ? ORDER BY start_ms", (set_number,)).fetchall(),
        ]

    def count_boards(self, set_number: int) -> int:
        return self.conn.execute(
            "SELECT COUNT(*) FROM boards b JOIN matches m ON m.match_id = b.match_id WHERE m.set_number = ? AND m.kept = 1",
            (set_number,),
        ).fetchone()[0]

    # -- game data versions ("patches") ------------------------------------------
    def _patch_rows(self, set_number: int) -> list[Patch]:
        rows = self.conn.execute(
            "SELECT set_number, label, start_ms, fingerprint, source, last_seen_ms FROM patches "
            "WHERE set_number = ? ORDER BY start_ms",
            (set_number,),
        ).fetchall()
        return [Patch(*row) for row in rows]

    def patches(self, set_number: int) -> list[Patch]:
        """Game data versions seen for a set, oldest first."""
        return self._patch_rows(set_number)

    def current_patch(self, set_number: int) -> Patch | None:
        rows = self._patch_rows(set_number)
        return rows[-1] if rows else None

    def patch_label_at(self, set_number: int, game_datetime_ms: int) -> str:
        row = self.conn.execute(
            "SELECT label FROM patches WHERE set_number = ? AND start_ms <= ? ORDER BY start_ms DESC LIMIT 1",
            (set_number, game_datetime_ms),
        ).fetchone()
        return row[0] if row else f"Set {set_number}"

    def record_game_data(
        self,
        set_number: int,
        fingerprint: str,
        *,
        source: str | None = None,
        version_label: str | None = None,
        now_ms: int | None = None,
        guess: bool = True,
    ) -> tuple[Patch, bool]:
        """Note the game data seen now. Returns the current patch and whether it is new.

        The first version of a set covers every earlier game. A later change of the
        content starts a new patch at the moment it is first seen: matches have no
        patch number since Set 19, so this is how AutoTFT tells patches apart without
        MetaTFT. With ``guess`` off (:meth:`follow_patches` has the exact one), the
        change only belongs to the current patch.
        """
        now_ms = now_ms or _now_ms()
        current = self.current_patch(set_number)
        # A new number in Riot's version list is a new patch, even when the content we hash is the same.
        before, now = published_version(current.source if current else None), published_version(source)
        republished = bool(before and now and before != now)
        if current is not None and (not guess or (current.fingerprint == fingerprint and not republished)):
            source = _with_version(current.source, now)
            return self._put_patch(replace(current, fingerprint=fingerprint, source=source, last_seen_ms=now_ms)), False
        if current is None:
            label, start_ms = version_label or f"Set {set_number}", 0
        else:
            day = datetime.fromtimestamp(now_ms / 1000, timezone.utc).strftime("%Y-%m-%d")
            label, start_ms = version_label or f"Set {set_number} · {day}", now_ms
        taken = {p.label for p in self._patch_rows(set_number)}
        base, suffix = label, 2
        while label in taken:
            label = f"{base} ({suffix})"
            suffix += 1
        patch = self._put_patch(Patch(set_number, label, start_ms, fingerprint, source, now_ms))
        self.relabel_matches(set_number)
        return patch, True

    def _put_patch(self, patch: Patch) -> Patch:
        with self.conn:
            self.conn.execute("INSERT OR REPLACE INTO patches VALUES (?, ?, ?, ?, ?, ?)", astuple(patch))
        return patch

    def follow_patches(
        self, set_number: int, live: Sequence[tuple[str, int]], *, now_ms: int | None = None
    ) -> tuple[Patch, bool] | None:
        """Take the exact patches, ``(label, start_ms)`` oldest first, the last one being played now.
        The ones AutoTFT guessed around them go, and every game is dated again. Returns the current
        patch and whether it is new; ``None`` before any game data."""
        rows = self._patch_rows(set_number)
        if not rows or not live:
            return None
        now_ms = now_ms or _now_ms()
        # The first patch of a set covers all of it, like the first version of its game data.
        dates = {label: 0 if label == f"{set_number}.1" else start_ms for label, start_ms in live}
        newest = live[-1][0]
        known = {p.label: p.start_ms for p in rows if p.exact}
        is_new = newest not in known
        if all(known.get(label) == start_ms for label, start_ms in dates.items()) and (
            rows[-1].label == newest or (rows[-1].by_hand and not is_new)
        ):
            return rows[-1], False
        first, last = min(dates.values()), dates[newest]

        def replaced(patch: Patch) -> bool:
            if patch.start_ms <= 0:
                return first == 0
            if patch.exact:
                return patch.start_ms > last  # MetaTFT took it back
            if patch.by_hand and not is_new and patch.start_ms > last:
                return False  # started since: MetaTFT has not named it yet, or it was a mistake
            return patch.start_ms >= first - GUESS_MARGIN_MS

        source = _with_version(EXACT, published_version(rows[-1].source))
        with self.conn:
            self.conn.executemany(
                "DELETE FROM patches WHERE set_number = ? AND label = ?",
                [(set_number, p.label) for p in rows if replaced(p)],
            )
        for label, start_ms in dates.items():
            self._put_patch(Patch(set_number, label, start_ms, rows[-1].fingerprint, source, now_ms))
        self.relabel_matches(set_number)
        return self.current_patch(set_number), is_new

    def start_hotfix(self, set_number: int, *, at_ms: int | None = None, detected: bool = False) -> Patch | None:
        """Start a new patch at ``at_ms`` (default now) with the same game data: a hotfix changes
        numbers on Riot's servers, which neither the version list nor the game files show.
        Returns None if no patch is known yet or ``at_ms`` is not after the current patch's start."""
        current = self.current_patch(set_number)
        at_ms = _now_ms() if at_ms is None else at_ms
        if current is None or at_ms <= current.start_ms:
            return None
        day = datetime.fromtimestamp(at_ms / 1000, timezone.utc).strftime("%Y-%m-%d")
        base = f"{current.label.split(' · ')[0].split(' (')[0]} · hotfix {day}"
        taken = {p.label for p in self._patch_rows(set_number)}
        label, suffix = base, 2
        while label in taken:
            label = f"{base} ({suffix})"
            suffix += 1
        source = _with_version(BY_HAND + ("detected" if detected else "manual"), published_version(current.source))
        patch = self._put_patch(Patch(set_number, label, at_ms, current.fingerprint, source, _now_ms()))
        self.relabel_matches(set_number)
        return patch

    def undo_hotfix(self, set_number: int) -> Patch | None:
        """Take back the newest patch if the hotfix button started it: its games go back to the patch
        before. Returns that one, ``None`` when there is nothing to undo."""
        rows = self._patch_rows(set_number)
        if len(rows) < 2 or not rows[-1].by_hand:
            return None
        before, last = rows[-2:]
        with self.conn:
            self.conn.execute("DELETE FROM patches WHERE set_number = ? AND label = ?", (set_number, last.label))
        source = _with_version(before.source, published_version(last.source))
        before = self._put_patch(replace(before, fingerprint=last.fingerprint, source=source, last_seen_ms=last.last_seen_ms))
        self.relabel_matches(set_number)
        return before

    def relabel_matches(self, set_number: int) -> int:
        """Re-date matches without a readable version against the known patches."""
        changed = []
        rows = self.conn.execute(
            "SELECT match_id, game_version, game_datetime, patch FROM matches WHERE set_number = ?", (set_number,)
        ).fetchall()
        for match_id, game_version, game_datetime, patch in rows:
            if patch_from_version(game_version) != "unknown":
                continue
            label = self.patch_label_at(set_number, game_datetime)
            if label != patch:
                changed.append((label, match_id))
        if changed:
            with self.conn:
                self.conn.executemany("UPDATE matches SET patch = ? WHERE match_id = ?", changed)
        return len(changed)

    def match_regions(self, match_ids: Iterable[str]) -> dict[str, str]:
        ids = list(match_ids)
        out: dict[str, str] = {}
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            rows = self.conn.execute(
                f"SELECT match_id, region FROM matches WHERE match_id IN ({','.join('?' * len(chunk))})", chunk
            )
            out.update(dict(rows.fetchall()))
        return out

    def region_counts(
        self, set_number: int, patches: Iterable[str], *, queue_id: int = RANKED_TFT_QUEUE_ID
    ) -> dict[str, int]:
        patch_list = list(patches)
        if not patch_list:
            return {}
        rows = self.conn.execute(
            f"SELECT region, COUNT(*) FROM matches WHERE kept = 1 AND set_number = ? AND queue_id = ? "
            f"AND patch IN ({','.join('?' * len(patch_list))}) GROUP BY region",
            [set_number, queue_id, *patch_list],
        ).fetchall()
        return {region: n for region, n in rows}

    def player_tiers(
        self, set_number: int, *, queue_id: int = RANKED_TFT_QUEUE_ID, patches: Iterable[str] | None = None
    ) -> Iterator[tuple[str, str]]:
        """``(match_id, tier)`` for each player of a kept game whose rank AutoTFT knows: the tier of
        the latest snapshot taken before the game ended (or the first one after, when the player
        was only read later), else the player's current tier."""
        query = (
            "SELECT b.match_id, b.puuid, m.game_datetime, p.tier FROM boards b JOIN matches m ON m.match_id = b.match_id "
            "JOIN players p ON p.puuid = b.puuid "
            "WHERE m.kept = 1 AND m.set_number = ? AND m.queue_id = ?"
        )
        params: list = [set_number, queue_id]
        if patches is not None:
            patch_list = list(patches)
            if not patch_list:
                return
            query += f" AND m.patch IN ({','.join('?' * len(patch_list))})"
            params.extend(patch_list)
        rows = self.conn.execute(query, params).fetchall()
        snapshots: dict[str, list[tuple[int, str | None]]] = defaultdict(list)
        for puuid, at, tier in self.conn.execute("SELECT puuid, at, tier FROM player_ranks ORDER BY puuid, at"):
            snapshots[puuid].append((at, tier))
        for match_id, puuid, played_ms, current in rows:
            history = snapshots.get(puuid)
            tier = current
            if history:
                played = (played_ms or 0) // 1000
                before = [t for at, t in history if at <= played]
                tier = before[-1] if before else history[0][1]
            if tier:
                yield match_id, tier

    def iter_boards(
        self, set_number: int, *, queue_id: int = RANKED_TFT_QUEUE_ID, patches: Iterable[str] | None = None
    ) -> Iterator[Board]:
        query = (
            "SELECT b.match_id, b.puuid, b.placement, b.level, m.patch, b.augments, b.units, b.traits, m.game_datetime "
            "FROM boards b JOIN matches m ON m.match_id = b.match_id "
            "WHERE m.kept = 1 AND m.set_number = ? AND m.queue_id = ?"
        )
        params: list = [set_number, queue_id]
        patch_list = list(patches) if patches is not None else None
        if patch_list is not None:
            if not patch_list:
                return
            query += f" AND m.patch IN ({','.join('?' * len(patch_list))})"
            params.extend(patch_list)
        for match_id, puuid, placement, level, patch, augments, units, traits, played_at in self.conn.execute(query, params):
            yield Board(
                match_id=match_id,
                puuid=puuid,
                placement=placement,
                level=level,
                patch=patch,
                augments=tuple(json.loads(augments)),
                units=tuple(Unit(c, s, tuple(i)) for c, s, i in json.loads(units)),
                traits=tuple(TraitState(*t) for t in json.loads(traits)),
                played_at=int(played_at or 0),
            )

    def daily_matches(self, days: int = 14, *, now_ms: int | None = None) -> list[dict]:
        """Games in the database per day they were played (UTC), newest first: kept ones (ranked,
        current set) and every one read, by routing region."""
        since = (now_ms if now_ms is not None else _now_ms()) - days * 86_400_000
        rows = self.conn.execute(
            "SELECT date(game_datetime / 1000, 'unixepoch') AS day, region, SUM(kept), COUNT(*) "
            "FROM matches WHERE game_datetime >= ? GROUP BY day, region ORDER BY day DESC",
            (since,),
        ).fetchall()
        out: dict[str, dict] = {}
        for day, region, kept, seen in rows:
            entry = out.setdefault(day, {"day": day, "kept": 0, "seen": 0, "regions": {}})
            entry["kept"] += int(kept or 0)
            entry["seen"] += int(seen)
            entry["regions"][region] = int(kept or 0)
        return list(out.values())

    def summary(self) -> dict:
        def scalar(sql: str) -> int:
            return int(self.conn.execute(sql).fetchone()[0])

        return {
            "matches_seen": scalar("SELECT COUNT(*) FROM matches"),
            "matches_kept": scalar("SELECT COUNT(*) FROM matches WHERE kept = 1"),
            "boards": scalar("SELECT COUNT(*) FROM boards"),
            "players": scalar("SELECT COUNT(*) FROM players"),
        }
