"""Comp statistics and the tier list, written to ``stats.json`` for the web app."""

from __future__ import annotations

import json
import math
import random
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from autotft.files import write_json
from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.meta.builds import comp_builds, keep_ids
from autotft.meta.boosts import boost_split, mechanic_traits, trait_boosts
from autotft.meta.comps import ClusterOptions, Comp, cluster_boards, find_carry, is_capstone, item_count, playable_units
from autotft.meta.early_boards import attach_early_boards
from autotft.meta.holders import early_holder, item_profiles
from autotft.places import PLAYERS, Places
from autotft.planner import PlannerCodeError, encode_team

AVERAGE_PLACEMENT = 4.5
PLACE_SD = 2.29  # standard deviation of a place from 1 to 8
# With every game of a team counted, good and bad, real comps sit close together: in public
# averages of millions of games, 28 of the 30 most played ones are between 4.17 and 5. The
# letters cut that range. S, A and D also need proof (9 chances in 10) of being better or worse
# than average; without it a comp stays in B or C.
TIER_CUTS = {"S": 4.25, "A": 4.4, "B": 4.6, "C": 4.8}  # the worst average each letter takes
PROOF = 1.28 / 1.96  # share of the 95% margin that leaves 1 chance in 10 of being wrong
TIER_ORDER = ("S", "A", "B", "C", "D")
TIER_MEANING = {
    "S": f"{TIER_CUTS['S']:g} or better, proven better than average",
    "A": f"{TIER_CUTS['A']:g} or better, proven better than average",
    "B": f"close to {AVERAGE_PLACEMENT:g}, or not proven yet",
    "C": f"worse than {TIER_CUTS['B']:g}",
    "D": f"worse than {TIER_CUTS['C']:g}, proven worse than average",
}
# A comp whose boards end this many levels above (or below) the other boards at the
# same placement levels faster (or slower) than the lobby.
LEVEL_SIGNAL = 0.25


@dataclass(frozen=True)
class StatsOptions:
    prior_boards: float = 80.0  # how far apart comps really are, until the data tells (see fitted_prior)
    min_patch_matches: int = 300
    min_augment_games: int = 8
    core_threshold: float = 0.6
    flex_threshold: float = 0.3
    holder_threshold: float = 0.4
    key_units: int = 3  # units shown with stars and items, at least
    key_units_max: int = 4  # one more when it usually holds items too
    low_sample_games: int = 150  # fewer games: shown greyed out
    learn_first: int = 10  # comps in the "learn first" list
    half_life_days: float = 2.5  # a game this many days older than the newest one counts half (0: all equal)
    cluster: ClusterOptions = ClusterOptions()
    trait_mechanics: frozenset[str] = frozenset()  # traits that count above their units by set rule
    places: Places = PLAYERS  # Double Up: both players of the first team win the game


def shrunk_mean(total: float, n: int, prior_mean: float, prior_n: float) -> float:
    """Bayesian average: small samples are pulled toward ``prior_mean``."""
    return (total + prior_mean * prior_n) / (n + prior_n) if n + prior_n else prior_mean


def margin95(placements: Sequence[int]) -> float:
    """Half-width of the 95% confidence interval of the average placement."""
    if len(placements) < 2:
        return 3.5  # one game says nothing: the whole 1-8 range
    return 1.96 * statistics.pstdev(placements) / math.sqrt(len(placements))


def tier_for(avg_placement: float, margin: float = 0.0) -> str:
    """The letter of an average place; S and A must be proven better than average, D worse."""
    if avg_placement <= TIER_CUTS["A"] and avg_placement + PROOF * margin <= AVERAGE_PLACEMENT:
        return "S" if avg_placement <= TIER_CUTS["S"] else "A"
    if avg_placement <= TIER_CUTS["B"]:
        return "B"
    if avg_placement <= TIER_CUTS["C"] or avg_placement - PROOF * margin < AVERAGE_PLACEMENT:
        return "C"
    return "D"


Weigh = Callable[[Board], float]


def recency_weigh(boards: Sequence[Board], half_life_days: float) -> Weigh | None:
    """Weights that halve every ``half_life_days`` before the newest game, so the stats follow
    the meta as it settles during a patch; ``None`` (equal weights) without dates."""
    newest = max((b.played_at for b in boards), default=0)
    if half_life_days <= 0 or not newest:
        return None
    half_life_ms = half_life_days * 86_400_000

    def weigh(board: Board) -> float:
        return 0.5 ** ((newest - board.played_at) / half_life_ms) if board.played_at else 1.0

    return weigh


def risk_profile(placements: Sequence[int]) -> dict:
    """How a comp's games spread over the 8 places: regular (few 7th-8th) or all-in (many 1st)."""
    n = len(placements)
    shares = [round(sum(1 for p in placements if p == place) / n, 4) if n else 0.0 for place in range(1, 9)]
    bottom2 = round(sum(1 for p in placements if p >= 7) / n, 4) if n else 0.0
    win = shares[0]
    if n < 30:
        style = None
    elif bottom2 <= 0.17 and win < 0.15:
        style = "steady"  # few 7th-8th, few wins: saves LP
    elif win >= 0.16 and bottom2 >= 0.25:
        style = "all-in"  # wins often, crashes often
    elif win >= 0.16:
        style = "win"
    else:
        style = None
    return {"placements": shares, "bottom2_rate": bottom2, "style": style}


