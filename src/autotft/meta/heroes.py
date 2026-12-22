"""Hero augments: the augments that turn a cheap champion into a carry.

Riot's match data does not say which augments a player took. A hero augment changes what
its champion does ("Your strongest Sett becomes an Attack Fighter..."), and these champions
only hold damage items when they carry, so the final boards where the champion holds two or
more damage items are, almost always, games where the player took the augment. Those boards
tell how the augment does, the items that go on the hero, and the board around it.

A unit holding Thief's Gloves is left out: the items listed with the gloves are random.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from autotft.gamedata.models import Augment, GameData
from autotft.meta.boards import Board, Unit
from autotft.meta.comps import core_units, match_comp
from autotft.meta.holders import _group
from autotft.meta.stats import placement_summary, tier_for
from autotft.places import PLAYERS, Places

HERO_SUFFIX = "_HeroAugment"  # Set 19: DA_Sett19_HeroAugment is Sett's (DA_Sett19)
ROLE = re.compile(r"becomes an? ((?:ranged |melee )?(?:Magic|Attack) [A-Za-z]+)")
RANDOM_ITEMS = "ThiefsGloves"


@dataclass(frozen=True)
class HeroOptions:
    min_items: int = 2  # completed items on the hero
    min_damage: float = 1.5  # one per damage item, a half per item with one tank component
    min_games: int = 10  # fewer boards: listed, without a verdict
    prior_boards: float = 80.0  # same pull toward 4.5 as the comps
    items: int = 4
    unit_share: float = 0.4  # units shown around the hero: on this share of its boards
    units: int = 7
    trait_share: float = 0.5
    comps: int = 2
    places: Places = PLAYERS


def hero_champion(augment: Augment, gamedata: GameData) -> str | None:
    """The champion a hero augment is built on, or ``None`` for any other augment."""
    if not augment.api_name.endswith(HERO_SUFFIX):
        return None
    champion = augment.api_name[: -len(HERO_SUFFIX)]
    return champion if champion in gamedata.champions else None


def damage_share(item: str, gamedata: GameData) -> float | None:
    """Damage components in a completed item: 1 for Infinity Edge, 0.5 for Sterak's Gage, 0 for
    Warmog's Armor; ``None`` for anything else (components, emblems, items without a recipe)."""
    components = gamedata.components_of(item)
    if gamedata.item_kind(item) != "completed" or not components:
        return None
    return sum(1 for c in components if _group(c) in ("magic", "attack")) / len(components)


def carries_hero(unit: Unit, gamedata: GameData, options: HeroOptions = HeroOptions()) -> bool:
    """Whether this unit holds the damage items of a carry (its hero augment's role)."""
    if any(item.endswith(RANDOM_ITEMS) for item in unit.items):
        return False
    shares = [s for s in (damage_share(i, gamedata) for i in unit.items) if s is not None]
    return len(shares) >= options.min_items and sum(shares) >= options.min_damage


def _role(augment: Augment) -> str | None:
    found = ROLE.search(augment.description or "")
    if not found:
        return None
    role = found.group(1)
    return role[0].upper() + role[1:]


