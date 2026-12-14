"""Spot a hotfix from the games themselves: a sudden break in how champions do.

A hotfix changes numbers on Riot's servers. Since Set 19 the match data carries no version,
and the game files and the version list stay the same, so the only trace is in the results:
from one day to the next, several champions win or lose far more than chance allows.

For each day of the current patch, the games before and after it are compared champion by
champion: average place and play rate. A day is a likely hotfix when at least
MIN_SHIFTED_UNITS champions moved beyond the thresholds. The app shows it as a hint; the person
confirms it with the "hotfix" button, which starts a new patch there.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board

DAY_MS = 24 * 3600 * 1000
MIN_SIDE_MATCHES = 150  # games on each side of a candidate day
MIN_UNIT_BOARDS = 40  # boards with the champion on each side
PLACE_SD = 2.29  # standard deviation of a place from 1 to 8
PLACE_Z = 3.5  # a change in average place this many standard errors away
PICK_Z = 5.0  # play rates drift as players learn the patch: a higher bar
MIN_SHIFTED_UNITS = 3


def _z_place(before: list[int], after: list[int]) -> float:
    se = PLACE_SD * math.sqrt(1 / len(before) + 1 / len(after))
    return (sum(after) / len(after) - sum(before) / len(before)) / se


def _z_rate(k1: int, n1: int, k2: int, n2: int) -> float:
    pooled = (k1 + k2) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2)) if 0 < pooled < 1 else 0
    return (k2 / n2 - k1 / n1) / se if se else 0.0


def _shifted(before: Sequence[Board], after: Sequence[Board], gamedata: GameData | None) -> list[dict]:
    places: dict[str, tuple[list[int], list[int]]] = defaultdict(lambda: ([], []))
    for side, boards in enumerate((before, after)):
        for board in boards:
            for unit_id in board.unit_ids:
                places[unit_id][side].append(board.placement)
    out = []
    for unit_id, (b, a) in places.items():
        if len(b) < MIN_UNIT_BOARDS or len(a) < MIN_UNIT_BOARDS:
            continue
        z_place = _z_place(b, a)
        z_pick = _z_rate(len(b), len(before), len(a), len(after))
        if abs(z_place) >= PLACE_Z or abs(z_pick) >= PICK_Z:
            out.append(
                {
                    "id": unit_id,
                    "name": gamedata.champion_name(unit_id) if gamedata else unit_id,
                    "avg_before": round(sum(b) / len(b), 2),
                    "avg_after": round(sum(a) / len(a), 2),
                    "pick_before": round(len(b) / len(before), 3),
                    "pick_after": round(len(a) / len(after), 3),
                    "score": round(max(abs(z_place), abs(z_pick) * PLACE_Z / PICK_Z), 1),
                }
            )
    out.sort(key=lambda u: -u["score"])
    return out


def detect_hotfix(boards: Sequence[Board], gamedata: GameData | None, *, patch_start_ms: int = 0) -> dict | None:
    """The day of the current patch after which champions changed the most, if it looks like a
    hotfix: ``{"at": ISO start of that day (UTC), "units": [...]}``; None otherwise."""
    dated = sorted((b for b in boards if b.played_at and b.played_at >= patch_start_ms), key=lambda b: b.played_at)
    if not dated:
        return None
    matches = {}
    for board in dated:
        matches.setdefault(board.match_id, board.played_at)
    first = datetime.fromtimestamp(dated[0].played_at / 1000, timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    last_ms = dated[-1].played_at
    best = None
    day = first + timedelta(days=1)
    while day.timestamp() * 1000 <= last_ms:
        cut = int(day.timestamp() * 1000)
        n_before = sum(1 for t in matches.values() if t < cut)
        n_after = len(matches) - n_before
        if n_before >= MIN_SIDE_MATCHES and n_after >= MIN_SIDE_MATCHES:
            before = [b for b in dated if b.played_at < cut]
            after = [b for b in dated if b.played_at >= cut]
            units = _shifted(before, after, gamedata)
            # A step change scores highest at the day it happened, as with any change-point test.
            score = sum(u["score"] for u in units)
            if len(units) >= MIN_SHIFTED_UNITS and (best is None or score > best["score"]):
                best = {"at": day.isoformat(timespec="seconds"), "at_ms": cut, "games_before": n_before,
                        "games_after": n_after, "units": units[:6], "shifted": len(units), "score": round(score, 1)}
        day += timedelta(days=1)
    return best