def placement_summary(
    boards: Sequence[Board], total_boards: int, prior_n: float, weigh: Weigh | None = None, places: Places = PLAYERS
) -> dict:
    """Games, average place (pulled toward 4.5 on small samples), its 95% margin, top 4 and win
    rates. With ``weigh``, recent games count more in the average and the rates, and the games
    count for the number of equal games they are worth. In Double Up (``places``) a win is the
    team's: Riot's places 1 and 2.

    The pull stands for ``prior_n`` average games, with the usual spread of places: the margin is
    the one of the pulled average, which knows that comps are rarely far from 4.5."""
    n = len(boards)
    placements = [b.placement for b in boards]
    weights = [weigh(b) for b in boards] if weigh else [1.0] * n
    w_total = sum(weights)
    n_eff = w_total**2 / sum(w * w for w in weights) if weights and w_total else 0.0
    mean = sum(w * p for w, p in zip(weights, placements)) / w_total if w_total else AVERAGE_PLACEMENT
    margin = margin95([])
    if n >= 2 and n_eff:
        worth = n_eff + prior_n
        variance = (n_eff * statistics.pvariance(placements) + prior_n * PLACE_SD**2) / worth
        margin = 1.96 * math.sqrt(variance / worth)

    def rate(test) -> float:
        return round(sum(w for w, p in zip(weights, placements) if test(p)) / w_total, 4) if w_total else 0.0

    return {
        "games": n,
        "play_rate": round(n / total_boards, 4) if total_boards else 0.0,
        "avg_placement": round(shrunk_mean(mean * n_eff, n_eff, AVERAGE_PLACEMENT, prior_n), 3),
        "avg_placement_raw": round(sum(placements) / n, 3) if n else None,
        "margin": round(margin, 3),
        "top4_rate": rate(lambda p: p <= 4),
        "win_rate": rate(lambda p: places.of(p) == 1),
        "risk": risk_profile(placements),
    }


def level_note(level_delta: float) -> str:
    if level_delta >= LEVEL_SIGNAL:
        return f"Its boards end {level_delta:.1f} level above the other boards at the same place."
    if level_delta <= -LEVEL_SIGNAL:
        return f"Its boards end {-level_delta:.1f} level below the other boards at the same place."
    return "Its boards end at the same level as the other boards at the same place."


def game_plan(carry_cost: int, three_star_rate: float, level_delta: float) -> dict:
    """A leveling plan from the carry's cost, how often it ends 3-star, and how high the comp's
    boards end compared with the other boards at the same placement.

    Comparing at equal placement matters: winners end at level 9 simply because they live
    longer, so a raw average level would call almost every strong comp "Fast 9".
    """
    note = level_note(level_delta)
    if carry_cost and carry_cost <= 3 and three_star_rate >= 0.4:
        level = {1: 5, 2: 6, 3: 7}[carry_cost]
        return {
            "style": "reroll",
            "summary": f"Reroll at level {level}",
            "detail": f"Slow roll at level {level} while staying above 50 gold until the carry is 3-star, "
            f"then level up and stabilize the board. {note}",
        }
    if level_delta >= LEVEL_SIGNAL or (carry_cost >= 5 and level_delta > -LEVEL_SIGNAL):
        return {
            "style": "fast9",
            "summary": "Fast 9",
            "detail": f"Level 8 at 4-1, keep econ, reach level 9 around 5-1 and roll for 5-costs. {note}",
        }
    return {
        "style": "standard",
        "summary": "Level 8 roll down",
        "detail": f"Level 8 at 4-1 or 4-2 and roll down until the carry is 2-star. {note}",
    }


class _Names:
    def __init__(self, gamedata: GameData | None):
        self.gamedata = gamedata
        self._display = _distinct_names(gamedata) if gamedata else {}

    def champion(self, api_name: str) -> dict:
        gd = self.gamedata
        champion = gd.champions.get(api_name) if gd else None
        return {
            "id": api_name,
            "name": self._display.get(api_name) or (gd.champion_name(api_name) if gd else api_name),
            "cost": champion.cost if champion else 0,
            "icon": champion.icon if champion else None,
        }

    def item(self, api_name: str) -> dict:
        gd = self.gamedata
        item = gd.items.get(api_name) if gd else None
        return {
            "id": api_name,
            "name": gd.item_name(api_name) if gd else api_name,
            "kind": item.kind if item else "other",
            "icon": item.icon if item else None,
        }

    def augment(self, api_name: str) -> dict:
        gd = self.gamedata
        augment = gd.augments.get(api_name) if gd else None
        return {
            "id": api_name,
            "name": gd.augment_name(api_name) if gd else api_name,
            "icon": augment.icon if augment else None,
        }

    def trait(self, api_name: str) -> dict:
        gd = self.gamedata
        trait = gd.traits.get(api_name) if gd else None
        return {
            "id": api_name,
            "name": gd.trait_name(api_name) if gd else api_name,
            "icon": trait.icon if trait else None,
        }