def _describe(
    augment: Augment,
    champion_id: str,
    chosen: Sequence[tuple[Board, Unit]],
    gamedata: GameData,
    comps: Sequence[dict],
    total_boards: int,
    options: HeroOptions,
) -> dict:
    champion = gamedata.champions[champion_id]
    boards = [board for board, _ in chosen]
    n = len(chosen)
    summary = placement_summary(boards, total_boards, options.prior_boards, places=options.places)
    enough = n >= options.min_games

    stars = Counter(unit.stars for _, unit in chosen)
    usual_stars = max(stars.items(), key=lambda kv: (kv[1], kv[0]))[0] if stars else None
    items = Counter(
        item for _, unit in chosen for item in set(unit.items) if gamedata.item_kind(item) == "completed"
    )
    units = Counter(
        api for board in boards for api in {u.character_id for u in core_units(board, gamedata)} if api != champion_id
    )
    traits = Counter(t.name for board in boards for t in board.traits if t.tier_current > 0)
    counts: dict[str, Counter[int]] = {}
    for board in boards:
        for t in board.traits:
            if t.tier_current > 0:
                counts.setdefault(t.name, Counter())[t.num_units] += 1
    # The usual number of units of each trait: the most frequent, the higher one on a tie.
    usual = {trait: max(c.items(), key=lambda kv: (kv[1], kv[0]))[0] for trait, c in counts.items()}
    matched: Counter[str] = Counter()
    for board in boards:
        comp = match_comp(board, comps, gamedata)
        if comp is not None:
            matched[comp["id"]] += 1
    comp_by_id = {c["id"]: c for c in comps}

    def item_name(item: str) -> str:
        return gamedata.items[item].name if item in gamedata.items else item

    def item_icon(item: str) -> str | None:
        return gamedata.items[item].icon if item in gamedata.items else None

    def unit_entry(api: str, share: float) -> dict:
        unit = gamedata.champions.get(api)
        return {
            "id": api,
            "name": gamedata.champion_name(api),
            "cost": unit.cost if unit else 0,
            "icon": unit.icon if unit else None,
            "share": round(share, 2),
        }

    return {
        "id": augment.api_name,
        "name": augment.name,
        "icon": augment.icon,
        "description": augment.description,
        "role": _role(augment),
        "champion": {
            "id": champion_id,
            "name": champion.name,
            "cost": champion.cost,
            "icon": champion.icon,
            "traits": [gamedata.trait_name(t) for t in champion.traits],
        },
        **summary,
        "tier": tier_for(summary["avg_placement"], summary["margin"]) if enough else None,
        "enough": enough,
        "stars": usual_stars,
        "three_star_rate": round(stars[3] / n, 2) if n else 0.0,
        "items": [
            {"id": item, "name": item_name(item), "icon": item_icon(item), "share": round(count / n, 2)}
            for item, count in sorted(items.items(), key=lambda kv: (-kv[1], item_name(kv[0])))[: options.items]
        ],
        "units": [
            unit_entry(api, count / n)
            for api, count in sorted(
                units.items(), key=lambda kv: (-kv[1], gamedata.champion_cost(kv[0]), gamedata.champion_name(kv[0]))
            )
            if count / n >= options.unit_share
        ][: options.units],
        "traits": [
            {
                "id": trait,
                "name": gamedata.trait_name(trait),
                "count": usual[trait],
                "icon": gamedata.traits[trait].icon if trait in gamedata.traits else None,
                "share": round(count / n, 2),
            }
            for trait, count in sorted(traits.items(), key=lambda kv: (-kv[1], -usual[kv[0]], gamedata.trait_name(kv[0])))
            if count / n >= options.trait_share
        ],
        "comps": [
            {
                "id": comp_id,
                "name": comp_by_id[comp_id]["name"],
                "tier": comp_by_id[comp_id].get("tier"),
                "share": round(count / n, 2),
            }
            for comp_id, count in sorted(matched.items(), key=lambda kv: (-kv[1], comp_by_id[kv[0]]["name"]))[: options.comps]
        ],
    }


def hero_augments(
    boards: Sequence[Board],
    gamedata: GameData | None,
    comps: Sequence[dict] = (),
    options: HeroOptions = HeroOptions(),
) -> list[dict]:
    """Every hero augment of the set with the boards where its champion carries: best first,
    then the ones with too few games, most games first."""
    if gamedata is None:
        return []
    heroes = {
        augment.api_name: (augment, champion)
        for augment in gamedata.augments.values()
        if (champion := hero_champion(augment, gamedata))
    }
    if not heroes:
        return []
    by_champion = {champion: augment_id for augment_id, (_, champion) in heroes.items()}
    chosen: dict[str, list[tuple[Board, Unit]]] = {augment_id: [] for augment_id in heroes}
    for board in boards:
        for unit in board.units:
            augment_id = by_champion.get(unit.character_id)
            if augment_id is not None and carries_hero(unit, gamedata, options):
                chosen[augment_id].append((board, unit))
    described = [
        _describe(augment, champion, chosen[augment_id], gamedata, comps, len(boards), options)
        for augment_id, (augment, champion) in heroes.items()
    ]
    return sorted(described, key=lambda h: (not h["enough"], h["avg_placement"] if h["enough"] else -h["games"]))
