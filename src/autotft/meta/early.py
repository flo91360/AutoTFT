"""Early game guide: how to combine cheap champions into strong stage 2 and 3 boards.

Riot's match data only has final boards, so early boards cannot be measured directly.
This guide works from the champions' traits instead: it searches the 1 and 2-cost
champions (and boards with a 3-cost you might get from an orb or a box) for the boards
that activate the most synergies with the fewest units, then shows which meta comps each
board leads to. It is the same static reference for everyone, prepared before the game.

Locked champions (see ``autotft.gamedata.unlocks``) are not in the shop at the start: the
boards around 2-1 do without them, and later boards may add one (each one more at most),
ranked after a board as strong without it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from itertools import combinations

from autotft.gamedata.models import GameData
from autotft.gamedata.unlocks import unlocks_for

# Board size -> most 3-costs allowed: a 3-cost early usually comes from an orb or a box.
SIZES = {4: 1, 5: 1, 6: 2}
STAGE = {4: "2-1", 5: "2-5", 6: "3-2"}


@dataclass(frozen=True)
class EarlyOptions:
    beam: int = 2500  # boards kept at each size to grow the next one
    top: int = 6  # boards shown per size and kind
    partners: int = 6


@dataclass(frozen=True)
class _Unit:
    id: str
    name: str
    cost: int
    traits: tuple[str, ...]
    icon: str | None
    locked: bool = False  # starts the game locked: a quest adds it to the shop


class _Scorer:
    """Scores a set of champions by the synergies it activates."""

    def __init__(self, units: dict[str, _Unit], breakpoints: dict[str, tuple[int, ...]]):
        self.units = units
        self.breakpoints = breakpoints

    def counts(self, board: Iterable[str]) -> Counter[str]:
        counts: Counter[str] = Counter()
        for unit_id in board:
            counts.update(self.units[unit_id].traits)
        return counts

    def active(self, counts: Counter[str]) -> dict[str, int]:
        """Trait -> highest breakpoint reached, for synergies that need two units or more to grow."""
        reached = {}
        for trait, n in counts.items():
            levels = [b for b in self.breakpoints.get(trait, ()) if b <= n]
            if levels:
                reached[trait] = levels[-1]
        return reached

    def score(self, board: Sequence[str]) -> tuple[float, dict[str, int]]:
        counts = self.counts(board)
        reached = self.active(counts)
        # Half a point per unit counted in a reached breakpoint: Frontman 2 = 1, K/DA 3 = 1.5.
        value = sum(0.5 * b for b in reached.values())
        dead = sum(1 for u in board if not any(t in reached for t in self.units[u].traits))
        return value - 0.5 * dead, reached

    def rank(self, board: tuple[str, ...]) -> tuple:
        """Sort key: more synergy, then fewer champions to unlock, then more room to grow
        (synergies one unit from their next breakpoint), then cheaper, then by name."""
        counts = self.counts(board)
        reached = self.active(counts)
        value = sum(0.5 * b for b in reached.values())
        value -= 0.5 * sum(1 for u in board if not any(t in reached for t in self.units[u].traits))
        near = sum(1 for t, n in counts.items() if t in self.breakpoints and (n + 1) in self.breakpoints[t])
        locked = sum(1 for u in board if self.units[u].locked)
        return (-value, locked, -near, sum(self.units[u].cost for u in board), board)


def _synergy_traits(gamedata: GameData, units: Iterable[_Unit]) -> dict[str, tuple[int, ...]]:
    """Breakpoints of the traits worth building towards: shared by two champions or more."""
    carriers = Counter(t for u in units for t in u.traits)
    out = {}
    for trait, n in carriers.items():
        known = gamedata.traits.get(trait)
        breakpoints = known.breakpoints if known else ()
        if n >= 2 and breakpoints and breakpoints != (1,):
            out[trait] = breakpoints
    return out


def _pool(gamedata: GameData) -> dict[str, _Unit]:
    locked = unlocks_for(gamedata.set_number)
    pool = {}
    for champion in gamedata.champions.values():
        if champion.cost in (1, 2, 3) and champion.traits and gamedata.is_playable(champion.api_name):
            pool[champion.api_name] = _Unit(
                champion.api_name,
                champion.name,
                champion.cost,
                tuple(champion.traits),
                champion.icon,
                champion.api_name in locked,
            )
    return pool


def _search(scorer: _Scorer, options: EarlyOptions) -> dict[int, list[tuple[str, ...]]]:
    cheap = sorted(u for u, unit in scorer.units.items() if unit.cost <= 2)
    threes = sorted(u for u, unit in scorer.units.items() if unit.cost == 3)
    # Around 2-1 nothing is unlocked yet: the first boards use the shop's champions only.
    open_cheap = [u for u in cheap if not scorer.units[u].locked]
    open_threes = [u for u in threes if not scorer.units[u].locked]
    results: dict[int, list[tuple[str, ...]]] = {}

    def threes_in(board: Iterable[str]) -> int:
        return sum(1 for u in board if scorer.units[u].cost == 3)

    def keep(boards: set[tuple[str, ...]]) -> list[tuple[str, ...]]:
        ranked = sorted(boards, key=scorer.rank)
        plain = [b for b in ranked if threes_in(b) == 0]
        boxed = [b for b in ranked if threes_in(b) > 0]
        return plain[: options.beam] + boxed[: options.beam]

    first = min(SIZES)
    boards: set[tuple[str, ...]] = set(combinations(open_cheap, first))
    for rest in combinations(open_cheap, first - 1):
        for three in open_threes:
            boards.add(tuple(sorted((*rest, three))))
    results[first] = keep(boards)

    for size in sorted(SIZES)[1:]:
        boards = set()
        for board in results[size - 1]:
            room = SIZES[size] - threes_in(board)
            for unit in (cheap + threes) if room > 0 else cheap:
                if unit not in board:
                    boards.add(tuple(sorted((*board, unit))))
        results[size] = keep(boards)
    return results


TIER_BONUS = {"S": 1.0, "A": 0.6, "B": 0.3, "C": 0.0}


def _leads_to(board: Sequence[str], reached: dict[str, int], comps: Sequence[dict]) -> list[dict]:
    """Good meta comps that keep the most of this board: its units and its synergies."""
    scored = []
    for comp in comps:
        if comp.get("variant_of") or comp.get("tier") not in TIER_BONUS:
            continue
        units = {u["id"] for u in comp.get("units", []) if u.get("frequency", 0) >= 0.3}
        traits = {t["id"] for t in comp.get("traits", []) if t.get("frequency", 0) >= 0.5}
        affinity = len(units & set(board)) + 0.5 * len(traits & set(reached))
        if affinity >= 1.5:
            scored.append((affinity + TIER_BONUS[comp["tier"]], -comp.get("avg_placement", 8.0), comp))
    scored.sort(key=lambda s: (s[0], s[1]), reverse=True)
    return [
        {"id": c["id"], "name": c["name"], "tier": c["tier"], "holder": _holder_line(c.get("early_holder"))}
        for _, _, c in scored[:2]
    ]


def relink(guide: dict, comps: Sequence[dict]) -> dict:
    """The same early guide with its boards pointing to these comps (another elo band's)."""
    boards = []
    for group in guide.get("boards") or []:
        relinked = dict(group)
        for kind in ("cheap", "with_three"):
            relinked[kind] = [
                {
                    **board,
                    "leads_to": _leads_to(
                        [u["id"] for u in board.get("units", [])],
                        {t["id"]: t.get("breakpoint") for t in board.get("traits", [])},
                        comps,
                    ),
                }
                for board in group.get(kind) or []
            ]
        boards.append(relinked)
    return {**guide, "boards": boards}


def _holder_line(holder: dict | None) -> dict | None:
    """Who holds the comp's carry items early, for the "leads to" line."""
    if not holder or holder.get("self"):
        return None
    return {"name": holder["name"], "carry": holder["carry"]}


def _describe(scorer: _Scorer, gamedata: GameData, board: tuple[str, ...], comps: Sequence[dict]) -> dict:
    score, reached = scorer.score(board)
    counts = scorer.counts(board)
    units = sorted((scorer.units[u] for u in board), key=lambda u: (u.cost, u.name))

    # Units that can stand in for one of the board's units and keep every synergy.
    signature = sorted(reached.items())
    alternatives: dict[str, list[dict]] = {}
    max_threes = SIZES.get(len(board), 1)
    first = len(board) == min(SIZES)
    for unit in board:
        rest = [u for u in board if u != unit]
        swaps = []
        for other, candidate in scorer.units.items():
            if other in board or (first and candidate.locked):
                continue
            swapped = (*rest, other)
            if sum(1 for u in swapped if scorer.units[u].cost == 3) > max_threes:
                continue
            if sorted(scorer.score(swapped)[1].items()) == signature:
                swaps.append(candidate)
        swaps.sort(key=lambda c: (c.locked, c.cost, c.name))
        alternatives[unit] = [{"id": c.id, "name": c.name, "cost": c.cost} for c in swaps[:3]]

    traits = []
    for trait, breakpoint in sorted(reached.items(), key=lambda kv: (-kv[1], gamedata.trait_name(kv[0]))):
        breakpoints = scorer.breakpoints[trait]
        nxt = next((b for b in breakpoints if b > counts[trait]), None)
        traits.append(
            {
                "id": trait,
                "name": gamedata.trait_name(trait),
                "count": counts[trait],
                "breakpoint": breakpoint,
                "next": nxt,
                "icon": gamedata.traits[trait].icon if trait in gamedata.traits else None,
            }
        )
    almost = [
        {"name": gamedata.trait_name(t), "count": n, "needs": scorer.breakpoints[t][0]}
        for t, n in counts.items()
        if t in scorer.breakpoints and t not in reached and scorer.breakpoints[t][0] - n == 1
    ]
    return {
        "units": [
            {"id": u.id, "name": u.name, "cost": u.cost, "icon": u.icon, "or": alternatives.get(u.id, [])}
            for u in units
        ],
        "locked": [u.id for u in units if u.locked],
        "traits": traits,
        "almost": sorted(almost, key=lambda a: a["name"]),
        "score": round(score, 2),
        "leads_to": _leads_to(board, reached, comps),
    }


def _distinct(scorer: _Scorer, ranked: Sequence[tuple[str, ...]], top: int) -> list[tuple[str, ...]]:
    """Best boards that differ: not the same synergies, and at least two units apart
    (a one-unit swap shows as an alternative on the board itself)."""
    seen, out = set(), []
    for board in ranked:
        signature = frozenset(scorer.score(board)[1].items())
        if signature in seen or any(len(set(board) & set(o)) >= len(board) - 1 for o in out):
            continue
        seen.add(signature)
        out.append(board)
        if len(out) >= top:
            break
    return out


def _hubs(scorer: _Scorer, found: dict[int, list[tuple[str, ...]]], top: int = 40) -> list[dict]:
    """The cheap champions found in most of the best boards: they fit everywhere early."""
    counted: Counter[str] = Counter()
    boards = 0
    for ranked in found.values():
        best = sorted(ranked, key=scorer.rank)
        for kind in (lambda b: all(scorer.units[u].cost <= 2 for u in b), lambda b: True):
            chosen = [b for b in best if kind(b)][:top]
            boards += len(chosen)
            for board in chosen:
                counted.update(board)
    out = []
    for unit_id, n in counted.most_common():
        unit = scorer.units[unit_id]
        if n / boards < 0.15:
            break
        out.append(
            {
                "id": unit.id,
                "name": unit.name,
                "cost": unit.cost,
                "icon": unit.icon,
                "share": round(n / boards, 2),
                "traits": [t for t in unit.traits if t in scorer.breakpoints],
            }
        )
    return out[:8]


def early_guide(gamedata: GameData | None, comps: Sequence[dict] = (), options: EarlyOptions = EarlyOptions()) -> dict:
    """``{"boards": [...by size], "champions": [...], "traits": [...]}``; empty without champion traits."""
    empty = {"boards": [], "hubs": [], "champions": [], "traits": []}
    if gamedata is None:
        return empty
    pool = _pool(gamedata)
    breakpoints = _synergy_traits(gamedata, pool.values())
    if not pool or not breakpoints:
        return empty
    scorer = _Scorer(pool, breakpoints)
    found = _search(scorer, options)

    boards = []
    for size in sorted(SIZES):
        ranked = sorted(found[size], key=scorer.rank)
        plain = [b for b in ranked if all(pool[u].cost <= 2 for u in b)]
        boxed = [b for b in ranked if any(pool[u].cost == 3 for u in b)]
        boards.append(
            {
                "size": size,
                "stage": STAGE[size],
                "cheap": [_describe(scorer, gamedata, b, comps) for b in _distinct(scorer, plain, options.top)],
                "with_three": [_describe(scorer, gamedata, b, comps) for b in _distinct(scorer, boxed, options.top)],
            }
        )

    # Synergy map: each cheap champion and the champions that share its synergies.
    champions = []
    for unit in sorted(pool.values(), key=lambda u: (u.cost, u.name)):
        mine = [t for t in unit.traits if t in breakpoints]
        partners = []
        for other in pool.values():
            if other.id == unit.id:
                continue
            shared = [t for t in other.traits if t in mine]
            if shared:
                partners.append((len(shared), other, shared))
        partners.sort(key=lambda p: (-p[0], p[1].cost, p[1].name))
        champions.append(
            {
                "id": unit.id,
                "name": unit.name,
                "cost": unit.cost,
                "icon": unit.icon,
                "traits": [
                    {"name": gamedata.trait_name(t), "first": breakpoints[t][0]} for t in unit.traits if t in breakpoints
                ],
                "partners": [
                    {"id": o.id, "name": o.name, "cost": o.cost, "shared": [gamedata.trait_name(t) for t in shared]}
                    for _, o, shared in partners[: options.partners]
                ],
            }
        )

    traits = []
    for trait, bps in breakpoints.items():
        carriers = sorted((u for u in pool.values() if trait in u.traits), key=lambda u: (u.cost, u.name))
        traits.append(
            {
                "id": trait,
                "name": gamedata.trait_name(trait),
                "breakpoints": list(bps),
                "icon": gamedata.traits[trait].icon if trait in gamedata.traits else None,
                "carriers": {
                    str(cost): [u.name for u in carriers if u.cost == cost] for cost in (1, 2, 3)
                },
                "cheap": sum(1 for u in carriers if u.cost <= 2),
            }
        )
    # Easiest to activate early first: many cheap carriers, low first breakpoint.
    traits.sort(key=lambda t: (t["breakpoints"][0] - t["cheap"], t["name"]))
    hubs = _hubs(scorer, found)
    for hub in hubs:
        hub["traits"] = [gamedata.trait_name(t) for t in hub["traits"]]
    return {"boards": boards, "hubs": hubs, "champions": champions, "traits": traits}