def _distinct_names(gamedata: GameData) -> dict[str, str]:
    """Champions sharing a name get their trait added: Set 19 has "Akali (K/DA)" and "Akali (True Damage)"."""
    by_name: dict[str, list[str]] = defaultdict(list)
    for api_name, champion in gamedata.champions.items():
        by_name[champion.name].append(api_name)
    names = {}
    for name, api_names in by_name.items():
        if len(api_names) < 2:
            continue
        for api_name in api_names:
            shared = [
                t for t in gamedata.champions[api_name].traits if not (t in gamedata.traits and gamedata.traits[t].is_unique)
            ]
            label = gamedata.trait_name(shared[0]) if shared else f"{gamedata.champion_cost(api_name)}-cost"
            names[api_name] = f"{name} ({label})"
    return names


def typical_stars(stars: Sequence[int]) -> int:
    """Most common star level (the higher one on a tie)."""
    if not stars:
        return 1
    counts = Counter(stars)
    return max(counts, key=lambda s: (counts[s], s))


def key_unit_ids(
    comp: Comp, boards: Sequence[Board], gamedata: GameData | None, units: Sequence[dict], options: StatsOptions
) -> list[str]:
    """The comp's most important units: the carry, then the units holding the most items,
    then the most played units if fewer than ``options.key_units`` hold items."""
    load: Counter[str] = Counter()
    for board in boards:
        for unit in playable_units(board, gamedata):
            if not is_capstone(unit.character_id, gamedata):
                load[unit.character_id] += item_count(unit, gamedata)
    per_board = {api: n / len(boards) for api, n in load.items()} if boards else {}
    chosen = [comp.carry] if comp.carry else []
    for api, value in sorted(per_board.items(), key=lambda kv: (-kv[1], kv[0])):
        if api in chosen or value < 0.5:
            continue
        if len(chosen) >= options.key_units and (len(chosen) >= options.key_units_max or value < 1.5):
            break
        chosen.append(api)
    for unit in units:  # most played first
        if len(chosen) >= options.key_units:
            break
        if unit["id"] not in chosen and not is_capstone(unit["id"], gamedata):
            chosen.append(unit["id"])
    return chosen


def item_table(boards: Sequence[Board], holder: str, comp_avg: float, prior_n: float, names: _Names) -> list[dict]:
    """Items on one unit across a comp's boards, most frequent first."""
    held = [b for b in boards if any(u.character_id == holder for u in b.units)]
    totals: dict[str, list[int]] = defaultdict(list)
    for board in held:
        for unit in board.units:
            if unit.character_id == holder:
                for item in set(unit.items):
                    totals[item].append(board.placement)
                break
    rows = []
    for item, placements in totals.items():
        info = names.item(item)
        if info["kind"] == "component":
            continue
        rows.append(
            {
                **info,
                "games": len(placements),
                "frequency": round(len(placements) / len(held), 4) if held else 0.0,
                **place_versus(placements, comp_avg, prior_n),
            }
        )
    rows.sort(key=lambda r: (-r["games"], r["avg_placement"]))
    return rows


BOOTSTRAP_ROUNDS = 200


class CompAverage(float):
    """A comp's raw average place that also carries bootstrap replicates of itself: its games
    drawn again at random, with replacement, ``BOOTSTRAP_ROUNDS`` times."""

    replicates: tuple[float, ...] = ()


def comp_average(placements: Sequence[int]) -> CompAverage:
    value = CompAverage(statistics.fmean(placements) if placements else AVERAGE_PLACEMENT)
    if len(placements) >= 2:
        rng = random.Random(len(placements) * 1009 + sum(placements))  # same games, same margins
        n = len(placements)
        value.replicates = tuple(s / n for s in _resampled_sums(rng, placements))
    return value


EXACT_RESAMPLE = 30  # more games than this: a resampled sum is drawn from its normal law (same result, faster)


def _resampled_sums(rng: random.Random, placements: Sequence[int]) -> list[float]:
    """Sums of ``BOOTSTRAP_ROUNDS`` resamples of the games."""
    n = len(placements)
    if n > EXACT_RESAMPLE:
        total, spread = sum(placements), math.sqrt(n) * statistics.pstdev(placements)
        return [rng.gauss(total, spread) for _ in range(BOOTSTRAP_ROUNDS)]
    draws = rng.choices(placements, k=n * BOOTSTRAP_ROUNDS)
    return [sum(draws[i : i + n]) for i in range(0, len(draws), n)]


def _quantile(values: Sequence[float], q: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, max(0, round(q * (len(ordered) - 1))))]


