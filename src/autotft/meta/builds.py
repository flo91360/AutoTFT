"""Finer comps: the builds inside a comp, and comp ids that last from one patch to the next.

A comp groups boards around a carry and a main trait. Inside it, players reach different
end boards: a 5-cost in place of another, or an emblem that opens a trait. ``comp_builds``
splits a comp's games by those key choices (the flex 4- and 5-cost units and the emblems
held) and measures each against the comp's average.

``keep_ids`` gives a comp the id it had in the previous stats when it is the same comp under
another name (its main trait changed, for instance), so favourites, the focus page and the
trends keep following it.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Sequence

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.meta.boosts import emblem_traits
from autotft.meta.comps import is_capstone, profile_similarity

KEY_COST = 4  # flex units this expensive define a build
FLEX_MIN, FLEX_MAX = 0.1, 0.6  # a flex unit: on this share of the comp's boards (more: core)
MIN_BUILD_GAMES = 8
MIN_BUILD_SHARE = 0.05
MAX_BUILDS = 6
SAME_COMP = 0.6  # profile similarity to count as the same comp as last time


def build_key(
    board: Board, gamedata: GameData, flex: set[str], emblems: dict[str, str]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    units = tuple(sorted({u.character_id for u in board.units if u.character_id in flex}))
    held = set()
    for unit in board.units:
        own = gamedata.champion_traits(unit.character_id)
        held.update(emblems[i] for i in unit.items if i in emblems and emblems[i] not in own)
    return units, tuple(sorted(held))


def comp_builds(
    boards: Sequence[Board],
    unit_freq: dict[str, float],
    gamedata: GameData | None,
    comp_avg: float,
    prior_n: float,
    place_versus: Callable,
    names,
) -> list[dict]:
    """The comp's builds: its games split by flex 4-5 cost units and emblems, most played first.
    Builds with too few games are left out; an empty list when the comp plays one way."""
    if gamedata is None or not boards:
        return []
    flex = {
        api
        for api, f in unit_freq.items()
        if FLEX_MIN <= f < FLEX_MAX and gamedata.champion_cost(api) >= KEY_COST and not is_capstone(api, gamedata)
    }
    emblems = emblem_traits(gamedata)
    groups: dict[tuple, list[int]] = defaultdict(list)
    for board in boards:
        groups[build_key(board, gamedata, flex, emblems)].append(board.placement)
    floor = max(MIN_BUILD_GAMES, round(MIN_BUILD_SHARE * len(boards)))
    rows = []
    for (units, held), placements in groups.items():
        if len(placements) < floor or (not units and not held):
            continue
        rows.append(
            {
                "units": [names.champion(u) for u in units],
                "emblems": [names.trait(t) for t in held],
                "games": len(placements),
                "share": round(len(placements) / len(boards), 4),
                **place_versus(placements, comp_avg, prior_n),
            }
        )
    rows.sort(key=lambda r: (-r["games"], r["avg_placement"]))
    return rows[:MAX_BUILDS] if len(rows) > 1 or (rows and rows[0]["share"] < 0.9) else []


def keep_ids(comps: list[dict], previous: Sequence[dict] | None) -> None:
    """Give a comp whose id is new the id of the previous comp it matches: same carry and much
    the same units. Each old id goes to one comp at most; the old id is kept in ``former_ids``
    of nobody, the new one in ``also_known_as`` so links to it still resolve."""
    if not previous:
        return
    taken = {c["id"] for c in comps}
    old = [p for p in previous if p.get("id") and p["id"] not in taken]
    for comp in comps:
        if not old or comp["id"] in {p["id"] for p in previous}:
            continue
        carry = (comp.get("carry") or {}).get("id")
        profile = {u["id"]: u["frequency"] for u in comp.get("units", [])}
        best, best_score = None, SAME_COMP
        for prev in old:
            if (prev.get("carry") or {}).get("id") != carry:
                continue
            score = profile_similarity(profile, {u["id"]: u["frequency"] for u in prev.get("units", [])})
            if score >= best_score:
                best, best_score = prev, score
        if best is not None:
            comp["also_known_as"] = [comp["id"]]
            comp["id"] = best["id"]
            old.remove(best)
