"""Openers: for each meta comp, boards at levels 4 to 7 that lead to it, and the cheap
champions that can hold its items early.

Riot's match data only has final boards, so these boards are built, not measured. Three
things decide them: the synergies of the champions' traits, the comp's own units (a unit
you keep is never wasted), and the items each champion holds across all the games (a
cheap champion that usually holds the carry's items can use them before the carry shows
up). It is a static reference, the same for everyone, prepared before the game.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board

# Level -> most 3-costs and 4-costs on the board: what the shop usually offers by then.
LEVELS = {4: (1, 0), 5: (2, 0), 6: (3, 0), 7: (4, 1)}
# When players usually reach each level.
STAGES = {4: "2-1", 5: "2-5", 6: "3-2", 7: "3-5"}

KEEP_WEIGHT = {4: 0.5, 5: 0.6, 6: 0.8, 7: 1.0}  # a unit of the final comp, times how often it is there
FINAL_TRAIT = 0.25  # a synergy the final comp also runs
HOLDER_WEIGHT = (1.25, 0.75)  # a good early holder for the carry's items, for the second holder's
COST_WEIGHT = 0.04  # cheaper boards are easier to find
DEAD_UNIT = 0.5  # a unit in no active synergy
CONTINUITY = 0.35  # each unit kept from the board of the level before
BEAM = 80  # boards kept at each size
GROW_FROM = 10  # best boards of a level also tried with one more unit at the next level

PROFILE_PRIOR = 30  # boards before a champion's item profile is fully trusted
COMMON_ITEM_SHARE = 0.1  # an item this common on a champion says little when every champion has it
MIN_FIT = 0.35  # weaker matches are not listed as early holders
MIN_BOARD_FIT = 0.45  # a unit on a board is marked as the holder from this match on
ON_BOARD_BONUS = 0.15  # a holder already on the first boards is listed first unless clearly worse
MIN_ITEM_SHARE = 0.15  # items of the final holder that count
EARLY_HOLDERS = 3


@dataclass(frozen=True)
class Profile:
    """The completed items a champion holds: the share of its item-holding boards with each."""

    boards: int
    items: dict[str, float]


@dataclass(frozen=True)
class Profiles:
    champions: dict[str, Profile]
    # How much an item tells about a champion's role: Thief's Gloves goes on anyone, so it
    # weighs little; Infinity Edge only goes on attack carries, so it weighs a lot.
    weights: dict[str, float]

    def fit(self, api_name: str, wanted: dict[str, float]) -> float:
        """How well a champion uses these items (0 to 1): its usual items against the wanted
        ones, trusted less when it rarely holds items."""
        profile = self.champions.get(api_name)
        if profile is None or not wanted:
            return 0.0
        mine = {i: share * self.weights.get(i, 1.0) for i, share in profile.items.items()}
        theirs = {i: share * self.weights.get(i, 1.0) for i, share in wanted.items()}
        return _cosine(mine, theirs) * profile.boards / (profile.boards + PROFILE_PRIOR)


def item_profiles(boards: Sequence[Board], gamedata: GameData | None) -> Profiles:
    held: dict[str, Counter[str]] = defaultdict(Counter)
    count: Counter[str] = Counter()
    for board in boards:
        for unit in board.units:
            items = {i for i in unit.items if gamedata is None or gamedata.item_kind(i) == "completed"}
            if items:
                count[unit.character_id] += 1
                held[unit.character_id].update(items)
    champions = {c: Profile(n, {i: k / n for i, k in held[c].items()}) for c, n in count.items()}
    trusted = [p for p in champions.values() if p.boards >= PROFILE_PRIOR]
    common = Counter(i for p in trusted for i, share in p.items.items() if share >= COMMON_ITEM_SHARE)
    every_item = {i for p in champions.values() for i in p.items}
    weights = {i: math.log((len(trusted) + 1) / (common[i] + 1)) for i in every_item}
    return Profiles(champions, weights)


def _cosine(a: dict[str, float], b: dict[str, float]) -> float:
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    norm = math.sqrt(sum(v * v for v in a.values())) * math.sqrt(sum(v * v for v in b.values()))
    return dot / norm if norm else 0.0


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
            groups.append({"unit": unit, "items": items[:4]})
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


@dataclass(frozen=True)
class _State:
    board: tuple[int, ...]
    counts: tuple[int, ...]
    synergy: float
    keep: float
    finals: int
    fits: tuple[float, float]
    cost: int
    threes: int
    fours: int


class _Planner:
    """Searches the boards of one comp, level by level."""

    def __init__(self, units: list[_Unit], reach: list[list[int]], keep: list[float], final: set[int],
                 fits: list[tuple[float, float]]):
        self.units = units
        self.reach = reach
        self.keep = keep
        self.final = final
        self.fits = fits

    def grow(self, state: _State, index: int) -> _State:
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
            board=tuple(sorted((*state.board, index))),
            counts=tuple(counts),
            synergy=synergy,
            keep=state.keep + self.keep[index],
            finals=finals,
            fits=(max(state.fits[0], fit[0]), max(state.fits[1], fit[1])),
            cost=state.cost + unit.cost,
            threes=state.threes + (unit.cost == 3),
            fours=state.fours + (unit.cost == 4),
        )

    def dead(self, state: _State) -> int:
        return sum(
            1 for i in state.board if not any(self.reach[t][state.counts[t]] for t in self.units[i].traits)
        )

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
        n_traits = len(self.reach)
        frontier = [_State((), (0,) * n_traits, 0.0, 0.0, 0, (0.0, 0.0), 0, 0, 0)]
        found: dict[int, list[tuple[float, _State]]] = {}
        for size in range(1, max(LEVELS) + 1):
            level = max(size, min(LEVELS))
            max_threes, max_fours = LEVELS[level]
            seen: set[tuple[int, ...]] = set()
            scored = []
            for state in frontier:
                for index, unit in enumerate(self.units):
                    if index in state.board:
                        continue
                    if (unit.cost == 3 and state.threes >= max_threes) or (unit.cost == 4 and state.fours >= max_fours):
                        continue
                    key = tuple(sorted((*state.board, index)))
                    if key in seen:
                        continue
                    seen.add(key)
                    grown = self.grow(state, index)
                    scored.append((self.value(grown, level), grown))
            scored.sort(key=lambda vs: (-vs[0], vs[1].board))
            frontier = [s for _, s in scored[:beam]]
            if size in LEVELS:
                found[size] = scored[:beam]
        return found


def _plan(planner: _Planner, found: dict[int, list[tuple[float, _State]]]) -> list[tuple[int, _State]]:
    """One board per level, each close to the one before: a plan, not four unrelated boards.

    The boards are chosen together (the best total over the four levels, counting the units
    each level keeps from the level before), so a level-4 board that leads nowhere loses to
    one that grows into the next boards.
    """
    levels = sorted(lv for lv in LEVELS if found.get(lv))
    if not levels:
        return []
    states: dict[int, dict[tuple[int, ...], tuple[float, _State]]] = {}
    for level in levels:
        options = {state.board: (value, state) for value, state in found[level]}
        if level - 1 in states:
            max_threes, max_fours = LEVELS[level]
            best_before = sorted(states[level - 1].values(), key=lambda vs: (-vs[0], vs[1].board))[:GROW_FROM]
            for _, before in best_before:
                for index, unit in enumerate(planner.units):
                    if index in before.board:
                        continue
                    if (unit.cost == 3 and before.threes >= max_threes) or (unit.cost == 4 and before.fours >= max_fours):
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


def comp_openers(comp: dict, gamedata: GameData | None, profiles: Profiles, *, beam: int = BEAM) -> dict | None:
    """``{"levels": [{level, stage, units, traits}], "items": [{unit, items, early}]}``, or ``None``
    without champion traits."""
    if gamedata is None:
        return None
    champions = [
        c for c in gamedata.champions.values() if 1 <= c.cost <= 4 and gamedata.is_playable(c.api_name)
    ]
    breakpoints = _synergy_breakpoints(gamedata, champions)
    if not breakpoints:
        return None

    in_comp = {u["id"]: u.get("frequency", 0.0) for u in comp.get("units", [])}
    final_traits = {t["id"] for t in comp.get("traits", []) if t.get("frequency", 0) >= 0.5}
    comp_traits = final_traits | {
        t for c in champions if c.api_name in in_comp for t in c.traits if t in breakpoints
    }
    groups = _item_groups(comp)
    wanted = [{i["id"]: i["frequency"] for i in g["items"]} for g in groups]

    def fits_of(api_name: str) -> tuple[float, float]:
        values = [profiles.fit(api_name, w) for w in wanted]
        values += [0.0] * (2 - len(values))
        return values[0], values[1]

    # Candidates: the comp's own units up to 4-cost, and cheaper champions that share its
    # synergies or can hold its items.
    pool = []
    for champion in sorted(champions, key=lambda c: (c.cost, c.name, c.api_name)):
        mine = [t for t in champion.traits if t in breakpoints]
        fit = fits_of(champion.api_name)
        if champion.api_name in in_comp:
            pool.append(champion)
        elif champion.cost <= 3 and (set(mine) & comp_traits or max(fit) >= 0.5):
            pool.append(champion)
    if not pool:
        return None

    trait_ids = sorted({t for c in pool for t in c.traits if t in breakpoints})
    index_of = {t: i for i, t in enumerate(trait_ids)}
    most = max(LEVELS) + 1
    reach = [[max((b for b in breakpoints[t] if b <= n), default=0) for n in range(most + 1)] for t in trait_ids]
    units = [
        _Unit(c.api_name, c.name, c.cost, c.icon, tuple(index_of[t] for t in c.traits if t in index_of)) for c in pool
    ]
    planner = _Planner(
        units,
        reach,
        keep=[in_comp.get(u.id, 0.0) for u in units],
        final={index_of[t] for t in final_traits if t in index_of},
        fits=[fits_of(u.id) for u in units],
    )
    found = planner.search(beam)

    chosen = _plan(planner, found)

    levels = []
    for level, state in chosen:
        board_units = [units[i] for i in state.board]
        holders = {}
        for g, group in enumerate(groups):
            # The final holder takes its own items as soon as it is on the board.
            own = [i for i in state.board if units[i].id == group["unit"]["id"]]
            best = own[0] if own else max(state.board, key=lambda i: (planner.fits[i][g], -units[i].cost, -i))
            if own or planner.fits[best][g] >= MIN_BOARD_FIT:
                holders.setdefault(units[best].id, "carry" if g == 0 else "second")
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
                        "holds": holders.get(u.id),
                    }
                    for u in sorted(board_units, key=lambda u: (u.cost, u.name))
                ],
                "traits": traits,
            }
        )

    # The holders shown on the first boards come first, then the best other cheap holders.
    first_holders = [u["id"] for lv in levels[:2] for u in lv["units"] if u["holds"]]
    items = []
    for g, group in enumerate(groups):
        fit = {u.id: planner.fits[i][g] for i, u in enumerate(units)}
        ranked = sorted(
            (u for u in units if u.cost <= 2 and fit[u.id] >= MIN_FIT),
            key=lambda u: (-(fit[u.id] + ON_BOARD_BONUS * (u.id in first_holders)), u.cost, u.name),
        )
        early = [
            {
                "id": u.id,
                "name": u.name,
                "cost": u.cost,
                "icon": u.icon,
                "fit": round(fit[u.id], 2),
                "on_board": u.id in first_holders,
                "keep": in_comp.get(u.id, 0.0) >= 0.3,
            }
            for u in ranked
        ][:EARLY_HOLDERS]
        unit = group["unit"]
        items.append(
            {
                "unit": {k: unit.get(k) for k in ("id", "name", "cost", "icon")},
                "items": [{k: i.get(k) for k in ("id", "name", "kind", "icon")} for i in group["items"][:3]],
                "early": early,
            }
        )
    return {"levels": levels, "items": items}


def attach_openers(comps: Sequence[dict], boards: Sequence[Board], gamedata: GameData | None) -> None:
    """Add ``"openers"`` to each comp of the tier list."""
    profiles = item_profiles(boards, gamedata)
    for comp in comps:
        comp["openers"] = comp_openers(comp, gamedata, profiles)
