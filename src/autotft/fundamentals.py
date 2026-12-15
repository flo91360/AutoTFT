"""The fundamentals page: economy and levels, a static reference beside the comps.

Interest is a rule of the game (1 gold per 10 banked at the end of a round, up to 5). The
levels by stage are measured, not copied from a guide: the level of the players who went out
at each stage, in the coach's rank, from finished games. The level plans come from the comps.
"""

from __future__ import annotations

from collections import defaultdict

from autotft.favorites import STYLES, comp_style

INTEREST = [(gold, min(gold // 10, 5)) for gold in range(0, 60, 10)]


def stage_of(last_round: int) -> int:
    """Stage of a round counted from 1: stage 1 has 4 rounds, the next stages 7 each."""
    return 1 if last_round <= 4 else (last_round - 5) // 7 + 2


def levels_by_stage(round_baseline: dict | None, min_boards: int = 5) -> list[dict]:
    """Average level and board value of the players who went out in each stage."""
    stages: dict[int, list[tuple[int, float, float]]] = defaultdict(list)
    for key, row in (round_baseline or {}).items():
        try:
            stage = stage_of(int(key))
        except (TypeError, ValueError):
            continue
        if row.get("boards") and row.get("level") is not None:
            stages[stage].append((row["boards"], row["level"], row.get("value") or 0.0))
    out = []
    for stage, rows in sorted(stages.items()):
        boards = sum(n for n, _, _ in rows)
        if boards < min_boards:
            continue
        out.append({
            "stage": stage,
            "boards": boards,
            "level": round(sum(n * lvl for n, lvl, _ in rows) / boards, 1),
            "value": round(sum(n * v for n, _, v in rows) / boards),
        })
    return out


def level_plans(comps: list[dict]) -> list[dict]:
    """Each leveling style with what it means and the comps that play it, best first."""
    plans = []
    for key, label in STYLES.items():
        members = [c for c in comps if not c.get("variant_of") and comp_style(c) == key]
        detail = next((c["plan"]["detail"] for c in members if (c.get("plan") or {}).get("detail")), None)
        plans.append({"key": key, "label": label, "comps": members[:6], "count": len(members), "detail": detail})
    return plans
