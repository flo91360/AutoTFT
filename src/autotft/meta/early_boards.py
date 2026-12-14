"""Early boards of a comp: one board per level, 4 to 7, that leads to it, and who holds its
items early, like the openers of comp sites.

Riot's match data only has final boards, so these boards are built, not measured. Three
things decide them: the synergies of the champions' traits, the comp's own units (a unit you
keep is never wasted), and the units that hold the items early. The carry's items go on the
comp's early holder (``autotft.meta.holders``); the items of the next unit that holds some
(often the tank) go on the cheap champion whose usual items match them best, from the
components each champion holds across all the games.

Locked champions (``autotft.gamedata.unlocks``) are not in the shop around 2-1: the level-4
board does without them, and each later level may add one more. This is a static reference,
the same for everyone, prepared before the game.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import NamedTuple

from autotft.gamedata.models import GameData
from autotft.gamedata.unlocks import unlocks_for
from autotft.meta.boards import Board
from autotft.meta.holders import ItemProfile, item_fit, item_profiles

# Level -> most 3-costs and 4-costs on the board: what the shop usually offers by then.
LEVELS = {4: (1, 0), 5: (2, 0), 6: (3, 0), 7: (4, 1)}
# When players usually reach each level.
STAGES = {4: "2-1", 5: "2-5", 6: "3-2", 7: "3-5"}
# Locked champions allowed on the board: none around 2-1, then one more per level.
LOCKED = {4: 0, 5: 1, 6: 2, 7: 3}

KEEP_WEIGHT = {4: 0.5, 5: 0.6, 6: 0.8, 7: 1.0}  # a unit of the final comp, times how often it is there
FINAL_TRAIT = 0.25  # a synergy the final comp also runs
HOLDER_WEIGHT = (1.25, 0.75)  # a holder for the carry's items, for the second holder's
COST_WEIGHT = 0.04  # cheaper boards are easier to find
DEAD_UNIT = 0.5  # a unit in no active synergy
CONTINUITY = 0.35  # each unit kept from the board of the level before
BEAM = 80  # boards kept at each size
GROW_FROM = 10  # best boards of a level also tried with one more unit at the next level

HOLDER_FIT, ALTERNATIVE_FIT = 1.0, 0.8  # the comp's early holder and its alternatives
MIN_FIT = 0.6  # weaker matches are not listed as early holders of the second items
MIN_BOARD_FIT = 0.6  # a unit on a board holds the items from this match on
ON_BOARD_BONUS = 0.1  # a holder already on the first boards is listed first unless clearly worse
MIN_ITEM_SHARE = 0.15  # items of the final holder that count
EARLY_HOLDERS = 3


def _ref(unit: dict) -> dict:
    return {k: unit.get(k) for k in ("id", "name", "cost", "icon")}


def _item_ref(item: dict) -> dict:
    return {k: item.get(k) for k in ("id", "name", "kind", "icon")}


def _item_groups(comp: dict) -> list[dict]:
    """Whose items to place early: the carry's, then the next unit holding items (often the tank)."""
    groups: list[dict] = []
    for unit in [comp.get("carry") or {}, *comp.get("key_units", []), *comp.get("item_holders", [])]:
        if not unit.get("id") or any(g["unit"]["id"] == unit["id"] for g in groups):
            continue
        items = [
            i for i in unit.get("items", []) if i.get("kind") == "completed" and i.get("frequency", 0) >= MIN_ITEM_SHARE
        ]
        if items:
            groups.append({"unit": unit, "items": items[:3]})
        if len(groups) == 2:
            break
    return groups


@dataclass(frozen=True)
class _Unit:
    id: str
    name: str
    cost: int
    icon: str | None
    traits: tuple[int, ...]  # indexes of its synergy traits
    locked: bool


class _State(NamedTuple):  # a tuple: built millions of times by the search
    board: tuple[int, ...]
    counts: tuple[int, ...]
    synergy: float
    keep: float
    finals: int
    fits: tuple[float, float]
    cost: int
    threes: int
    fours: int
    locked: int