def place_versus(placements: Sequence[int], comp_avg: float, prior_n: float) -> dict:
    """Average place of a subset of a comp's games against the comp's own: the gap, its 95%
    margin, and whether the gap is sure (the margin does not reach 0).

    The gap is a composite: a shrunk average of the subset minus the comp's average, which is
    itself uncertain. When ``comp_avg`` carries bootstrap replicates (``comp_average``), the
    margin comes from drawing both again many times; it is never narrower than the simple
    formula, which ignores the comp's own uncertainty."""
    avg = shrunk_mean(sum(placements), len(placements), comp_avg, prior_n)
    margin = margin95(placements)
    delta = avg - comp_avg
    replicates = getattr(comp_avg, "replicates", ())
    if replicates and len(placements) >= 2:
        rng = random.Random(len(placements) * 7919 + sum(placements))
        n = len(placements)
        gaps = [shrunk_mean(t, n, c, prior_n) - c for t, c in zip(_resampled_sums(rng, placements), replicates)]
        low, high = _quantile(gaps, 0.025), _quantile(gaps, 0.975)
        margin = max(margin, (high - low) / 2, abs(delta - low) if delta > 0 else abs(high - delta))
    return {
        "avg_placement": round(avg, 3),
        "delta": round(delta, 3),
        "margin": round(margin, 3),
        "sure": abs(delta) > margin,
    }


MIN_SPLIT_GAMES = 8  # games at a star level or a trait tier before it gets a line
MIN_CARRY_SHARE = 0.05  # a final carry of fewer of the comp's games than this gets no line


def final_carries(
    boards: Sequence[Board], gamedata: GameData | None, comp_avg: float, prior_n: float, names: _Names
) -> list[dict]:
    """How the comp's games end: who holds the most items on the final board, most common first.

    ``share`` is the part of the comp's games, ``top4_share`` the part of its top 4s. A carry
    found late has a better place mostly because the game lasted long enough to find it, so its
    ``level`` comes with it: this describes the good games, it does not rate the champion."""
    ends: dict[str, list[Board]] = defaultdict(list)
    for board in boards:
        carry = find_carry(board, gamedata)
        if carry:
            ends[carry].append(board)
    top4 = sum(b.placement <= 4 for b in boards)
    rows = []
    for api_name, ended in ends.items():
        if len(ended) < max(MIN_SPLIT_GAMES, MIN_CARRY_SHARE * len(boards)):
            continue
        levels = [b.level for b in ended if b.level]
        rows.append(
            {
                **names.champion(api_name),
                "games": len(ended),
                "share": round(len(ended) / len(boards), 4),
                "top4_share": round(sum(b.placement <= 4 for b in ended) / top4, 4) if top4 else 0.0,
                "level": round(statistics.fmean(levels), 1) if levels else None,
                **place_versus([b.placement for b in ended], comp_avg, prior_n),
            }
        )
    rows.sort(key=lambda r: (-r["games"], r["id"]))
    return rows


HIGH_ELO = ("CHALLENGER", "GRANDMASTER", "MASTER")


def elo_split(boards: Sequence[Board], lobby_of: Mapping[str, str], comp_avg: float, prior_n: float) -> dict | None:
    """The comp's average place in Master+ lobbies against lower ones (lobby rank from the
    players AutoTFT knows): a comp that does better high up is not just farming weaker lobbies,
    one that does worse leans on them. ``None`` without enough games on both sides."""
    high = [b.placement for b in boards if lobby_of.get(b.match_id) in HIGH_ELO]
    low = [b.placement for b in boards if lobby_of.get(b.match_id) and lobby_of[b.match_id] not in HIGH_ELO]
    if len(high) < MIN_SPLIT_GAMES or len(low) < MIN_SPLIT_GAMES:
        return None
    high_row = place_versus(high, comp_avg, prior_n)
    low_row = place_versus(low, comp_avg, prior_n)
    gap = high_row["avg_placement"] - low_row["avg_placement"]
    margin = (high_row["margin"] ** 2 + low_row["margin"] ** 2) ** 0.5
    sure = abs(gap) > margin
    verdict = ("better high up" if gap < 0 else "leans on weaker lobbies") if sure else "the same"
    return {
        "high": {"games": len(high), **high_row},
        "low": {"games": len(low), **low_row},
        "gap": round(gap, 3),
        "margin": round(margin, 3),
        "sure": sure,
        "verdict": verdict,
    }


def star_value(boards: Sequence[Board], unit_id: str, comp_avg: float, prior_n: float) -> list[dict]:
    """Average place by the unit's star level in the comp's games (2-star against 3-star)."""
    by_stars: dict[int, list[int]] = defaultdict(list)
    for board in boards:
        unit = next((u for u in board.units if u.character_id == unit_id), None)
        if unit is not None:
            by_stars[unit.stars].append(board.placement)
    total = sum(len(p) for p in by_stars.values())
    return [
        {"stars": stars, "games": len(p), "share": round(len(p) / total, 4), **place_versus(p, comp_avg, prior_n)}
        for stars, p in sorted(by_stars.items())
        if len(p) >= MIN_SPLIT_GAMES
    ]


