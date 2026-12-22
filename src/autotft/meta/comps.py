"""Group final boards into comps: one comp per team of champions.

Boards are first grouped by *signature*: the carry (the unit holding the most damage items)
and the main trait (the highest active non-unique trait). Frequent signatures become groups;
every other board joins the group whose unit profile it matches best, or stays
unclassified.

Then the groups that field the same team are put together, whoever ends with the items.
The longer a game goes, the more a late champion takes them over, so a comp per carry
would split one plan into its good games (a strong comp) and its bad ones (a weak comp).
A comp's average has to count every game of the plan.

7-cost units are left out of the carry and of the matching: they land on the final
boards of whoever survives long enough, so they reflect the win rather than cause it.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board, Unit

NO_KEY = "-"
# Late-game capstones (Set 19's 7-cost units): on a final board they mostly mean
# "this player survived", so they never define a comp.
CAPSTONE_COST = 7


@dataclass(frozen=True)
class ClusterOptions:
    min_comp_boards: int = 20
    min_comp_share: float = 0.004
    assign_threshold: float = 0.35
    carry_bonus: float = 0.2
    trait_bonus: float = 0.1
    # Groups at least this alike are one team. Checked against public averages of millions of
    # boards: higher leaves teams split by how long the game lasted, lower mixes real comps.
    team_similarity: float = 0.5
    # A group of less than this share of the boards is a comp only when it looks like no bigger team:
    # its few games are mostly the ones where a team found a late carry.
    small_share: float = 0.012
    small_similarity: float = 0.4
    iterations: int = 2


@dataclass
class Comp:
    id: str
    name: str
    carry: str | None
    trait: str | None
    boards: list[Board] = field(default_factory=list)
    unit_freq: dict[str, float] = field(default_factory=dict)


def item_count(unit: Unit, gamedata: GameData | None) -> int:
    """Items that make a unit a carry: completed items, not components or emblems."""
    if gamedata is None:
        return len(unit.items)
    return sum(1 for item in unit.items if gamedata.item_kind(item) not in ("component", "emblem"))


def playable_units(board: Board, gamedata: GameData | None) -> list[Unit]:
    if gamedata is None or not gamedata.champions:
        return list(board.units)
    return [u for u in board.units if gamedata.is_playable(u.character_id)]


def is_capstone(api_name: str, gamedata: GameData | None) -> bool:
    return gamedata is not None and gamedata.champion_cost(api_name) >= CAPSTONE_COST


def core_units(board: Board, gamedata: GameData | None) -> list[Unit]:
    """Playable units without the late-game capstones."""
    return [u for u in playable_units(board, gamedata) if not is_capstone(u.character_id, gamedata)]


def damage_items(unit: Unit, gamedata: GameData | None) -> int:
    """The unit's completed items that are not tank items."""
    if gamedata is None:
        return len(unit.items)
    return sum(
        1
        for item in unit.items
        if gamedata.item_kind(item) not in ("component", "emblem") and not gamedata.is_tank_item(item)
    )


def find_carry(board: Board, gamedata: GameData | None) -> str | None:
    """The unit the board's damage items went to. A full tank only carries a board without any."""
    candidates = [u for u in core_units(board, gamedata) if item_count(u, gamedata) >= 2]
    if not candidates:
        return None
    cost = (lambda u: gamedata.champion_cost(u.character_id)) if gamedata else (lambda u: 0)
    best = min(
        candidates,
        key=lambda u: (-damage_items(u, gamedata), -item_count(u, gamedata), -cost(u), -u.stars, u.character_id),
    )
    return best.character_id


def find_main_trait(board: Board, gamedata: GameData | None) -> str | None:
    def is_unique(name: str, tier_total: int) -> bool:
        if gamedata and name in gamedata.traits:
            return gamedata.traits[name].is_unique
        return tier_total <= 1

    active = [t for t in board.active_traits if not is_unique(t.name, t.tier_total)]
    if not active:
        return None
    return min(active, key=lambda t: (-t.style, -t.num_units, t.name)).name


