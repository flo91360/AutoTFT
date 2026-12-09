"""The augment tier list: how good each augment is, whatever the comp.

Riot's match data stopped listing the augments players take in Set 13, so the numbers
come from another source, saved in ``augment_stats.json``::

    {"source": "MetaTFT", "url": "https://...", "fetched_at": "2026-12-09T15:00:00+00:00",
     "rank": "Emerald+", "patch": "16.24", "games": 812345,
     "augments": [{"id": "DA_19_AimHigh", "name": "Aim High", "avg_placement": 4.31,
                   "games": 51234, "top4_rate": 0.55, "win_rate": 0.14,
                   "by_stage": {"2-1": {"avg_placement": 4.28, "games": 20111}}}]}

Only ``augments``, with a name (or id) and an average place each, is needed. A tier
compares the augment's average place with the average augment's at the same stage:
the choice in game is always between augments offered together.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Iterable
from pathlib import Path

from autotft.meta.augments import fold, name_key
from autotft.meta.stats import AVERAGE_PLACEMENT, TIER_ORDER, shrunk_mean

STAGES = ("2-1", "3-2", "4-2")
# Places between the augment's average and the average augment's (negative is better).
TIER_CUTS = (("S", -0.30), ("A", -0.10), ("B", 0.10), ("C", 0.30))  # past the last cut: D
TIER_MEANING = {
    "S": "a third of a place better than the average augment, or more",
    "A": "a tenth to a third of a place better than the average augment",
    "B": "about as good as the average augment (within a tenth of a place)",
    "C": "a tenth to a third of a place worse than the average augment",
    "D": "a third of a place worse than the average augment, or more",
}
PRIOR_GAMES = 50.0  # a small sample is pulled toward the average augment
MIN_GAMES = 30  # fewer games: listed apart, without a tier


def load_augment_stats(path: Path) -> dict | None:
    """The saved augment stats, or ``None`` when there are none or the file is unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("augments"), list):
        return None
    return data


def save_augment_stats(path: Path, data: dict) -> None:
    """Write the stats in one move, so the page never reads half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(temp, path)


def measured_source(stats: dict | None) -> dict | None:
    """AutoTFT's own augment numbers, when Riot's games list the augments (sets before 13)."""
    rows = (stats or {}).get("augments") or []
    if not rows:
        return None
    return {
        "source": "AutoTFT",
        "fetched_at": stats.get("generated_at"),
        "rank": (stats.get("elo") or {}).get("label"),
        "games": stats.get("boards"),
        "augments": rows,
    }


def tier_of(delta: float) -> str:
    """S to D from the places between an augment and the average augment."""
    for tier, cut in TIER_CUTS:
        if delta <= cut:
            return tier
    return "D"


def _numbers(row: dict, stage: str | None) -> dict | None:
    """The row's numbers (at ``stage`` when given), or ``None`` without a usable average place."""
    numbers = row if stage is None else (row.get("by_stage") or {}).get(stage)
    if not isinstance(numbers, dict):
        return None
    avg = numbers.get("avg_placement")
    if isinstance(avg, bool) or not isinstance(avg, (int, float)) or not 1.0 <= avg <= 8.0:
        return None
    return numbers


def _games(numbers: dict) -> int | None:
    games = numbers.get("games")
    if isinstance(games, bool) or not isinstance(games, (int, float)) or games <= 0:
        return None
    return int(games)


def _rate(numbers: dict, key: str) -> float | None:
    value = numbers.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0.0 <= value <= 1.0:
        return None
    return float(value)


def _baseline(found: list[tuple[float, int | None]]) -> float:
    """The average augment's place: weighted by games when every augment has a count."""
    if not found:
        return AVERAGE_PLACEMENT
    if all(games for _, games in found):
        total = sum(games for _, games in found)
        return sum(avg * games for avg, games in found) / total
    return sum(avg for avg, _ in found) / len(found)


def _bare_entry(row: dict) -> dict:
    """An augment the game data does not know: what the source says about it."""
    name = str(row.get("name") or row.get("id"))
    return {
        "id": str(row.get("id") or name_key(name)),
        "name": name,
        "local_name": None,
        "icon": row.get("icon"),
        "description": row.get("description"),
        "local_description": None,
        "search": fold(name),
    }


def augment_tier_list(source: dict | None, entries: Iterable[dict], stage: str | None = None) -> dict:
    """The augments of ``source`` by tier, best first (``entries`` are the augment guide's: names
    in both languages, icons, texts); then those with too few games, and the game data's
    augments that the source has no numbers for."""
    entries = list(entries)
    by_id = {e["id"]: e for e in entries}
    by_name: dict[str, dict] = {}
    for entry in entries:
        for name in (entry["name"], entry.get("local_name")):
            if name:
                by_name.setdefault(name_key(name), entry)
    rows = [r for r in (source or {}).get("augments") or [] if isinstance(r, dict)]
    stage = stage if stage in STAGES else None

    found: list[tuple[dict, dict]] = []
    seen: set[str] = set()
    for row in rows:
        numbers = _numbers(row, stage)
        if numbers is None or not (row.get("id") or row.get("name")):
            continue
        entry = by_id.get(row.get("id")) or by_name.get(name_key(row.get("name"))) or _bare_entry(row)
        if entry["id"] in seen:  # listed twice: the first one counts
            continue
        seen.add(entry["id"])
        found.append((entry, numbers))

    baseline = _baseline([(float(n["avg_placement"]), _games(n)) for _, n in found])
    tiers: dict[str, list[dict]] = {t: [] for t in TIER_ORDER}
    few: list[dict] = []
    for entry, numbers in found:
        avg, games = float(numbers["avg_placement"]), _games(numbers)
        score = shrunk_mean(avg * games, games, baseline, PRIOR_GAMES) if games else avg
        rated = {
            **entry,
            "avg_placement": avg,
            "delta": score - baseline,
            "games": games,
            "top4_rate": _rate(numbers, "top4_rate"),
            "win_rate": _rate(numbers, "win_rate"),
            "tier": None,
        }
        if games is not None and games < MIN_GAMES:
            few.append(rated)
            continue
        rated["tier"] = tier_of(rated["delta"])
        tiers[rated["tier"]].append(rated)
    for group in tiers.values():  # in a tier, by the average place shown
        group.sort(key=lambda r: (r["avg_placement"], r["delta"], fold(r["name"])))
    few.sort(key=lambda r: fold(r["name"]))
    unseen = sorted((e for e in entries if e["id"] not in seen), key=lambda e: fold(e["name"]))
    rated = sum(len(group) for group in tiers.values())
    return {
        "tiers": tiers,
        "few": few,
        "unseen": unseen,
        "rated": rated,
        "measured": rated + len(few),
        "baseline": baseline,
        "stage": stage,
        "stages": [s for s in STAGES if any(_numbers(r, s) for r in rows)],
        "localized": any(e.get("local_name") for e in entries),
    }
