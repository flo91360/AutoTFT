"""Fill gaps in the game data from match boards.

When the static data has no champion traits or trait breakpoints (Data Dragon only
lists names), they can be read back from TFT-MATCH-V1 boards:

* a champion has a trait when that trait shows up on every board the champion is on
  (Riot lists every trait with at least one unit, even inactive ones), checked against
  the trait's unit count so that champions often played together are not mixed up;
* a trait's breakpoints are the smallest unit counts seen at each tier.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import replace

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board


def infer_champion_traits(
    boards: Sequence[Board], *, min_boards: int = 5, min_presence: float = 0.97
) -> dict[str, tuple[str, ...]]:
    seen: Counter[str] = Counter()
    together: dict[str, Counter[str]] = defaultdict(Counter)
    for board in boards:
        present = {t.name for t in board.traits if t.num_units > 0}
        for unit in {u.character_id for u in board.units}:
            seen[unit] += 1
            together[unit].update(present)

    candidates: dict[str, set[str]] = {
        unit: {t for t, n in together[unit].items() if n / seen[unit] >= min_presence}
        for unit in seen
        if seen[unit] >= min_boards
    }

    # Champions often played together share every trait in that test. Keep, for each
    # trait, the champions whose count matches the board's unit count most often
    # (emblems and special mechanics make some boards miss either way).
    members_of: dict[str, set[str]] = defaultdict(set)
    for unit, traits in candidates.items():
        for trait in traits:
            members_of[trait].add(unit)

    # Per trait, only the boards that show the trait or hold one of its candidates: on every
    # other board both counts are 0 whatever the members, which adds the same to every score.
    relevant: dict[str, list[tuple[frozenset[str], int]]] = defaultdict(list)
    unit_traits: dict[str, set[str]] = defaultdict(set)
    for trait, pool in members_of.items():
        for unit in pool:
            unit_traits[unit].add(trait)
    for board in boards:
        counts = {t.name: t.num_units for t in board.traits}
        units = {u.character_id for u in board.units}
        touched = {t for t in counts if t in members_of}
        for unit in units:
            touched |= unit_traits.get(unit, set())
        for trait in touched:
            relevant[trait].append((frozenset(units & members_of[trait]), counts.get(trait, 0)))

    def matches(trait: str, members: set[str]) -> int:
        # Emblems and some trait mechanics add to a trait's count, so a board may show
        # more units than its champions explain, never fewer: count those hard.
        score = 0
        for units, observed in relevant[trait]:
            predicted = len(units & members)
            if predicted == observed:
                score += 1
            elif predicted > observed:
                score -= 5
        return score

    def improve(trait: str, chosen: set[str], pool: set[str]) -> set[str]:
        """Remove, then add back, single champions while that raises the score."""
        best = matches(trait, chosen)
        while True:
            moves = [(chosen - {u}) for u in chosen] + [(chosen | {u}) for u in pool - chosen]
            scored = [(matches(trait, m), sorted(m)) for m in moves]
            if not scored:
                return chosen
            score, members = max(scored)
            if score <= best:
                return chosen
            chosen, best = set(members), score

    for trait, pool in members_of.items():
        # Local search can stop early: start once from no champion and once from all
        # of them, and keep the better answer.
        starts = [improve(trait, set(), pool), improve(trait, set(pool), pool)]
        chosen = max(starts, key=lambda m: (matches(trait, m), len(m)))
        for unit in pool - chosen:
            candidates[unit].discard(trait)
    return {unit: tuple(sorted(traits)) for unit, traits in candidates.items() if traits}


def infer_breakpoints(boards: Sequence[Board]) -> dict[str, tuple[int, ...]]:
    lowest: dict[str, dict[int, int]] = defaultdict(dict)
    for board in boards:
        for trait in board.traits:
            if trait.tier_current <= 0:
                continue
            tiers = lowest[trait.name]
            if trait.num_units < tiers.get(trait.tier_current, 10**6):
                tiers[trait.tier_current] = trait.num_units
    result = {}
    for name, tiers in lowest.items():
        values = sorted(set(tiers.values()))
        result[name] = tuple(values)
    return result


def carry_inferred(fresh: GameData, saved: GameData) -> GameData:
    """Copy the traits and breakpoints read from match data into freshly downloaded data of the
    same set that has none, so the app keeps them until the next stats run reads them again."""
    if fresh.set_number != saved.set_number:
        return fresh
    champions = {
        api: replace(c, traits=saved.champions[api].traits)
        if not c.traits and api in saved.champions and saved.champions[api].traits
        else c
        for api, c in fresh.champions.items()
    }
    traits = {
        api: replace(t, breakpoints=saved.traits[api].breakpoints)
        if not t.breakpoints and api in saved.traits and saved.traits[api].breakpoints
        else t
        for api, t in fresh.traits.items()
    }
    return replace(fresh, champions=champions, traits=traits)


def enrich_gamedata(gamedata: GameData, boards: Sequence[Board], *, force: bool = False) -> tuple[GameData, dict]:
    """Return a copy with missing champion traits and trait breakpoints filled in.

    ``force`` reads them again even where some are set: for sources that never publish them,
    where the ones present were read from older games."""
    report = {"champions": 0, "traits": 0}
    if not boards:
        return gamedata, report
    champion_traits = None
    champions = dict(gamedata.champions)
    for api_name, champion in gamedata.champions.items():
        if champion.traits and not force:
            continue
        if champion_traits is None:
            champion_traits = infer_champion_traits(boards)
        traits = champion_traits.get(api_name)
        if traits and traits != champion.traits:
            champions[api_name] = replace(champion, traits=traits)
            report["champions"] += 1

    breakpoints = None
    traits = dict(gamedata.traits)
    for api_name, trait in gamedata.traits.items():
        if trait.breakpoints and not force:
            continue
        if breakpoints is None:
            breakpoints = infer_breakpoints(boards)
        if api_name in breakpoints and breakpoints[api_name] != trait.breakpoints:
            traits[api_name] = replace(trait, breakpoints=breakpoints[api_name])
            report["traits"] += 1
    return replace(gamedata, champions=champions, traits=traits), report