def signature(board: Board, gamedata: GameData | None) -> tuple[str, str]:
    return (find_carry(board, gamedata) or NO_KEY, find_main_trait(board, gamedata) or NO_KEY)


def unit_frequencies(
    boards: Sequence[Board], gamedata: GameData | None, *, core_only: bool = False
) -> dict[str, float]:
    pick = core_units if core_only else playable_units
    counts: Counter[str] = Counter()
    for board in boards:
        counts.update({u.character_id for u in pick(board, gamedata)})
    total = max(len(boards), 1)
    return {unit: n / total for unit, n in counts.items()}


def weighted_jaccard(units: Iterable[str], freq: dict[str, float]) -> float:
    """Weighted Jaccard between a board (binary) and a comp profile (frequencies)."""
    unit_set = set(units)
    inside = sum(freq.get(u, 0.0) for u in unit_set)
    outside = sum(f for u, f in freq.items() if u not in unit_set)
    denominator = len(unit_set) + outside
    return inside / denominator if denominator else 0.0


def carry_ids(comp: dict) -> set[str]:
    """The champions a described comp's games end on: its carry and its other final carries."""
    ids = {c["id"] for c in comp.get("final_carries") or []}
    if comp.get("carry"):
        ids.add(comp["carry"]["id"])
    return ids


def match_comp(
    board: Board, comps: Sequence[dict], gamedata: GameData | None, options: ClusterOptions = ClusterOptions()
) -> dict | None:
    """The described comp (a stats ``comps`` entry) this board belongs to, the way the clustering
    assigns boards: the closest unit profile, with a bonus when the board ends on one of the comp's
    carries; ``None`` when off-meta."""
    units = [u.character_id for u in core_units(board, gamedata)]
    carry = find_carry(board, gamedata)
    best, best_score = None, options.assign_threshold
    for comp in comps:
        profile = {u["id"]: u["frequency"] for u in comp.get("units", [])}
        score = weighted_jaccard(units, profile)
        if carry and carry in carry_ids(comp):
            score += options.carry_bonus
        if score >= best_score:
            best, best_score = comp, score
    return best


def closest_comp(board: Board, comps: Sequence[dict], gamedata: GameData | None) -> dict | None:
    """The comp sharing the most with an off-meta board, however far it is; ``None`` when no comp
    has two of its units."""
    units = {u.character_id for u in core_units(board, gamedata)}
    shared = [c for c in comps if len(units & {u["id"] for u in c.get("units", [])}) >= 2]
    return max(
        shared, key=lambda c: weighted_jaccard(units, {u["id"]: u["frequency"] for u in c["units"]}), default=None
    )


def profile_similarity(a: dict[str, float], b: dict[str, float]) -> float:
    keys = set(a) | set(b)
    upper = sum(max(a.get(k, 0.0), b.get(k, 0.0)) for k in keys)
    return sum(min(a.get(k, 0.0), b.get(k, 0.0)) for k in keys) / upper if upper else 0.0


def merge_teams(
    groups: Sequence[list[Board]], gamedata: GameData | None, options: ClusterOptions = ClusterOptions()
) -> list[list[Board]]:
    """Put together the groups of boards that field the same team, the closest two first, until
    no two groups are alike enough (``team_similarity``, or ``small_similarity`` for a small one)."""
    teams = [list(group) for group in groups]
    profiles = [unit_frequencies(team, gamedata, core_only=True) for team in teams]
    small = options.small_share * sum(map(len, teams))
    alive = list(range(len(teams)))
    alike = {(i, j): profile_similarity(profiles[i], profiles[j]) for i in alive for j in alive if i < j}

    def same_team(pair: tuple[int, int]) -> bool:
        few = min(len(teams[k]) for k in pair) < small
        return alike[pair] >= (options.small_similarity if few else options.team_similarity)

    while pairs := [pair for pair in alike if same_team(pair)]:
        i, j = max(pairs, key=lambda pair: (alike[pair], -pair[0], -pair[1]))
        teams[i].extend(teams[j])
        alive.remove(j)
        alike = {pair: score for pair, score in alike.items() if j not in pair}
        profiles[i] = unit_frequencies(teams[i], gamedata, core_only=True)
        for k in alive:
            if k != i:
                alike[min(i, k), max(i, k)] = profile_similarity(profiles[i], profiles[k])
    return [teams[i] for i in alive]


