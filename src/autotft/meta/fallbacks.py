"""Plan B: the two comps to move to when a comp does not come together.

One keeps its items, the other its champions. Items cannot be taken back once built, so the
first one is a comp whose units want the same items, the carry's above all. The second one ends
on the champions of the first comp's boards. A better average place decides between two comps
that keep as much.

Both are read from the tier list and are the same in every game: something to know before
playing the comp, not advice on a game in progress.
"""

from __future__ import annotations

from collections.abc import Sequence

KEY_UNITS = 3  # the units whose items count, the carry first
CARRY_ITEM = 1.0  # points for an item of the carry that the other comp uses
OTHER_ITEM = 0.25  # for a tank's or a second carry's: many comps use the same ones
CHAMPION = 1.0  # for a champion of the comp's boards that the other comp ends on
PLACE = 3.0  # and for one place better on average
ALSO_BUILT = 0.15  # an item the other carry holds in this share of its games suits it too
MIN_ITEMS, MIN_CHAMPIONS = 2, 2  # less than that keeps nothing worth a detour


def _held(comp: dict) -> list[tuple[dict, dict]]:
    """``(item, its unit)`` for the usual items of the comp, the carry's first."""
    carry = (comp.get("carry") or {}).get("id")
    units = sorted((comp.get("key_units") or [])[:KEY_UNITS], key=lambda u: u["id"] != carry)
    return [(item, unit) for unit in units for item in (unit.get("items") or [])[:3]]


def _wanted(comp: dict) -> dict[str, dict]:
    """``item id -> the unit it goes on``, in this comp."""
    wanted: dict[str, dict] = {}
    for item, unit in _held(comp):
        wanted.setdefault(item["id"], unit)
    carry = comp.get("carry") or {}
    for item in carry.get("items") or []:
        if item.get("frequency", 0) >= ALSO_BUILT:
            wanted.setdefault(item["id"], carry)
    return wanted


def _final_board(comp: dict) -> dict[str, dict]:
    board = set(comp.get("final_board") or [])
    return {u["id"]: u for u in comp.get("units") or [] if u["id"] in board}


def _on_the_way(comp: dict) -> set[str]:
    """The champions of the comp's boards, from level 4 to the last one."""
    levels = (comp.get("early_boards") or {}).get("levels") or []
    return set(_final_board(comp)) | {u["id"] for level in levels for u in level["units"]}


def kept(comp: dict, other: dict) -> dict:
    """What a player of ``comp`` keeps by moving to ``other``: its items, the units that take them
    there (``holders``, the ones with the carry's items first) and the champions."""
    carry, wanted, items = (comp.get("carry") or {}).get("id"), _wanted(other), []
    for item, unit in _held(comp):
        if item["id"] in wanted and item["id"] not in {i["item"]["id"] for i in items}:
            items.append({"item": item, "unit": wanted[item["id"]], "from_carry": unit["id"] == carry})
    holders: dict[str, dict] = {}
    for i in items:
        holders.setdefault(i["unit"]["id"], {"unit": i["unit"], "items": []})["items"].append(i["item"])
    mine = _on_the_way(comp)
    champions = [u for api, u in _final_board(other).items() if api in mine]
    champions.sort(key=lambda u: (u.get("cost") or 0, u["name"]))
    return {"comp": other, "items": items, "holders": list(holders.values()), "champions": champions}


def fallbacks(comp: dict, comps: Sequence[dict]) -> list[dict]:
    """Up to two comps to move to from ``comp``: ``keeps`` says whether each was picked for the
    ``items`` or for the ``champions`` it keeps."""
    rows = [kept(comp, other) for other in comps if other["id"] != comp["id"]]
    place = {id(row): -PLACE * (row["comp"].get("avg_placement") or 8.0) for row in rows}
    by_items = {
        id(row): sum(CARRY_ITEM if i["from_carry"] else OTHER_ITEM for i in row["items"]) + place[id(row)]
        for row in rows
        if len(row["items"]) >= MIN_ITEMS and any(i["from_carry"] for i in row["items"])
    }
    by_champions = {
        id(row): CHAMPION * len(row["champions"]) + place[id(row)] for row in rows if len(row["champions"]) >= MIN_CHAMPIONS
    }
    named = {id(row): row for row in rows}
    pairs = [(x, y) for x in by_items for y in by_champions if x != y]
    if pairs:  # two comps, each the best at what it keeps as far as the other allows
        items, champions = max(pairs, key=lambda p: by_items[p[0]] + by_champions[p[1]])
        return [{**named[items], "keeps": "items"}, {**named[champions], "keeps": "champions"}]
    if by_items:
        return [{**named[max(by_items, key=by_items.get)], "keeps": "items"}]
    if by_champions:
        return [{**named[max(by_champions, key=by_champions.get)], "keeps": "champions"}]
    return []