def trait_tiers(
    boards: Sequence[Board],
    trait: str,
    comp_avg: float,
    prior_n: float,
    gamedata: GameData | None,
    mechanics: frozenset[str] = frozenset(),
) -> dict:
    """Average place by the trait's active tier in the comp's games, with an emblem held, and
    with the trait counted above its champions without one (an augment such as a Heart)."""
    by_units: dict[int, list[int]] = defaultdict(list)
    for board in boards:
        state = next((t for t in board.traits if t.name == trait), None)
        if state is not None and state.active:
            by_units[state.num_units].append(board.placement)
    total = sum(len(p) for p in by_units.values())
    tiers = [
        {"units": n, "games": len(p), "share": round(len(p) / total, 4), **place_versus(p, comp_avg, prior_n)}
        for n, p in sorted(by_units.items())
        if len(p) >= MIN_SPLIT_GAMES
    ]
    split = boost_split(boards, trait, gamedata, mechanics)
    plain = split.get("none", [])

    def line(kind: str) -> dict | None:
        placements = split.get(kind, [])
        if len(placements) < MIN_SPLIT_GAMES or len(plain) < MIN_SPLIT_GAMES:
            return None
        return {"games": len(placements), "share": round(len(placements) / total, 4), **place_versus(placements, comp_avg, prior_n)}

    return {"tiers": tiers if len(tiers) > 1 else [], "emblem": line("emblem"), "boost": line("extra")}


WINNING_BOARDS = 3


def winning_boards(boards: Sequence[Board], gamedata: GameData | None, names: _Names, *, limit: int = WINNING_BOARDS) -> list[dict]:
    """Real boards that won with the comp, the most recent first: units, stars and items as they
    ended the game. No player is named; only the board is kept."""
    wins = sorted((b for b in boards if b.placement == 1), key=lambda b: (-b.played_at, b.match_id))
    out = []
    for board in wins[:limit]:
        units = sorted(
            playable_units(board, gamedata),
            key=lambda u: (-(gamedata.champion_cost(u.character_id) if gamedata else 0), u.character_id),
        )
        out.append(
            {
                "level": board.level,
                "played_at": board.played_at,
                "units": [
                    {**names.champion(u.character_id), "stars": u.stars, "items": [names.item(i) for i in u.items]}
                    for u in units
                ],
            }
        )
    return out


MIN_BUILD_GAMES = 5  # games on one 3-item build before it is listed


def build_table(
    boards: Sequence[Board], holder: str, comp_avg: float, prior_n: float, names: _Names, *, limit: int = 3
) -> list[dict]:
    """Full builds (3 completed items, in any order) on one unit across a comp's boards: how often,
    the average place pulled toward the comp's and its 95% margin. Only boards where the unit holds
    3 completed items count, so a build's share is among finished builds."""
    builds: dict[tuple[str, ...], list[int]] = defaultdict(list)
    complete = 0
    for board in boards:
        unit = next((u for u in board.units if u.character_id == holder), None)
        if unit is None:
            continue
        done = tuple(sorted(i for i in unit.items if names.item(i)["kind"] != "component"))
        if len(done) != 3:
            continue
        complete += 1
        builds[done].append(board.placement)
    rows = []
    for items, placements in builds.items():
        if len(placements) < MIN_BUILD_GAMES:
            continue
        rows.append(
            {
                "items": [names.item(i) for i in items],
                "games": len(placements),
                "frequency": round(len(placements) / complete, 4),
                "avg_placement": round(shrunk_mean(sum(placements), len(placements), comp_avg, prior_n), 3),
                "margin": round(margin95(placements), 3),
            }
        )
    # The best place first among the builds played enough; ties go to the more common one.
    rows.sort(key=lambda r: (r["avg_placement"], -r["games"]))
    return rows[:limit]


def level_baseline(boards: Sequence[Board]) -> dict[int, float]:
    """Average final level of the boards at each placement: 1st place ends higher than 8th."""
    levels: dict[int, list[int]] = defaultdict(list)
    for board in boards:
        if board.level:
            levels[board.placement].append(board.level)
    return {placement: statistics.fmean(values) for placement, values in levels.items()}


def contest_table(boards: Sequence[Board], comp_avg: float, prior_n: float) -> list[dict]:
    """Average place by how many players of the lobby ended on the comp: alone, 2, 3 or more.
    Read on final boards, so it is a general fact about the comp, known before any game."""
    per_match = Counter(b.match_id for b in boards)
    by_count: dict[int, list[int]] = defaultdict(list)
    for board in boards:
        by_count[min(per_match[board.match_id], 3)].append(board.placement)
    rows = [
        {"players": n, "games": len(p), "share": round(len(p) / len(boards), 4), **place_versus(p, comp_avg, prior_n)}
        for n, p in sorted(by_count.items())
        if len(p) >= MIN_SPLIT_GAMES
    ]
    return rows if len(rows) > 1 else []


SPECIAL_KINDS = ("artifact", "radiant", "emblem")