def most_common(values: Iterable[str]) -> str | None:
    """The most frequent value besides ``NO_KEY`` (the first in alphabetical order on a tie)."""
    counts = Counter(v for v in values if v != NO_KEY)
    return min(counts, key=lambda v: (-counts[v], v)) if counts else None


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "comp"


def comp_name(carry: str | None, trait: str | None, gamedata: GameData | None) -> str:
    parts = []
    if trait:
        parts.append(gamedata.trait_name(trait) if gamedata else trait)
    if carry:
        parts.append(gamedata.champion_name(carry) if gamedata else carry)
    return " ".join(parts) or "Unclassified"


def cluster_boards(
    boards: Sequence[Board], gamedata: GameData | None = None, options: ClusterOptions = ClusterOptions()
) -> tuple[list[Comp], list[Board]]:
    """Return the comps (largest first) and the boards no comp claimed."""
    if not boards:
        return [], []
    signatures = [signature(b, gamedata) for b in boards]
    min_size = max(options.min_comp_boards, round(options.min_comp_share * len(boards)))
    counts = Counter(s for s in signatures if s != (NO_KEY, NO_KEY))
    anchors = [s for s, n in counts.most_common() if n >= min_size]
    if not anchors:
        return [], list(boards)

    exact: dict[tuple[str, str], list[int]] = defaultdict(list)
    for index, sig in enumerate(signatures):
        exact[sig].append(index)
    profiles = {a: unit_frequencies([boards[i] for i in exact[a]], gamedata, core_only=True) for a in anchors}

    assignment: dict[int, tuple[str, str] | None] = {}
    for _ in range(max(1, options.iterations)):
        assignment = {}
        for index, board in enumerate(boards):
            sig = signatures[index]
            if sig in profiles:
                assignment[index] = sig
                continue
            units = [u.character_id for u in core_units(board, gamedata)]
            best, best_score = None, options.assign_threshold
            for anchor, freq in profiles.items():
                score = weighted_jaccard(units, freq)
                if anchor[0] != NO_KEY and anchor[0] == sig[0]:
                    score += options.carry_bonus
                if anchor[1] != NO_KEY and anchor[1] == sig[1]:
                    score += options.trait_bonus
                if score >= best_score:
                    best, best_score = anchor, score
            assignment[index] = best
        members: dict[tuple[str, str], list[Board]] = defaultdict(list)
        for index, anchor in assignment.items():
            if anchor is not None:
                members[anchor].append(boards[index])
        profiles = {a: unit_frequencies(members[a], gamedata, core_only=True) for a in anchors if members[a]}

    groups: dict[tuple[str, str], list[Board]] = defaultdict(list)
    unclassified: list[Board] = []
    for index, anchor in assignment.items():
        (groups[anchor] if anchor is not None else unclassified).append(boards[index])

    comps: list[Comp] = []
    used_ids: set[str] = set()
    signature_of = {id(board): sig for board, sig in zip(boards, signatures)}
    ordered = sorted(groups.values(), key=len, reverse=True)
    for members_list in sorted(merge_teams(ordered, gamedata, options), key=len, reverse=True):
        # The team is named after its usual carry and trait: what most of its games end with.
        ends = [signature_of[id(board)] for board in members_list]
        carry, trait = most_common(e[0] for e in ends), most_common(e[1] for e in ends)
        name = comp_name(carry, trait, gamedata)
        comp_id = slugify(name)
        suffix = 2
        while comp_id in used_ids:
            comp_id = f"{slugify(name)}-{suffix}"
            suffix += 1
        used_ids.add(comp_id)
        comps.append(Comp(comp_id, name, carry, trait, members_list, unit_frequencies(members_list, gamedata)))
    return comps, unclassified