class _Planner:
    """Searches the boards of one comp, size by size."""

    def __init__(self, units: list[_Unit], reach: list[list[int]], keep: list[float], final: set[int],
                 fits: list[tuple[float, float]]):
        self.units = units
        self.reach = reach
        self.keep = keep
        self.final = final
        self.fits = fits
        self.unit_traits = [u.traits for u in units]

    def allowed(self, state: _State, index: int, level: int) -> bool:
        unit = self.units[index]
        max_threes, max_fours = LEVELS[level]
        if unit.cost == 3 and state.threes >= max_threes:
            return False
        if unit.cost == 4 and state.fours >= max_fours:
            return False
        return not (unit.locked and state.locked >= LOCKED[level])

    def grow(self, state: _State, index: int, board: tuple[int, ...] | None = None) -> _State:
        unit = self.units[index]
        counts = list(state.counts)
        synergy, finals = state.synergy, state.finals
        for t in unit.traits:
            before, after = self.reach[t][counts[t]], self.reach[t][counts[t] + 1]
            counts[t] += 1
            synergy += 0.5 * (after - before)
            if t in self.final and after and not before:
                finals += 1
        fit = self.fits[index]
        return _State(
            board=board or tuple(sorted((*state.board, index))),
            counts=tuple(counts),
            synergy=synergy,
            keep=state.keep + self.keep[index],
            finals=finals,
            fits=(max(state.fits[0], fit[0]), max(state.fits[1], fit[1])),
            cost=state.cost + unit.cost,
            threes=state.threes + (unit.cost == 3),
            fours=state.fours + (unit.cost == 4),
            locked=state.locked + unit.locked,
        )

    def dead(self, state: _State) -> int:
        """Units whose traits reach no breakpoint on this board."""
        reach, counts, unit_traits = self.reach, state.counts, self.unit_traits
        n = 0
        for i in state.board:
            for t in unit_traits[i]:
                if reach[t][counts[t]]:
                    break
            else:
                n += 1
        return n

    def value(self, state: _State, level: int) -> float:
        return (
            state.synergy
            - DEAD_UNIT * self.dead(state)
            + KEEP_WEIGHT[level] * state.keep
            + FINAL_TRAIT * state.finals
            + HOLDER_WEIGHT[0] * state.fits[0]
            + HOLDER_WEIGHT[1] * state.fits[1]
            - COST_WEIGHT * state.cost
        )

    def search(self, beam: int = BEAM) -> dict[int, list[tuple[float, _State]]]:
        frontier = [_State((), (0,) * len(self.reach), 0.0, 0.0, 0, (0.0, 0.0), 0, 0, 0, 0)]
        found: dict[int, list[tuple[float, _State]]] = {}
        for size in range(1, max(LEVELS) + 1):
            level = max(size, min(LEVELS))
            seen: set[tuple[int, ...]] = set()
            scored = []
            for state in frontier:
                for index in range(len(self.units)):
                    if index in state.board or not self.allowed(state, index, level):
                        continue
                    key = tuple(sorted((*state.board, index)))
                    if key in seen:
                        continue
                    seen.add(key)
                    grown = self.grow(state, index, key)
                    scored.append((self.value(grown, level), grown))
            scored.sort(key=lambda vs: (-vs[0], vs[1].board))
            frontier = [s for _, s in scored[:beam]]
            if size in LEVELS:
                found[size] = scored[:beam]
        return found


def _plan(planner: _Planner, found: dict[int, list[tuple[float, _State]]]) -> list[tuple[int, _State]]:
    """One board per level, each close to the one before: a plan, not four unrelated boards.

    The boards are chosen together (the best total over the levels, counting the units each
    level keeps from the level before), so a level-4 board that leads nowhere loses to one
    that grows into the next boards.
    """
    levels = sorted(lv for lv in LEVELS if found.get(lv))
    if not levels:
        return []
    states: dict[int, dict[tuple[int, ...], tuple[float, _State]]] = {}
    for level in levels:
        options = {state.board: (value, state) for value, state in found[level]}
        if level - 1 in states:
            best_before = sorted(states[level - 1].values(), key=lambda vs: (-vs[0], vs[1].board))[:GROW_FROM]
            for _, before in best_before:
                for index in range(len(planner.units)):
                    if index in before.board or not planner.allowed(before, index, level):
                        continue
                    grown = planner.grow(before, index)
                    options.setdefault(grown.board, (planner.value(grown, level), grown))
        states[level] = options

    total = {board: value for board, (value, _) in states[levels[0]].items()}
    back: dict[tuple[int, ...], tuple[int, ...]] = {}
    for level in levels[1:]:
        before = states[level - 1]
        leaders = sorted(before, key=lambda b: (-total[b], b))[:5]
        totals = {}
        for board, (value, _) in states[level].items():
            linked = [board[:i] + board[i + 1 :] for i in range(len(board))]
            candidates = [b for b in linked if b in before] + leaders
            best = max(candidates, key=lambda b: (total[b] + CONTINUITY * len(set(b) & set(board)), [-i for i in b]))
            totals[board] = value + total[best] + CONTINUITY * len(set(best) & set(board))
            back[board] = best
        total.update(totals)

    last = max(states[levels[-1]], key=lambda b: (total[b], [-i for i in b]))
    chain = [last]
    while len(chain) < len(levels):
        chain.append(back[chain[-1]])
    chain.reverse()
    return [(level, states[level][board][1]) for level, board in zip(levels, chain)]


