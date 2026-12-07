"""Items guide: for each item and component, the comps and carriers that use it best.

Built from the comp stats only (final boards of finished Diamond+ games), so it is the
same static reference for everyone: nothing here looks at a game in progress.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from autotft.gamedata.models import GameData
from autotft.meta.stats import TIER_ORDER

MIN_ITEM_GAMES = 15  # games of a carrier holding the item before it is listed
MIN_ITEM_SHARE = 0.2  # share of that carrier's boards holding it
BEST_PER_ITEM = 5
COMPS_PER_COMPONENT = 6


def _tier_rank(tier: str) -> int:
    return TIER_ORDER.index(tier) if tier in TIER_ORDER else len(TIER_ORDER)


def _comp_ref(comp: dict) -> dict:
    return {"id": comp["id"], "name": comp["name"], "tier": comp["tier"], "avg_placement": comp["avg_placement"]}


def _item_ref(api_name: str, gamedata: GameData | None, fallback: dict | None = None) -> dict:
    item = gamedata.items.get(api_name) if gamedata else None
    if item:
        return {"id": api_name, "name": item.name, "kind": item.kind, "icon": item.icon}
    fallback = fallback or {}
    return {"id": api_name, "name": fallback.get("name", api_name), "kind": fallback.get("kind"), "icon": fallback.get("icon")}


def _holders(comp: dict) -> list[dict]:
    """Every unit of the comp with an item table: the carry, the key units and the other holders."""
    seen: dict[str, dict] = {}
    for unit in [comp.get("carry") or {}, *comp.get("key_units", []), *comp.get("item_holders", [])]:
        if unit.get("id") and unit.get("items") and unit["id"] not in seen:
            seen[unit["id"]] = unit
    return list(seen.values())


def item_guide(stats: dict, gamedata: GameData | None) -> dict[str, list[dict]]:
    """``{"items": [...], "components": [...]}``, best comps first in each entry."""
    entries: dict[str, list[dict]] = defaultdict(list)
    seen: dict[str, dict] = {}
    for comp in stats.get("comps", []):
        for holder in _holders(comp):
            for item in holder.get("items", []):
                if item.get("kind") != "completed":
                    continue
                if item["games"] < MIN_ITEM_GAMES or item["frequency"] < MIN_ITEM_SHARE:
                    continue
                seen.setdefault(item["id"], item)
                entries[item["id"]].append(
                    {
                        "comp": _comp_ref(comp),
                        "unit": {k: holder.get(k) for k in ("id", "name", "cost", "icon")},
                        "share": item["frequency"],
                        "games": item["games"],
                        "avg_placement": item["avg_placement"],
                    }
                )

    items = []
    for item_id, rows in entries.items():
        rows.sort(key=lambda r: (_tier_rank(r["comp"]["tier"]), r["avg_placement"]))
        ref = _item_ref(item_id, gamedata, seen[item_id])
        components = gamedata.components_of(item_id) if gamedata else ()
        items.append(
            {
                **ref,
                "components": [_item_ref(c, gamedata) for c in components],
                "games": sum(r["games"] for r in rows),
                "best": rows[:BEST_PER_ITEM],
                "more": max(len(rows) - BEST_PER_ITEM, 0),
            }
        )
    items.sort(key=lambda i: -i["games"])

    # Components: which comps want them, and what the meta builds out of them.
    builds: dict[str, list[dict]] = defaultdict(list)
    for item in items:
        for component in item["components"]:
            if all(b["id"] != item["id"] for b in builds[component["id"]]):
                builds[component["id"]].append({k: item[k] for k in ("id", "name", "kind", "icon", "games")})
    wanted: dict[str, list[dict]] = defaultdict(list)
    for comp in stats.get("comps", []):
        for component in comp.get("key_components", []):
            wanted[component["id"]].append({**_comp_ref(comp), "weight": component.get("weight", 0)})
    components = []
    for component_id in sorted(set(builds) | set(wanted)):
        comps = sorted(wanted.get(component_id, []), key=lambda c: (-c["weight"], _tier_rank(c["tier"]), c["avg_placement"]))
        components.append(
            {
                **_item_ref(component_id, gamedata),
                "builds": sorted(builds.get(component_id, []), key=lambda b: -b["games"]),
                "comps": comps[:COMPS_PER_COMPONENT],
            }
        )
    components.sort(key=lambda c: -sum(b["games"] for b in c["builds"]))
    return {"items": items, "components": components}


def find_item(guide: dict[str, Any], item_id: str) -> dict | None:
    return next((i for i in guide["items"] if i["id"] == item_id), None)
