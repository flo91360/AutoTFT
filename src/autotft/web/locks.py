"""Unlock reminders: which champions a comp or an early board needs that start the game locked.

The pages mark each locked champion with a padlock and its quest, and a comp sheet opens on
an "ATTENTION" reminder listing the champions to unlock. The table of quests lives in
``autotft.gamedata.unlocks``; it is read when a page is built, so a corrected quest shows
without waiting for the next statistics update.
"""

from __future__ import annotations

from collections.abc import Iterable

from autotft.gamedata.unlocks import unlock_info, unlocks_for

ROLE_ORDER = {"carry": 0, "early": 1, "board": 2}


def mark(set_number: int | None, champions: Iterable[dict | None]) -> None:
    """Adds ``unlock`` (the quest) to each locked champion of ``champions``."""
    for champion in champions:
        if not isinstance(champion, dict):
            continue
        info = unlock_info(set_number, champion.get("id"))
        if info:
            champion["unlock"] = info
        else:
            champion.pop("unlock", None)


def _entry(unit: dict, role: str) -> dict:
    return {k: unit.get(k) for k in ("id", "name", "cost", "icon", "unlock")} | {"role": role}


def comp_unlocks(comp: dict) -> list[dict]:
    """The comp's locked champions to unlock: its carry, the cheap unit that holds the carry's
    items early, and the rest of its final board; the carry first, then by cost."""
    carry = comp.get("carry") or {}
    holder = comp.get("early_holder") or {}
    board = set(comp.get("final_board") or [])
    found: dict[str, dict] = {}
    if carry.get("unlock"):
        found[carry["id"]] = _entry(carry, "carry")
    if holder.get("unlock") and not holder.get("self") and holder.get("id") not in found:
        found[holder["id"]] = _entry(holder, "early")
    for unit in comp.get("units", []):
        if unit.get("unlock") and unit["id"] in board and unit["id"] not in found:
            found[unit["id"]] = _entry(unit, "board")
    return sorted(found.values(), key=lambda u: (ROLE_ORDER[u["role"]], u.get("cost") or 0, u.get("name") or ""))


def mark_unlocks(stats: dict | None) -> dict | None:
    """Marks the locked champions everywhere the pages show champions, and lists on each comp
    (``unlocks``) and each early board (``unlocks``) the champions to unlock."""
    if not stats:
        return stats
    set_number = stats.get("set_number")
    if not unlocks_for(set_number):
        return stats
    comps = stats.get("comps", [])
    for comp in comps:
        holder = comp.get("early_holder") or {}
        mark(set_number, [comp.get("carry"), holder, *holder.get("alternatives", [])])
        mark(set_number, [*comp.get("units", []), *comp.get("key_units", []), *comp.get("item_holders", [])])
        comp["unlocks"] = comp_unlocks(comp)
        boards = comp.get("early_boards") or {}
        for level in boards.get("levels", []):
            mark(set_number, level.get("units", []))
        for group in boards.get("items", []):
            mark(set_number, group.get("early", []))
    to_unlock = {c["id"]: [u["name"] for u in c["unlocks"]] for c in comps}

    early = stats.get("early") or {}
    for group in early.get("boards", []):
        for board in [*group.get("cheap", []), *group.get("with_three", [])]:
            units = board.get("units", [])
            mark(set_number, units)
            for unit in units:
                mark(set_number, unit.get("or", []))
            board["unlocks"] = [_entry(u, "board") for u in units if u.get("unlock")]
            for lead in board.get("leads_to", []):
                lead["unlocks"] = to_unlock.get(lead.get("id"), [])
    mark(set_number, early.get("hubs", []))
    for champion in early.get("champions", []):
        mark(set_number, [champion, *champion.get("partners", [])])
    for hero in stats.get("heroes") or []:
        mark(set_number, [hero.get("champion"), *hero.get("units", [])])
    return stats
