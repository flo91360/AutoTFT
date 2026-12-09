"""From early units to final comps: which comps an opening of cheap champions leads to.

The player ticks champions (1 and 2-costs at 2 stars, a 3-cost from a box or an orb) and
gets the comps where one of them holds the carry items early, is the carry, or stays on the
final board, each with its tier. It is a lookup in the same static tier list, by champion.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from autotft.meta.stats import TIER_ORDER

# Role of a picked champion in a comp, best first, with its weight in the ranking.
ROLES = {
    "holder": (3.0, "holds the carry items early"),
    "carry": (3.0, "is the carry"),
    "alternative": (2.0, "can hold the carry items early"),
    "unit": (1.0, "stays on the final board"),
}
MIN_UNIT_FREQUENCY = 0.3


def roles_in(comp: dict, champion: str) -> str | None:
    """The best role ``champion`` plays in ``comp``, or ``None``."""
    holder = comp.get("early_holder") or {}
    carry = comp.get("carry") or {}
    if carry.get("id") == champion:
        return "carry"
    if not holder.get("self") and holder.get("id") == champion:
        return "holder"
    if any(a.get("id") == champion for a in holder.get("alternatives") or []):
        return "alternative"
    if any(u["id"] == champion and u.get("frequency", 0) >= MIN_UNIT_FREQUENCY for u in comp.get("units", [])):
        return "unit"
    return None


def comps_for_picks(comps: Sequence[dict], picks: Iterable[str]) -> list[dict]:
    """Comps reached from ``picks``, best match first, then best tier and placement.

    Each row: ``{"comp": comp, "score": float, "matches": [{"id", "name", "role", "label"}]}``.
    """
    picks = list(dict.fromkeys(picks))
    rows = []
    for comp in comps:
        matches = []
        for champion in picks:
            role = roles_in(comp, champion)
            if role:
                name = next((u["name"] for u in comp.get("units", []) if u["id"] == champion), None)
                if name is None:
                    holder = comp.get("early_holder") or {}
                    name = holder.get("name") if holder.get("id") == champion else None
                    name = name or next(
                        (a["name"] for a in holder.get("alternatives") or [] if a.get("id") == champion), champion
                    )
                matches.append({"id": champion, "name": name, "role": role, "label": ROLES[role][1]})
        if matches:
            matches.sort(key=lambda m: -ROLES[m["role"]][0])
            rows.append({"comp": comp, "score": sum(ROLES[m["role"]][0] for m in matches), "matches": matches})
    tier_rank = {t: i for i, t in enumerate(TIER_ORDER)}
    rows.sort(
        key=lambda r: (
            -r["score"],
            tier_rank.get(r["comp"].get("tier"), len(TIER_ORDER)),
            r["comp"].get("avg_placement", 8.0) + r["comp"].get("margin", 0.0),
        )
    )
    return rows


def pickable(comps: Sequence[dict], gamedata=None) -> dict[int, list[dict]]:
    """Champions to tick, by cost (1, 2 and 3): from the game data, else from the comps."""
    found: dict[str, dict] = {}
    if gamedata is not None:
        for champion in gamedata.champions.values():
            if champion.cost in (1, 2, 3) and champion.traits:
                found[champion.api_name] = {
                    "id": champion.api_name, "name": champion.name, "cost": champion.cost, "icon": champion.icon
                }
    if not found:
        for comp in comps:
            for unit in comp.get("units", []):
                if unit.get("cost") in (1, 2, 3):
                    found.setdefault(unit["id"], {k: unit.get(k) for k in ("id", "name", "cost", "icon")})
    by_cost: dict[int, list[dict]] = {1: [], 2: [], 3: []}
    for champion in sorted(found.values(), key=lambda c: c["name"]):
        by_cost[champion["cost"]].append(champion)
    return by_cost