def special_items(boards: Sequence[Board], comp_avg: float, prior_n: float, names: _Names, *, limit: int = 8) -> list[dict]:
    """Artifacts, radiant items and emblems seen on the comp's boards (any unit), best place first."""
    seen: dict[str, list[int]] = defaultdict(list)
    for board in boards:
        on_board = {i for u in board.units for i in u.items if names.item(i)["kind"] in SPECIAL_KINDS}
        for item in on_board:
            seen[item].append(board.placement)
    rows = [
        {**names.item(i), "games": len(p), "frequency": round(len(p) / len(boards), 4), **place_versus(p, comp_avg, prior_n)}
        for i, p in seen.items()
        if len(p) >= MIN_SPLIT_GAMES
    ]
    rows.sort(key=lambda r: (r["avg_placement"], -r["games"]))
    return rows[:limit]


TREND_DAYS = 3
DAY_MS = 24 * 3600 * 1000


def recent_trend(boards: Sequence[Board], total_boards: int, all_played_at: Sequence[int]) -> dict | None:
    """Play rate and average place over the last TREND_DAYS days against the days before, inside
    the stats' own games: is the comp rising or falling right now?"""
    dated = [t for t in all_played_at if t]
    if not dated:
        return None
    cut = max(dated) - TREND_DAYS * DAY_MS
    total_recent = sum(1 for t in dated if t >= cut)
    total_before = len(dated) - total_recent
    recent = [b.placement for b in boards if b.played_at and b.played_at >= cut]
    before = [b.placement for b in boards if b.played_at and b.played_at < cut]
    if total_recent < 80 or total_before < 80 or len(recent) < MIN_SPLIT_GAMES or len(before) < MIN_SPLIT_GAMES:
        return None
    pick_recent, pick_before = len(recent) / total_recent, len(before) / total_before
    avg_recent, avg_before = statistics.fmean(recent), statistics.fmean(before)
    margin = math.sqrt(margin95(recent) ** 2 + margin95(before) ** 2)
    return {
        "days": TREND_DAYS,
        "play_rate": round(pick_recent, 4),
        "play_rate_before": round(pick_before, 4),
        "play_change": round(pick_recent / pick_before - 1, 3) if pick_before else None,
        "avg_placement": round(avg_recent, 3),
        "avg_placement_before": round(avg_before, 3),
        "place_change": round(avg_recent - avg_before, 3),
        "place_sure": abs(avg_recent - avg_before) > margin,
        "direction": "rising" if pick_recent > pick_before * 1.25 else ("falling" if pick_recent < pick_before * 0.8 else "steady"),
    }


