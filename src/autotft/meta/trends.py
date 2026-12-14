"""Where each comp is heading: against the previous patch, and on Korea's servers.

Inside the stats' own games, ``recent_trend`` (stats.py) compares the last days with the days
before. This module adds two comparisons that need other games: the previous patch's boards,
and Korean boards, where a comp often rises a few days before it reaches Europe.
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Sequence

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.meta.comps import match_comp

MIN_OTHER_MATCHES = 150  # games of the previous patch or of Korea before comparing
MIN_COMP_BOARDS = 8


def comp_shares(boards: Sequence[Board], comps: Sequence[dict], gamedata: GameData | None) -> dict[str, dict]:
    """Play rate and average place of each described comp among ``boards``."""
    by_comp: dict[str, list[int]] = defaultdict(list)
    for board in boards:
        comp = match_comp(board, comps, gamedata)
        if comp is not None:
            by_comp[comp["id"]].append(board.placement)
    return {
        comp_id: {"play_rate": round(len(p) / len(boards), 4), "avg_placement": round(statistics.fmean(p), 3), "games": len(p)}
        for comp_id, p in by_comp.items()
        if len(p) >= MIN_COMP_BOARDS
    }


def attach_trends(
    comps: list[dict], gamedata: GameData | None, *, previous: Sequence[Board] = (), korea: Sequence[Board] = ()
) -> None:
    """Add ``trend["patch"]`` (against the previous patch) and ``trend["korea"]`` (the play rate in
    Korea against here) to each comp, when there are enough games to compare."""
    sides = {}
    if len({b.match_id for b in previous}) >= MIN_OTHER_MATCHES:
        sides["patch"] = comp_shares(previous, comps, gamedata)
    if len({b.match_id for b in korea}) >= MIN_OTHER_MATCHES:
        sides["korea"] = comp_shares(korea, comps, gamedata)
    for comp in comps:
        for side, shares in sides.items():
            other = shares.get(comp["id"])
            entry = {"play_rate": other["play_rate"] if other else 0.0, "avg_placement": other["avg_placement"] if other else None}
            if other:
                entry["place_change"] = round(comp["avg_placement_raw"] - other["avg_placement"], 3) if comp.get("avg_placement_raw") else None
            # New this patch or unseen in Korea counts as a rise from zero.
            entry["play_change"] = round(comp["play_rate"] / other["play_rate"] - 1, 3) if other and other["play_rate"] else None
            comp.setdefault("trend", None)
            comp["trend"] = {**(comp["trend"] or {}), side: entry}
