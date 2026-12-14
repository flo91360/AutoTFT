"""Two pages to read before a session (static references, never about a game in progress).

* Revision sheet (C5): your trusted comps on one printable page, with their final board, carry
  build, early item holder, components to keep and level plan.
* Patch review (C6): what the new patch changed, from the previous patch's games: the comps that
  rose or fell, and what that means for the comps you play.
"""

from __future__ import annotations

from collections.abc import Sequence

SHEET_COMPS = 4
MOVE = 0.25  # a change in average place worth a line in the patch review


def trusted_comps(stats: dict, me: dict | None) -> list[dict]:
    """Up to SHEET_COMPS comps: the ones you master or play well, this week's plan, then the meta's
    'learn first' list."""
    by_id = {c["id"]: c for c in stats.get("comps") or []}
    chosen: list[str] = []
    mine = sorted(
        (c for c in (me or {}).get("by_comp") or [] if c.get("mastery") in ("mastered", "solid") and c["id"] in by_id),
        key=lambda c: (c["my_avg"], -c["games"]),
    )
    plan = [c["id"] for c in ((me or {}).get("week_plan") or {}).get("comps") or []]
    for comp_id in [c["id"] for c in mine] + plan + list(stats.get("learn_first") or []):
        if comp_id in by_id and comp_id not in chosen:
            chosen.append(comp_id)
        if len(chosen) == SHEET_COMPS:
            break
    reasons = {c["id"]: "you play it well" for c in mine} | {c: "this week's plan" for c in plan}
    return [{**by_id[c], "why": reasons.get(c, "learn first")} for c in chosen]


def patch_review(stats: dict, me: dict | None) -> dict | None:
    """Comps that rose or fell since the previous patch, and your comps among them."""
    comps = [c for c in stats.get("comps") or [] if (c.get("trend") or {}).get("patch")]
    if not comps:
        return None
    rows = []
    for comp in comps:
        before = comp["trend"]["patch"]
        change = before.get("place_change")
        rows.append(
            {
                "id": comp["id"], "name": comp["name"], "tier": comp["tier"],
                "avg_placement": comp["avg_placement"], "before": before.get("avg_placement"),
                "play_rate": comp["play_rate"], "play_before": before.get("play_rate"),
                "change": change, "new": before.get("avg_placement") is None,
            }
        )
    rising = sorted((r for r in rows if r["change"] is not None and r["change"] <= -MOVE), key=lambda r: r["change"])
    falling = sorted((r for r in rows if r["change"] is not None and r["change"] >= MOVE), key=lambda r: -r["change"])
    new = [r for r in rows if r["new"]]
    yours = {c["id"] for c in (me or {}).get("by_comp") or [] if c.get("games", 0) >= 2}
    return {
        "previous": stats.get("patch_info", {}).get("previous"),
        "rising": rising[:8],
        "falling": falling[:8],
        "new": new[:8],
        "yours": [r for r in rows if r["id"] in yours and r["change"] is not None and abs(r["change"]) >= MOVE],
    }


def comp_ids(rows: Sequence[dict]) -> list[str]:
    return [r["id"] for r in rows]