def describe_comp(
    comp: Comp,
    total_boards: int,
    gamedata: GameData | None,
    options: StatsOptions,
    names: _Names,
    baseline: dict[int, float] | None = None,
    weigh: Weigh | None = None,
    all_played_at: Sequence[int] = (),
) -> dict:
    boards = comp.boards
    summary = placement_summary(boards, total_boards, options.prior_boards, weigh, options.places)
    comp_avg = comp_average([b.placement for b in boards])  # the raw average, with bootstrap replicates

    star_totals: dict[str, list[int]] = defaultdict(list)
    for board in boards:
        for unit in playable_units(board, gamedata):
            star_totals[unit.character_id].append(unit.stars)
    units = []
    for api_name, freq in sorted(comp.unit_freq.items(), key=lambda kv: (-kv[1], kv[0])):
        if freq < options.flex_threshold:
            continue
        stars = star_totals.get(api_name) or [1]
        units.append(
            {
                **names.champion(api_name),
                "frequency": round(freq, 4),
                "avg_stars": round(statistics.fmean(stars), 2),
                "stars": typical_stars(stars),
                "three_star_rate": round(sum(1 for s in stars if s >= 3) / len(stars), 4),
                "role": "core" if freq >= options.core_threshold else "flex",
            }
        )

    levels = [b.level for b in boards if b.level]
    avg_level = statistics.fmean(levels) if levels else 0.0
    baseline = baseline if baseline is not None else level_baseline(boards)
    deltas = [b.level - baseline[b.placement] for b in boards if b.level and b.placement in baseline]
    level_delta = statistics.fmean(deltas) if deltas else 0.0
    typical_size = max(1, min(10, round(statistics.median(levels)) if levels else 8))
    by_priority = sorted(units, key=lambda u: (-u["frequency"], -u["cost"], u["name"]))
    final_board = by_priority[:typical_size]

    planner_code = None
    if gamedata is not None:
        try:
            planner_code = encode_team([u["id"] for u in by_priority[:10]], gamedata)
        except PlannerCodeError:
            planner_code = None

    carry_info = None
    three_star_rate = 0.0
    if comp.carry:
        carry_boards = [b for b in boards if any(u.character_id == comp.carry for u in b.units)]
        carry_stars = [u.stars for b in carry_boards for u in b.units if u.character_id == comp.carry]
        three_star_rate = sum(1 for s in carry_stars if s >= 3) / len(carry_stars) if carry_stars else 0.0
        carry_info = {
            **names.champion(comp.carry),
            "three_star_rate": round(three_star_rate, 4),
            "items": item_table(boards, comp.carry, comp_avg, options.prior_boards, names)[:8],
            "builds": build_table(boards, comp.carry, comp_avg, options.prior_boards, names),
            "by_stars": star_value(boards, comp.carry, comp_avg, options.prior_boards),
        }

    holder_counts: Counter[str] = Counter()
    for board in boards:
        for unit in playable_units(board, gamedata):
            if (
                unit.character_id != comp.carry
                and not is_capstone(unit.character_id, gamedata)
                and item_count(unit, gamedata) >= 2
            ):
                holder_counts[unit.character_id] += 1
    holders = [
        {
            **names.champion(api_name),
            "frequency": round(n / len(boards), 4),
            "items": item_table(boards, api_name, comp_avg, options.prior_boards, names)[:6],
        }
        for api_name, n in holder_counts.most_common()
        if n / len(boards) >= options.holder_threshold
    ]

    by_id = {u["id"]: u for u in units}
    key_units = []
    for api_name in key_unit_ids(comp, boards, gamedata, units, options):
        stars = star_totals.get(api_name) or [1]
        key_units.append(
            {
                **names.champion(api_name),
                "frequency": by_id[api_name]["frequency"] if api_name in by_id else round(comp.unit_freq.get(api_name, 0.0), 4),
                "stars": typical_stars(stars),
                "three_star_rate": round(sum(1 for s in stars if s >= 3) / len(stars), 4),
                "items": item_table(boards, api_name, comp_avg, options.prior_boards, names)[:3],
                "by_stars": star_value(boards, api_name, comp_avg, options.prior_boards),
            }
        )

    components: Counter[str] = Counter()
    if gamedata is not None:
        for row in (carry_info["items"][:3] if carry_info else []) + [i for h in holders for i in h["items"][:3]]:
            components.update(gamedata.components_of(row["id"]))
    key_components = [
        {**names.item(api_name), "weight": n} for api_name, n in components.most_common() if api_name
    ][:6]

    trait_counts: Counter[tuple[str, int]] = Counter()
    for board in boards:
        for trait in board.active_traits:
            trait_counts[(trait.name, trait.num_units)] += 1
    best_trait_levels: dict[str, tuple[int, int]] = {}
    for (name, num_units), n in trait_counts.items():
        if name not in best_trait_levels or n > best_trait_levels[name][1]:
            best_trait_levels[name] = (num_units, n)
    traits = [
        {
            **names.trait(name),
            "units": num_units,
            "frequency": round(n / len(boards), 4),
            **trait_tiers(boards, name, comp_avg, options.prior_boards, gamedata, options.trait_mechanics),
        }
        for name, (num_units, n) in sorted(
            best_trait_levels.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0])
        )
        if n / len(boards) >= 0.5
    ]

    augment_placements: dict[str, list[int]] = defaultdict(list)
    for board in boards:
        for augment in set(board.augments):
            augment_placements[augment].append(board.placement)
    augments = []
    for api_name, placements in augment_placements.items():
        if len(placements) < options.min_augment_games:
            continue
        avg = shrunk_mean(sum(placements), len(placements), comp_avg, options.prior_boards)
        augments.append(
            {
                **names.augment(api_name),
                "games": len(placements),
                "avg_placement": round(avg, 3),
                "delta": round(avg - comp_avg, 3),
            }
        )
    augments.sort(key=lambda a: (a["delta"], -a["games"]))

    late_game = [
        {**names.champion(api_name), "frequency": round(freq, 4)}
        for api_name, freq in sorted(comp.unit_freq.items(), key=lambda kv: (-kv[1], kv[0]))
        if is_capstone(api_name, gamedata) and freq >= 0.05
    ]

    carry_cost = names.champion(comp.carry)["cost"] if comp.carry else 0
    contested = contest_table(boards, comp_avg, options.prior_boards)
    specials = special_items(boards, comp_avg, options.prior_boards, names)
    return {
        "id": comp.id,
        "name": comp.name,
        "tier": tier_for(summary["avg_placement"], summary["margin"]),
        **summary,
        "low_sample": summary["games"] < options.low_sample_games,
        "carry": carry_info,
        "final_carries": final_carries(boards, gamedata, comp_avg, options.prior_boards, names),
        "main_trait": names.trait(comp.trait) if comp.trait else None,
        "units": units,
        "final_board": [u["id"] for u in final_board],
        "winning_boards": winning_boards(boards, gamedata, names),
        "planner_code": planner_code,
        "item_holders": holders,
        "key_units": key_units,
        "key_components": key_components,
        "traits": traits,
        "augments": augments[:15],
        "late_game": late_game,
        "avg_level": round(avg_level, 2),
        "level_delta": round(level_delta, 2),
        "plan": game_plan(carry_cost, three_star_rate, level_delta),
        "contested": contested,
        "special_items": specials,
        "trend": recent_trend(boards, total_boards, all_played_at),
        "builds": comp_builds(boards, comp.unit_freq, gamedata, comp_avg, options.prior_boards, place_versus, names),
    }


def safe_placement(comp: dict) -> float:
    """The worst average placement the margin of error allows: what the ranking trusts."""
    return comp["avg_placement"] + comp.get("margin", 0.0)


