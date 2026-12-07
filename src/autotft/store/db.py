"""SQLite storage for crawled matches and their final boards."""

from __future__ import annotations

import json
import sqlite3
import time
import zlib
from collections.abc import Iterable, Iterator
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
CREATE TABLE IF NOT EXISTS players (
    puuid         TEXT PRIMARY KEY,
    platform      TEXT NOT NULL,
    tier          TEXT,
    division      TEXT,
    league_points INTEGER,
    updated_at    INTEGER NOT NULL
);
"""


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
        queue_id: int = RANKED_TFT_QUEUE_ID,
        set_number: int | None = None,
        keep_raw: bool = True,
    ) -> bool:
        """Store a TFT-MATCH-V1 payload. Boards are kept only for the wanted queue and set.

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
        if patch == "unknown" and match_set:
            # Since Set 19 the version string carries no number ("TFT Unreal Version ?.?.?.?").
            patch = f"Set {match_set}"
        kept = match_queue == queue_id and (set_number is None or match_set == set_number)
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO matches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    match_id,
                    region,
                    int(info.get("game_datetime") or 0),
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
            if keep_raw:
                payload = zlib.compress(json.dumps(match, separators=(",", ":")).encode("utf-8"), 6)
                self.conn.execute("INSERT OR REPLACE INTO raw_matches VALUES (?, ?)", (match_id, payload))
        return True

    def upsert_players(self, platform: str, entries: Iterable[dict]) -> None:
        now = int(time.time())
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO players VALUES (?, ?, ?, ?, ?, ?)",
                [
                    (e["puuid"], platform, e.get("tier"), e.get("rank"), e.get("leaguePoints"), now)
                    for e in entries
                    if e.get("puuid")
                ],
            )

    # -- reads -----------------------------------------------------------------
    def patch_counts(self, set_number: int, queue_id: int = RANKED_TFT_QUEUE_ID) -> list[tuple[str, int]]:
        """Kept matches per patch, newest patch first."""
        rows = self.conn.execute(
            "SELECT patch, COUNT(*) FROM matches WHERE kept = 1 AND set_number = ? AND queue_id = ? GROUP BY patch",
            (set_number, queue_id),
        ).fetchall()
        return sorted(((p, n) for p, n in rows), key=lambda r: patch_sort_key(r[0]), reverse=True)

    def iter_boards(
        self, set_number: int, *, queue_id: int = RANKED_TFT_QUEUE_ID, patches: Iterable[str] | None = None
    ) -> Iterator[Board]:
        query = (
            "SELECT b.match_id, b.puuid, b.placement, b.level, m.patch, b.augments, b.units, b.traits "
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
        for match_id, puuid, placement, level, patch, augments, units, traits in self.conn.execute(query, params):
            yield Board(
                match_id=match_id,
                puuid=puuid,
                placement=placement,
                level=level,
                patch=patch,
                augments=tuple(json.loads(augments)),
                units=tuple(Unit(c, s, tuple(i)) for c, s, i in json.loads(units)),
                traits=tuple(TraitState(*t) for t in json.loads(traits)),
            )

    def summary(self) -> dict:
        def scalar(sql: str) -> int:
            return int(self.conn.execute(sql).fetchone()[0])

        return {
            "matches_seen": scalar("SELECT COUNT(*) FROM matches"),
            "matches_kept": scalar("SELECT COUNT(*) FROM matches WHERE kept = 1"),
            "boards": scalar("SELECT COUNT(*) FROM boards"),
            "players": scalar("SELECT COUNT(*) FROM players"),
        }
