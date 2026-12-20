"""Who holds the main carry's items before the carry shows up.

Slamming the carry's items early on a cheap unit wins rounds in stages 2 and 3, as long as
that unit can use them: same kind of items (magic or attack), and ideally the same
synergies so it stays useful. Riot's data only has final boards, so the choice combines:

- what each champion holds when it does hold items, across every finished game of the
  patch: a cheap unit seen with the same components as the carry suits its items, one seen
  with tank items does not;
- the synergies it shares with the carry and with the comp;
- how often it stays on the comp's final board.

A champion without item data is judged on its synergies alone. This is a static reference
prepared before the game, like the rest of the comp sheet.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from autotft.gamedata.models import GameData
from autotft.gamedata.unlocks import unlocks_for
from autotft.meta.boards import Board
from autotft.meta.comps import is_capstone, playable_units

# Components by the kind of champion they suit. Their api names have not changed between sets.
COMPONENT_GROUPS = {
    "NeedlesslyLargeRod": "magic",
    "TearOfTheGoddess": "magic",
    "BFSword": "attack",
    "RecurveBow": "attack",
    "SparringGloves": "attack",
    "ChainVest": "tank",
    "NegatronCloak": "tank",
    "GiantsBelt": "tank",
}
GROUP_LABEL = {"magic": "magic damage", "attack": "attack damage", "tank": "tank"}


@dataclass(frozen=True)
class HolderOptions:
    confidence_games: float = 10.0  # item games for half confidence in a champion's item profile
    fit_center: float = 0.5  # item similarity above this helps, below it hurts
    fit_weight: float = 2.0
    shared_carry_trait: float = 0.4
    shared_comp_trait: float = 0.15
    presence_weight: float = 0.5
    three_cost_penalty: float = 0.3
    min_comp_frequency: float = 0.5  # comp traits counted: active in this share of boards


def _group(component: str) -> str | None:
    for key, group in COMPONENT_GROUPS.items():
        if component.endswith(key):
            return group
    return None


def _components(items: Sequence[str], gamedata: GameData) -> Counter[str]:
    """Components of the completed items in ``items`` (components held as-is count too)."""
    out: Counter[str] = Counter()
    for item in items:
        kind = gamedata.item_kind(item)
        if kind == "component":
            out[item] += 1
        elif kind in ("completed", "radiant", "artifact"):
            out.update(gamedata.components_of(item))
    return Counter({c: n for c, n in out.items() if _group(c)})


@dataclass(frozen=True)
class ItemProfile:
    components: Counter[str]
    games: int  # boards where the champion held at least one completed item


def item_profiles(boards: Sequence[Board], gamedata: GameData | None) -> dict[str, ItemProfile]:
    """Components each champion holds across every board, when it holds items at all."""
    if gamedata is None:
        return {}
    totals: dict[str, Counter[str]] = defaultdict(Counter)
    games: Counter[str] = Counter()
    for board in boards:
        for unit in playable_units(board, gamedata):
            held = _components(unit.items, gamedata)
            if held:
                totals[unit.character_id].update(held)
                games[unit.character_id] += 1
    return {api: ItemProfile(totals[api], games[api]) for api in totals}


def _cosine(a: Mapping[str, float], b: Mapping[str, float]) -> float:
    dot = sum(v * b.get(k, 0.0) for k, v in a.items())
    na = math.sqrt(sum(v * v for v in a.values()))
    nb = math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def item_fit(
    profile: ItemProfile | None, items: Sequence[str], gamedata: GameData, confidence_games: float = 10.0
) -> float:
    """How well a champion's usual items match ``items``, from 0 to 1: the components it holds
    against theirs, trusted less when it rarely holds items."""
    target = _components(items, gamedata)
    if profile is None or not target:
        return 0.0
    return _cosine(profile.components, target) * profile.games / (profile.games + confidence_games)


def damage_kind(components: Mapping[str, float]) -> str | None:
    groups: Counter[str] = Counter()
    for component, n in components.items():
        group = _group(component)
        if group:
            groups[group] += n
    if not groups:
        return None
    kind, n = groups.most_common(1)[0]
    return kind if n >= 0.5 * sum(groups.values()) else None


def early_holder(
    comp: dict,
    profiles: Mapping[str, ItemProfile],
    gamedata: GameData | None,
    options: HolderOptions = HolderOptions(),
) -> dict | None:
    """The cheap champion that should hold ``comp``'s carry items until the carry is found.

    ``comp`` is a described comp (``describe_comp``): its carry, carry items, units and traits.
    Returns ``None`` without a carry or game data, and ``{"self": True}`` for a carry cheap
    enough to hold its own items from the start.
    """
    carry = comp.get("carry")
    if not carry or gamedata is None or carry["id"] not in gamedata.champions:
        return None
    carry_cost = gamedata.champion_cost(carry["id"])
    carry_champion = gamedata.champions[carry["id"]]
    target = _components([i["id"] for i in carry.get("items", [])[:3]], gamedata)
    kind = damage_kind(target)
    base = {"carry": carry["name"], "kind": GROUP_LABEL.get(kind) if kind else None}
    if carry_cost <= 2:
        return {**base, "self": True}

    def unique(trait: str) -> bool:
        known = gamedata.traits.get(trait)
        return known is not None and known.is_unique

    carry_traits = {t for t in carry_champion.traits if not unique(t)}
    comp_traits = {t["id"] for t in comp.get("traits", []) if t.get("frequency", 0) >= options.min_comp_frequency}
    presence = {u["id"]: u.get("frequency", 0.0) for u in comp.get("units", [])}

    candidates = []
    for champion in gamedata.champions.values():
        api = champion.api_name
        if api == carry["id"] or champion.cost < 1 or is_capstone(api, gamedata):
            continue
        if champion.cost > 3 or (champion.cost == 3 and carry_cost < 4):
            continue
        shared = sorted(carry_traits.intersection(champion.traits), key=gamedata.trait_name)
        comp_shared = sorted((comp_traits - carry_traits).intersection(champion.traits), key=gamedata.trait_name)
        profile = profiles.get(api)
        fit, confidence = 0.0, 0.0
        if profile and target:
            fit = _cosine(profile.components, target)
            confidence = profile.games / (profile.games + options.confidence_games)
        score = (
            options.shared_carry_trait * len(shared)
            + options.shared_comp_trait * len(comp_shared)
            + options.presence_weight * presence.get(api, 0.0)
            + options.fit_weight * confidence * (fit - options.fit_center)
        )
        if champion.cost == 3:
            score -= options.three_cost_penalty
        candidates.append((score, champion, shared, comp_shared, profile, fit, confidence))
    # A unit with no tie to the carry or the comp is no plan: it would be sold soon after.
    candidates = [c for c in candidates if c[2] or c[3] or presence.get(c[1].api_name, 0) >= 0.3 or c[5] >= options.fit_center]
    if not candidates:
        return None
    # A champion that starts the game locked is not in the shop around stage 2, when the
    # carry's first items arrive: it holds them only when no champion of the shop can.
    locked = unlocks_for(gamedata.set_number)
    candidates.sort(key=lambda c: (c[1].api_name in locked, -c[0], c[1].cost, c[1].name))

    def describe(entry) -> dict:
        score, champion, shared, comp_shared, profile, fit, confidence = entry
        from_data = profile is not None and confidence >= 0.5 and bool(target)
        reasons = []
        if from_data and fit >= options.fit_center:
            reasons.append(f"holds the same kind of items in high-elo games ({profile.games} games with items)")
        if shared:
            reasons.append("shares " + ", ".join(gamedata.trait_name(t) for t in shared) + f" with {carry['name']}")
        if comp_shared:
            reasons.append("plays " + ", ".join(gamedata.trait_name(t) for t in comp_shared) + " for the comp")
        if presence.get(champion.api_name, 0.0) >= 0.3:
            reasons.append(f"stays on {round(presence[champion.api_name] * 100)}% of the final boards")
        return {
            "id": champion.api_name,
            "name": champion.name,
            "cost": champion.cost,
            "icon": champion.icon,
            "shared_traits": [gamedata.trait_name(t) for t in shared + comp_shared],
            "item_fit": round(fit, 3) if profile else None,
            "item_games": profile.games if profile else 0,
            "from_data": from_data,
            "reasons": reasons,
        }

    best = describe(candidates[0])
    best["alternatives"] = [
        {k: v for k, v in describe(c).items() if k in ("id", "name", "cost", "icon")} for c in candidates[1:3]
    ]
    return {**base, "self": False, **best}