def augment_overview(boards: Sequence[Board], options: StatsOptions, names: _Names) -> list[dict]:
    """Average placement of each augment overall and by pick slot (2-1, 3-2, 4-2)."""
    overall: dict[str, list[int]] = defaultdict(list)
    by_slot: dict[str, dict[int, list[int]]] = defaultdict(lambda: defaultdict(list))
    for board in boards:
        for slot, augment in enumerate(board.augments[:3]):
            overall[augment].append(board.placement)
            by_slot[augment][slot].append(board.placement)
    rows = []
    for api_name, placements in overall.items():
        if len(placements) < options.min_augment_games:
            continue
        slots = {}
        for slot, label in enumerate(("2-1", "3-2", "4-2")):
            values = by_slot[api_name].get(slot, [])
            if len(values) >= options.min_augment_games:
                slots[label] = {
                    "games": len(values),
                    "avg_placement": round(
                        shrunk_mean(sum(values), len(values), AVERAGE_PLACEMENT, options.prior_boards), 3
                    ),
                }
        rows.append(
            {
                **names.augment(api_name),
                "games": len(placements),
                "avg_placement": round(
                    shrunk_mean(sum(placements), len(placements), AVERAGE_PLACEMENT, options.prior_boards), 3
                ),
                "top4_rate": round(sum(1 for p in placements if p <= 4) / len(placements), 4),
                "by_stage": slots,
            }
        )
    rows.sort(key=lambda r: r["avg_placement"])
    return rows


def select_patches(patch_counts: Sequence[tuple[str, int]], min_matches: int) -> list[str]:
    """Newest patch, plus older ones only until there are enough matches."""
    chosen, total = [], 0
    for patch, count in patch_counts:
        chosen.append(patch)
        total += count
        if total >= min_matches:
            break
    return chosen


PRIOR_RANGE = (5.0, 80.0)


def fitted_prior(groups: Sequence[Sequence[int]], fallback: float) -> float:
    """The pull toward 4.5, in games, fitted on the data (empirical Bayes): the spread of the
    places inside a comp over the real spread between comps. Comps that truly differ a lot get
    a light pull, so a rare strong comp is not flattened; comps that barely differ get a strong
    one, so a lucky small comp is not inflated. ``fallback`` with too few comps to tell."""
    groups = [g for g in groups if len(g) >= 2]
    if len(groups) < 5:
        return fallback
    within = statistics.fmean(statistics.pvariance(g) for g in groups)
    means = [statistics.fmean(g) for g in groups]
    noise = statistics.fmean(within / len(g) for g in groups)
    between = statistics.pvariance(means) - noise
    if between <= 0:
        return PRIOR_RANGE[1]
    return round(min(max(within / between, PRIOR_RANGE[0]), PRIOR_RANGE[1]), 1)


def build_stats(
    boards: Sequence[Board],
    gamedata: GameData | None,
    *,
    patches: Sequence[str] = (),
    options: StatsOptions = StatsOptions(),
    sources: dict | None = None,
    lobby_of: Mapping[str, str] | None = None,
    previous_comps: Sequence[dict] | None = None,
) -> dict:
    names = _Names(gamedata)
    comps, unclassified = cluster_boards(boards, gamedata, options.cluster)
    prior = fitted_prior([[b.placement for b in c.boards] for c in comps], options.prior_boards)
    options = replace(options, prior_boards=prior, trait_mechanics=mechanic_traits(boards, gamedata))
    baseline = level_baseline(boards)
    weigh = recency_weigh(boards, options.half_life_days)
    played_at = [b.played_at for b in boards]
    described = [describe_comp(c, len(boards), gamedata, options, names, baseline, weigh, played_at) for c in comps]
    keep_ids(described, previous_comps)  # a comp renamed or put together since the last stats keeps its links
    if lobby_of:
        for comp, row in zip(comps, described):
            split = elo_split(comp.boards, lobby_of, row["avg_placement"], options.prior_boards)
            if split:
                row["elo_split"] = split
    profiles = item_profiles(boards, gamedata)
    for comp in described:
        comp["early_holder"] = early_holder(comp, profiles, gamedata)
    described.sort(key=lambda c: (TIER_ORDER.index(c["tier"]), safe_placement(c), -c["games"]))
    attach_early_boards(described, gamedata, profiles)
    learn_first = [c["id"] for c in described[: options.learn_first]]
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "set_number": gamedata.set_number if gamedata else None,
        "set_name": gamedata.set_name if gamedata else None,
        "patches": list(patches),
        "boards": len(boards),
        "matches": len({b.match_id for b in boards}),
        "unclassified_boards": len(unclassified),
        "sources": sources or {},
        "comps": described,
        "learn_first": learn_first,
        "half_life_days": options.half_life_days if weigh else None,
        "prior_boards": prior,
        "level_baseline": {str(k): round(v, 3) for k, v in sorted(baseline.items())},
        "augments": augment_overview(boards, options, names),
        "trait_boosts": trait_boosts(boards, gamedata, options.trait_mechanics, place_versus, options.prior_boards),
        "trait_mechanics": sorted(options.trait_mechanics),
    }


def save_stats(stats: dict, path: Path) -> None:
    write_json(path, stats)


def load_stats(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
