"""Trait boosts read from final boards: emblems held, and traits counted above their units.

Riot's match data has not listed the augments players take since Set 13. Some of them still
leave a trace on the final board:

* an emblem on a unit (Set 19's Crowns and Circlets give one, as do emblem augments):
  the unit carries a trait it does not have;
* a trait counted above the champions that carry it, with no emblem to explain it: a Heart
  or another augment that adds to a trait.

A few traits count more than their champions on almost every board (a set mechanic, such
as Set 19's Collab or K/DA): their surplus says nothing about augments, so it is left out.
All of this reads finished games only.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board, TraitState

MECHANIC_SHARE = 0.5  # surplus on this share of the boards with the trait: a set mechanic
MECHANIC_MIN_BOARDS = 20
MIN_BOOST_GAMES = 8


def _fold(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


def emblem_traits(gamedata: GameData) -> dict[str, str]:
    """Emblem item -> the trait it gives, by api name (``DA_Mosher19_Emblem``) or by name
    ("Prodigy Emblem" for an item whose api name says nothing)."""
    by_name = {_fold(t.name): api for api, t in gamedata.traits.items() if t.name}
    out: dict[str, str] = {}
    for api, item in gamedata.items.items():
        if gamedata.item_kind(api) != "emblem":
            continue
        stem = api[: -len("_Emblem")] if api.endswith("_Emblem") else None
        if stem and stem in gamedata.traits:
            out[api] = stem
            continue
        name = (item.name or "").removesuffix(" Emblem")
        if _fold(name) in by_name:
            out[api] = by_name[_fold(name)]
    return out


def board_boosts(board: Board, gamedata: GameData, emblems: dict[str, str]) -> dict[str, str | None] | None:
    """Each trait of the board: ``"emblem"``, ``"extra"`` (counted above its champions without
    an emblem) or ``None``. ``None`` for the whole board when a champion's traits are unknown."""
    carriers: Counter[str] = Counter()
    held: Counter[str] = Counter()
    units: dict[str, set[str]] = {}
    for unit in board.units:  # a trait counts each champion once, whatever its copies
        units.setdefault(unit.character_id, set()).update(unit.items)
    for champion, items in units.items():
        traits = gamedata.champion_traits(champion)
        if not traits:
            return None
        carriers.update(traits)
        held.update({emblems[i] for i in items if i in emblems and emblems[i] not in traits})
    return {
        t.name: "emblem" if held[t.name] else ("extra" if t.num_units > carriers[t.name] else None)
        for t in board.traits
        if t.num_units > 0
    }


def trait_boost(board: Board, state: TraitState, gamedata: GameData, emblems: dict[str, str]) -> str | None:
    """The boost of one trait of the board (see ``board_boosts``)."""
    return (board_boosts(board, gamedata, emblems) or {}).get(state.name)


def mechanic_traits(boards: Iterable[Board], gamedata: GameData | None) -> frozenset[str]:
    """Traits counted above their champions on most boards: a set rule, not an augment."""
    if gamedata is None:
        return frozenset()
    emblems = emblem_traits(gamedata)
    seen: Counter[str] = Counter()
    extra: Counter[str] = Counter()
    for board in boards:
        boosts = board_boosts(board, gamedata, emblems)
        for name, boost in (boosts or {}).items():
            seen[name] += 1
            extra[name] += boost == "extra"
    return frozenset(
        name for name, n in seen.items() if n >= MECHANIC_MIN_BOARDS and extra[name] / n >= MECHANIC_SHARE
    )


def boost_split(
    boards: Sequence[Board], trait: str, gamedata: GameData | None, mechanics: frozenset[str] = frozenset()
) -> dict[str, list[int]]:
    """Placements of the boards where the trait is active, by boost: emblem, extra, none."""
    out: dict[str, list[int]] = defaultdict(list)
    if gamedata is None:
        return out
    emblems = emblem_traits(gamedata)
    for board in boards:
        state = next((t for t in board.traits if t.name == trait), None)
        if state is None or not state.active:
            continue
        boosts = board_boosts(board, gamedata, emblems)
        if boosts is None:
            continue
        boost = boosts.get(trait)
        if boost == "extra" and trait in mechanics:
            boost = None
        out[boost or "none"].append(board.placement)
    return out


def trait_boosts(boards: Sequence[Board], gamedata: GameData | None, mechanics: frozenset[str], place_versus, prior_n: float) -> list[dict]:
    """For every trait, how boards with an emblem or an extra count do against the boards
    where the trait is active without one. Best gap first."""
    if gamedata is None:
        return []
    names = {api: t.name for api, t in gamedata.traits.items()}
    rows = []
    for trait in sorted({t.name for b in boards for t in b.active_traits if "Unique" not in t.name}):
        split = boost_split(boards, trait, gamedata, mechanics)
        plain = split.get("none", [])
        if len(plain) < MIN_BOOST_GAMES:
            continue
        base = sum(plain) / len(plain)
        for kind in ("emblem", "extra"):
            placements = split.get(kind, [])
            if len(placements) >= MIN_BOOST_GAMES:
                rows.append(
                    {
                        "trait": trait,
                        "name": names.get(trait) or trait,
                        "kind": kind,
                        "games": len(placements),
                        "share": round(len(placements) / (len(placements) + len(plain)), 4),
                        "plain_avg": round(base, 3),
                        **place_versus(placements, base, prior_n),
                    }
                )
    rows.sort(key=lambda r: (r["delta"], -r["games"]))
    return rows
