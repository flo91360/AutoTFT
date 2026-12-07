"""Comp statistics and the tier list, written to ``stats.json`` for the web app."""

from __future__ import annotations

import json
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.meta.comps import ClusterOptions, Comp, cluster_boards, item_count, playable_units
from autotft.planner import PlannerCodeError, encode_team

AVERAGE_PLACEMENT = 4.5
TIERS = (("S", 4.0), ("A", 4.25), ("B", 4.5), ("C", 4.75))


@dataclass(frozen=True)
class StatsOptions:
    prior_boards: float = 20.0
    min_patch_matches: int = 300
    min_augment_games: int = 8
    core_threshold: float = 0.6
    flex_threshold: float = 0.3
    holder_threshold: float = 0.4
    key_units: int = 3  # units shown with stars and items, at least
    key_units_max: int = 4  # one more when it usually holds items too
    cluster: ClusterOptions = ClusterOptions()


def shrunk_mean(total: float, n: int, prior_mean: float, prior_n: float) -> float:
    """Bayesian average: small samples are pulled toward ``prior_mean``."""
    return (total + prior_mean * prior_n) / (n + prior_n) if n + prior_n else prior_mean


def tier_for(avg_placement: float) -> str:
    for tier, threshold in TIERS:
        if avg_placement <= threshold:
            return tier
    return "D"


def placement_summary(boards: Sequence[Board], total_boards: int, prior_n: float) -> dict:
    n = len(boards)
    placements = [b.placement for b in boards]
    total = float(sum(placements))
    return {
        "games": n,
        "play_rate": round(n / total_boards, 4) if total_boards else 0.0,
        "avg_placement": round(shrunk_mean(total, n, AVERAGE_PLACEMENT, prior_n), 3),
        "avg_placement_raw": round(total / n, 3) if n else None,
        "top4_rate": round(sum(1 for p in placements if p <= 4) / n, 4) if n else 0.0,
        "win_rate": round(sum(1 for p in placements if p == 1) / n, 4) if n else 0.0,
    }


def game_plan(carry_cost: int, three_star_rate: float, avg_level: float) -> dict:
    """A rule-of-thumb leveling plan from the carry's cost and how often it ends 3-star."""
    if carry_cost and carry_cost <= 3 and three_star_rate >= 0.4:
        level = {1: 5, 2: 6, 3: 7}[carry_cost]
        return {
            "style": "reroll",
            "summary": f"Reroll at level {level}",
            "detail": f"Slow roll at level {level} while staying above 50 gold until the carry is 3-star, "
            "then level up and stabilize the board.",
        }
    if carry_cost >= 5 or avg_level >= 8.8:
        return {
            "style": "fast9",
            "summary": "Fast 9",
            "detail": "Level 8 at 4-1, keep econ, reach level 9 around 5-1 and roll for 5-costs.",
        }
    return {
        "style": "standard",
        "summary": "Level 8 roll down",
        "detail": "Level 8 at 4-1 or 4-2 and roll down for the 4-cost carry at 2 stars.",
    }


class _Names:
    def __init__(self, gamedata: GameData | None):
        self.gamedata = gamedata

    def champion(self, api_name: str) -> dict:
        gd = self.gamedata
        champion = gd.champions.get(api_name) if gd else None
        return {
            "id": api_name,
            "name": gd.champion_name(api_name) if gd else api_name,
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
        if unit["id"] not in chosen:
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
                "avg_placement": round(shrunk_mean(sum(placements), len(placements), comp_avg, prior_n), 3),
            }
        )
    rows.sort(key=lambda r: (-r["games"], r["avg_placement"]))
    return rows


def describe_comp(
    comp: Comp, total_boards: int, gamedata: GameData | None, options: StatsOptions, names: _Names
) -> dict:
    boards = comp.boards
    summary = placement_summary(boards, total_boards, options.prior_boards)
    comp_avg = summary["avg_placement_raw"] or AVERAGE_PLACEMENT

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
        }

    holder_counts: Counter[str] = Counter()
    for board in boards:
        for unit in playable_units(board, gamedata):
            if unit.character_id != comp.carry and item_count(unit, gamedata) >= 2:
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
        {**names.trait(name), "units": num_units, "frequency": round(n / len(boards), 4)}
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

    carry_cost = names.champion(comp.carry)["cost"] if comp.carry else 0
    return {
        "id": comp.id,
        "name": comp.name,
        "tier": tier_for(summary["avg_placement"]),
        **summary,
        "carry": carry_info,
        "main_trait": names.trait(comp.trait) if comp.trait else None,
        "units": units,
        "final_board": [u["id"] for u in final_board],
        "planner_code": planner_code,
        "item_holders": holders,
        "key_units": key_units,
        "key_components": key_components,
        "traits": traits,
        "augments": augments[:15],
        "avg_level": round(avg_level, 2),
        "plan": game_plan(carry_cost, three_star_rate, avg_level),
    }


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


def build_stats(
    boards: Sequence[Board],
    gamedata: GameData | None,
    *,
    patches: Sequence[str] = (),
    options: StatsOptions = StatsOptions(),
    sources: dict | None = None,
) -> dict:
    names = _Names(gamedata)
    comps, unclassified = cluster_boards(boards, gamedata, options.cluster)
    described = [describe_comp(c, len(boards), gamedata, options, names) for c in comps]
    described.sort(key=lambda c: (c["avg_placement"], -c["games"]))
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
        "augments": augment_overview(boards, options, names),
    }


def save_stats(stats: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_stats(path: Path) -> dict | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))