def _synergy_breakpoints(gamedata: GameData, champions: Sequence) -> dict[str, tuple[int, ...]]:
    """Traits worth building towards: shared by two champions or more, with a breakpoint above 1."""
    carriers = Counter(t for c in champions for t in c.traits)
    out = {}
    for trait, n in carriers.items():
        known = gamedata.traits.get(trait)
        breakpoints = known.breakpoints if known else ()
        if n >= 2 and breakpoints and breakpoints != (1,):
            out[trait] = breakpoints
    return out


def early_boards(
    comp: dict, gamedata: GameData | None, profiles: dict[str, ItemProfile], *, beam: int = BEAM
) -> dict | None:
    """``{"levels": [{level, stage, units, traits}], "items": [{unit, items, early, self}]}`` for a
    described comp (with its ``early_holder``), or ``None`` without champion traits."""
    if gamedata is None:
        return None
    champions = [c for c in gamedata.champions.values() if 1 <= c.cost <= 4 and gamedata.is_playable(c.api_name)]
    breakpoints = _synergy_breakpoints(gamedata, champions)
    if not breakpoints:
        return None
    locked = unlocks_for(gamedata.set_number)

    in_comp = {u["id"]: u.get("frequency", 0.0) for u in comp.get("units", [])}
    final_traits = {t["id"] for t in comp.get("traits", []) if t.get("frequency", 0) >= 0.5}
    comp_traits = final_traits | {t for c in champions if c.api_name in in_comp for t in c.traits if t in breakpoints}
    groups = _item_groups(comp)
    carry = comp.get("carry") or {}
    holder = comp.get("early_holder") or {}
    carry_group = bool(groups) and groups[0]["unit"].get("id") == carry.get("id")

    # Who can hold each group's items: the comp's early holder for the carry's, the closest
    # usual items for the second holder's.
    carry_fit: dict[str, float] = {}
    if carry_group and holder:
        if holder.get("self"):
            carry_fit[carry["id"]] = HOLDER_FIT
        else:
            carry_fit[holder["id"]] = HOLDER_FIT
            for alternative in holder.get("alternatives") or []:
                carry_fit.setdefault(alternative["id"], ALTERNATIVE_FIT)
    wanted = [[i["id"] for i in g["items"]] for g in groups]

    def fits_of(api_name: str) -> tuple[float, float]:
        values = []
        for g, items in enumerate(wanted):
            if g == 0 and carry_group:
                values.append(carry_fit.get(api_name, 0.0))
            else:
                values.append(item_fit(profiles.get(api_name), items, gamedata))
        values += [0.0] * (2 - len(values))
        return values[0], values[1]

    # Candidates: the comp's own units up to 4-cost, and cheaper champions that share its
    # synergies or can hold its items.
    pool = []
    for champion in sorted(champions, key=lambda c: (c.cost, c.name, c.api_name)):
        mine = {t for t in champion.traits if t in breakpoints}
        if champion.api_name in in_comp or (champion.cost <= 3 and (mine & comp_traits or max(fits_of(champion.api_name)) >= MIN_FIT)):
            pool.append(champion)
    if not pool:
        return None

    trait_ids = sorted({t for c in pool for t in c.traits if t in breakpoints})
    index_of = {t: i for i, t in enumerate(trait_ids)}
    reach = [[max((b for b in breakpoints[t] if b <= n), default=0) for n in range(max(LEVELS) + 2)] for t in trait_ids]
    units = [
        _Unit(
            c.api_name,
            c.name,
            c.cost,
            c.icon,
            tuple(index_of[t] for t in c.traits if t in index_of),
            c.api_name in locked,
        )
        for c in pool
    ]
    planner = _Planner(
        units,
        reach,
        keep=[in_comp.get(u.id, 0.0) for u in units],
        final={index_of[t] for t in final_traits if t in index_of},
        fits=[fits_of(u.id) for u in units],
    )
    chosen = _plan(planner, planner.search(beam))

    group_items = [[_item_ref(i) for i in g["items"]] for g in groups]
    levels = []
    for level, state in chosen:
        holds: dict[str, int] = {}
        for g, group in enumerate(groups):
            # The final holder takes its own items as soon as it is on the board.
            own = [i for i in state.board if units[i].id == group["unit"]["id"] and units[i].id not in holds]
            free = [i for i in state.board if units[i].id not in holds]
            if not free:
                continue
            best = own[0] if own else max(free, key=lambda i: (planner.fits[i][g], -units[i].cost, -i))
            if own or planner.fits[best][g] >= MIN_BOARD_FIT:
                holds[units[best].id] = g
        traits = []
        for t, n in enumerate(state.counts):
            if n and reach[t][n]:
                trait = gamedata.traits.get(trait_ids[t])
                traits.append(
                    {
                        "id": trait_ids[t],
                        "name": gamedata.trait_name(trait_ids[t]),
                        "count": n,
                        "icon": trait.icon if trait else None,
                        "final": trait_ids[t] in final_traits,
                    }
                )
        traits.sort(key=lambda t: (-t["count"], t["name"]))
        levels.append(
            {
                "level": level,
                "stage": STAGES[level],
                "units": [
                    {
                        "id": u.id,
                        "name": u.name,
                        "cost": u.cost,
                        "icon": u.icon,
                        "keep": in_comp.get(u.id, 0.0) >= 0.3,
                        "holds": ("carry" if holds[u.id] == 0 else "second") if u.id in holds else None,
                        "items": group_items[holds[u.id]] if u.id in holds else [],
                    }
                    for u in sorted((units[i] for i in state.board), key=lambda u: (u.cost, u.name))
                ],
                "traits": traits,
            }
        )

    # The holders on the first boards come first, then the best other cheap holders.
    first_holders = {u["id"] for lv in levels[:2] for u in lv["units"] if u["holds"]}
    items = []
    for g, group in enumerate(groups):
        if g == 0 and carry_group:
            if holder.get("self"):
                early = [_ref(carry) | {"keep": True}]
            elif holder:
                early = [
                    _ref(h) | {"keep": in_comp.get(h["id"], 0.0) >= 0.3}
                    for h in [holder, *(holder.get("alternatives") or [])]
                ]
            else:
                early = []
            items.append({"unit": _ref(group["unit"]), "items": group_items[g], "early": early, "self": bool(holder.get("self"))})
            continue
        fit = {u.id: planner.fits[i][g] for i, u in enumerate(units)}
        # The unit that takes the carry's items is busy with them.
        busy = {carry.get("id") if holder.get("self") else holder.get("id")} if carry_group and holder else set()
        ranked = sorted(
            (u for u in units if u.cost <= 2 and fit[u.id] >= MIN_FIT and u.id not in busy),
            key=lambda u: (-(fit[u.id] + ON_BOARD_BONUS * (u.id in first_holders) + (u.id == group["unit"]["id"])), u.cost, u.name),
        )
        early = [
            {"id": u.id, "name": u.name, "cost": u.cost, "icon": u.icon, "keep": in_comp.get(u.id, 0.0) >= 0.3}
            for u in ranked
        ][:EARLY_HOLDERS]
        items.append(
            {
                "unit": _ref(group["unit"]),
                "items": group_items[g],
                "early": early,
                "self": bool(early) and early[0]["id"] == group["unit"]["id"],
            }
        )
    return {"levels": levels, "items": items}


def attach_early_boards(
    comps: Sequence[dict], gamedata: GameData | None, profiles: dict[str, ItemProfile] | None = None,
    boards: Sequence[Board] = (),
) -> None:
    """Adds ``"early_boards"`` to each comp of the tier list (after its ``early_holder``).
    ``profiles`` are the champions' item profiles, else read from ``boards``."""
    if profiles is None:
        profiles = item_profiles(boards, gamedata)
    for comp in comps:
        comp["early_boards"] = early_boards(comp, gamedata, profiles)
