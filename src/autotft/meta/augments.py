"""Augments guide: every augment of the set, what it gives and the tier list comps it goes in.

Riot's match data stopped listing the augments players take in Set 13, so their win rates
cannot be measured from it; the hero augments are the exception (``autotft.meta.heroes``).
This guide is a static reference, like the items guide: Data Dragon's augment texts, sorted
by what they give, with the comps of finished games that play the trait or the champions an
augment gives. Nothing here looks at a game in progress.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from autotft.gamedata.models import Augment, GameData
from autotft.meta.heroes import hero_champion
from autotft.meta.stats import TIER_ORDER

FIT_SHARE = 0.5  # a comp plays a trait, or a champion, when this share of its boards has it
COMPS_SHOWN = 3
METATFT_URL = "https://www.metatft.com/augments"

LANGUAGES = {
    "cs": "Czech", "de": "German", "el": "Greek", "es": "Spanish", "fr": "French", "hu": "Hungarian",
    "id": "Indonesian", "it": "Italian", "ja": "Japanese", "ko": "Korean", "pl": "Polish", "pt": "Portuguese",
    "ro": "Romanian", "ru": "Russian", "th": "Thai", "tr": "Turkish", "vi": "Vietnamese", "zh": "Chinese",
}


@dataclass(frozen=True)
class Category:
    key: str
    title: str
    hint: str
    styles: tuple[str, ...] = ()  # plan styles of the comps it pays most in
    comps_label: str = ""


# Augments that are not tied to a trait, by what they mostly give. Order breaks ties.
CATEGORIES = (
    Category(
        "economy", "Economy", "Gold now or over time. It pays most in comps that level up: fast 9 and level 8 roll-down comps.",
        ("fast9", "standard"), "Best comps that level up",
    ),
    Category(
        "levels", "Levels", "XP to reach level 8 or 9 sooner, where the 4- and 5-cost carries show up.",
        ("fast9",), "Best fast 9 comps",
    ),
    Category(
        "rolls", "Rerolls", "Free shop rolls: reroll comps find their 3-stars sooner, the others roll deeper at level 8.",
        ("reroll",), "Best reroll comps",
    ),
    Category(
        "champions", "Champions", "Champions, copies and duplicators. Copies help reroll comps reach 3 stars.",
        ("reroll",), "Best reroll comps",
    ),
    Category("items", "Items", "Components, completed items and artifacts: good in any comp. Give them to the carry, or to the unit that holds its items early."),
    Category("emblems", "Emblems", "An emblem adds a trait to the champion holding it: use it to reach your comp's next trait level."),
    Category("combat", "Combat", "Stats and effects for your board, good in any comp. Read the condition: front row, back row, pairs..."),
    Category("augments", "More augments", "A better or an extra augment later: a bet on what comes next."),
    Category("other", "Other", "Quests, dice and special rules."),
)
CATEGORY_BY_KEY = {c.key: c for c in CATEGORIES}

_GAIN = r"\b(?:gain|gains|get|choose|open)\b[^.]{0,45}?"
_NOT_COMBAT = re.compile(r"\b(?:player|tactician)\s+(?:health|damage)\b|\btactician loses \d+ health\b", re.IGNORECASE)
# Sentence ends, but not inside "B.F. Sword" or "Dr. Mundo".
_SENTENCE_END = re.compile(r"(?<=[a-z0-9)][.!?])(?<!\bDr\.)\s+")
# First names that would match ordinary words: "Miss Fortune" is never just "Miss".
_NOT_ALIASES = {"Baron", "Miss", "Twisted"}
# Trait augments: DA_19_KDACrown, DA_Augment19_Manager_ManagementTrack, DA_IonicSpark19_OurHeartsAligned.
_TRAIT_IN_ID = (
    re.compile(r"^(?:DA|TFT)_?\d+_(?P<core>[A-Za-z]+?)(?:Circlet|Crown|PrismaticTour(?:Plus)?)$"),
    re.compile(r"^(?:DA|TFT\d*)_Augment\d*_(?P<core>[A-Za-z]+)_"),
    re.compile(r"^DA_(?P<core>[A-Za-z]+)\d+_"),
)
_TRAIT_API = re.compile(r"^(?:DA_|TFT\d+_)(?P<core>[A-Za-z]+?)\d*$")
_ORDER_IN_TRAIT = ("Circlet", "Crown", "PrismaticTour", "PrismaticTourPlus")


def fold(text: str) -> str:
    """Lower case without accents, for searches typed without them: ``Diadème`` -> ``diademe``."""
    text = unicodedata.normalize("NFKD", text.replace("’", "'").replace("‘", "'"))
    return "".join(ch for ch in text if not unicodedata.combining(ch)).lower()


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", fold(text))


def _squash(text: str) -> str:
    """Apostrophes out, so ``Tacticians Crown`` (item list) matches ``Tactician's Crown`` (text)."""
    return re.sub(r"['’‘]", "", text)


def _tier_rank(comp: dict) -> tuple[int, float]:
    tier = comp.get("tier")
    return (TIER_ORDER.index(tier) if tier in TIER_ORDER else len(TIER_ORDER), comp.get("avg_placement") or 8.0)


def _comp_ref(comp: dict, extra: str | None = None) -> dict:
    ref = {"id": comp["id"], "name": comp["name"], "tier": comp.get("tier"), "avg_placement": comp.get("avg_placement")}
    if extra:
        ref["extra"] = extra
    return ref


class _Reader:
    """Reads, from an augment's api name and text, the trait it is for, the champions it gives
    and what it mostly gives."""

    def __init__(self, gamedata: GameData):
        self.gamedata = gamedata
        self.traits: dict[str, str] = {}
        for trait in gamedata.traits.values():
            keys = [_key(trait.name)]
            if found := _TRAIT_API.match(trait.api_name):
                keys.append(_key(found.group("core")))
            for key in keys:
                self.traits.setdefault(key, trait.api_name)
        group_traits = [t for t in gamedata.traits.values() if "Unique" not in t.api_name and len(t.name) > 2]
        names = sorted({t.name for t in group_traits}, key=len, reverse=True)
        self.trait_by_name = {t.name: t.api_name for t in group_traits}
        self.trait_text = (
            re.compile(
                rf"\b({'|'.join(map(re.escape, names))})\s+(?:emblem|champions?|allies|prismatic quest)\b"
                rf"|\b\d+\s+({'|'.join(map(re.escape, names))})\s+active\b"
            )
            if names
            else None
        )
        champions: dict[str, list[str]] = {}
        for champion in gamedata.champions.values():
            champions.setdefault(champion.name, []).append(champion.api_name)
        for champion in gamedata.champions.values():  # "a 2-star Renata" is Renata Glasc
            first = champion.name.split(" ")[0]
            if first != champion.name and first.isalpha() and len(first) > 3 and first not in _NOT_ALIASES:
                if first not in champions:
                    champions[first] = [champion.api_name]
        self.champion_ids = {name: sorted(ids) for name, ids in champions.items()}
        names = sorted(champions, key=len, reverse=True)
        self.champion_text = (
            re.compile(rf"(?<![\w'])({'|'.join(map(re.escape, names))})(?![\w'])") if names else None
        )
        item_names = {
            _squash(i.name)
            for i in gamedata.items.values()
            if i.kind in ("component", "completed", "artifact", "radiant") and len(i.name) > 3
        }
        item_words = "|".join(re.escape(n) for n in sorted(item_names, key=len, reverse=True))
        items = r"items?|components?|anvils?|artifacts?|radiant|reforgers?|removers?|chests?|bf swords?"
        if item_words:
            items += "|" + item_words
        items = rf"(?:{items})s?"  # "4 Giant's Belts"
        self.patterns = {
            "economy": re.compile(r"\b\d+ gold\b(?! of\b)|\bgold\b(?! augment| of\b)|\binterest\b", re.IGNORECASE),
            "levels": re.compile(r"\bxp\b|\bmax team size\b", re.IGNORECASE),
            "rolls": re.compile(r"\brerolls?\b|\brerolled\b|\bshop refresh(?:es)?\b", re.IGNORECASE),
            "champions": re.compile(
                _GAIN + r"(?P<kw>\bchampions?\b)|\b[1-5]-cost\b|\b[23]-star\b|\bduplicators?\b|\bcop(?:y|ies)\b"
                r"|\bgold of (?:random )?champions\b",
                re.IGNORECASE,
            ),
            "items": re.compile(_GAIN + rf"(?P<kw>\b(?:{items})\b)", re.IGNORECASE),
            "emblems": re.compile(r"\bemblems?\b", re.IGNORECASE),
            "combat": re.compile(
                r"\bhealth\b|\barmor\b|\bmagic resist\b|\battack speed\b|\battack damage\b|\bability power\b"
                r"|\bdamage amp\b|\bdurability\b|\bomnivamp\b|\bshields?\b|\bcritical strike\b|\bmana\b"
                r"|\bheal(?:s|ed|ing)?\b|\bdamage\b|\bstun\b|\bcaptivate\b|\bprecision\b",
                re.IGNORECASE,
            ),
            "augments": re.compile(r"\baugments?\b", re.IGNORECASE),
        }

    def trait(self, augment: Augment) -> str | None:
        for trait in augment.associated_traits:
            if trait in self.gamedata.traits:
                return trait
        for pattern in _TRAIT_IN_ID:
            if (found := pattern.match(augment.api_name)) and (trait := self.traits.get(_key(found.group("core")))):
                return trait
        if self.trait_text and augment.description and (found := self.trait_text.search(augment.description)):
            return self.trait_by_name.get(found.group(1) or found.group(2))
        return None

    def champions(self, augment: Augment) -> list[str]:
        """Champions named in the sentences that give something: "Gain a Varus, an Olaf, and a Camille."."""
        if not self.champion_text or not augment.description:
            return []
        found: list[str] = []
        for sentence in _SENTENCE_END.split(augment.description):
            if not re.search(r"\b(?:gain|get)\b", sentence, re.IGNORECASE):
                continue
            for name in self.champion_text.findall(sentence):
                api = self.champion_ids[name][0]
                if api not in found:
                    found.append(api)
        return found

    def category(self, augment: Augment) -> str:
        """The first thing the text gives: "Gain 22 gold. Your max interest..." is Economy."""
        text = _NOT_COMBAT.sub(" ", _squash(augment.description or ""))
        best: tuple[int, int, str] | None = None
        for order, (key, pattern) in enumerate(self.patterns.items()):
            found = pattern.search(text)
            if not found:
                continue
            start = found.start("kw") if "kw" in found.groupdict() and found.group("kw") else found.start()
            if best is None or (start, order) < best[:2]:
                best = (start, order, key)
        return best[2] if best else "other"


def _champion_ref(api: str, gamedata: GameData) -> dict:
    champion = gamedata.champions[api]
    return {"id": api, "name": champion.name, "cost": champion.cost, "icon": champion.icon}


def _entry(augment: Augment, kind: str, gamedata: GameData, trait: str | None, champions: list[str]) -> dict:
    local_name = augment.local_name if augment.local_name and fold(augment.local_name) != fold(augment.name) else None
    trait_name = gamedata.trait_name(trait) if trait else None
    words = [augment.name, local_name or "", trait_name or "", CATEGORY_BY_KEY[kind].title if kind in CATEGORY_BY_KEY else kind]
    words += [gamedata.champion_name(c) for c in champions]
    return {
        "id": augment.api_name,
        "name": augment.name,
        "local_name": local_name,
        "icon": augment.icon,
        "description": augment.description,
        "local_description": augment.local_description,
        "kind": kind,
        "trait": trait,
        "champions": [_champion_ref(c, gamedata) for c in champions],
        "search": fold(" ".join(w for w in words if w)),
    }


def _trait_order(api_name: str) -> int:
    for index, marker in enumerate(_ORDER_IN_TRAIT):
        if api_name.endswith(marker):
            return index
    return len(_ORDER_IN_TRAIT)


def _plays(comp: dict, trait: str) -> dict | None:
    """The comp's entry for this trait when most of its boards have it active."""
    for entry in comp.get("traits", []):
        if entry.get("id") == trait and entry.get("frequency", 0) >= FIT_SHARE:
            return entry
    main = comp.get("main_trait") or {}
    return main if main.get("id") == trait else None


def _fields(comp: dict, champions: Iterable[str]) -> bool:
    wanted = set(champions)
    return any(u.get("id") in wanted and u.get("frequency", 0) >= FIT_SHARE for u in comp.get("units", []))


def augment_guide(gamedata: GameData, comps: Sequence[dict] = ()) -> dict:
    """Every augment, sorted: trait augments by trait (with the comps that play it), hero
    augments, then the others by what they give (with the comps whose plan they suit)."""
    reader = _Reader(gamedata)
    ranked = sorted(comps, key=_tier_rank)
    by_trait: dict[str, list[dict]] = {}
    heroes: list[dict] = []
    by_category: dict[str, list[dict]] = {c.key: [] for c in CATEGORIES}
    for augment in gamedata.augments.values():
        champions = reader.champions(augment)
        if hero_champion(augment, gamedata):
            heroes.append(_entry(augment, "hero", gamedata, None, champions))
        elif trait := reader.trait(augment):
            by_trait.setdefault(trait, []).append(_entry(augment, "trait", gamedata, trait, champions))
        else:
            category = reader.category(augment)
            by_category[category].append(_entry(augment, category, gamedata, None, champions))

    traits = []
    for trait, entries in by_trait.items():
        entries.sort(key=lambda e: (_trait_order(e["id"]), e["name"]))
        name = gamedata.trait_name(trait)
        playing = [(c, _plays(c, trait)) for c in ranked]
        fits = [_comp_ref(c, f"{t['units']} {name}" if t.get("units") else None) for c, t in playing if t]
        label = f"Comps that play {name}"
        given = sorted({c["name"] for e in entries for c in e["champions"]})
        if not fits and given:  # nobody plays the trait: the comps with the champions these augments give
            ids = {c["id"] for e in entries for c in e["champions"]}
            fits = [_comp_ref(c) for c in ranked if _fields(c, ids)]
            label = "Comps with " + ", ".join(given)
        if not fits:
            label = f"No tier list comp plays {name}"
        icon = gamedata.traits[trait].icon if trait in gamedata.traits else None
        traits.append(
            {
                "id": trait,
                "name": name,
                "icon": icon,
                "label": label,
                "comps": fits[:COMPS_SHOWN],
                "more": max(0, len(fits) - COMPS_SHOWN),
                "augments": entries,
            }
        )
    best = {t["id"]: _tier_rank(t["comps"][0]) if t["comps"] else (len(TIER_ORDER) + 1, 8.0) for t in traits}
    traits.sort(key=lambda t: (best[t["id"]], t["name"]))

    categories = []
    for category in CATEGORIES:
        entries = sorted(by_category[category.key], key=lambda e: (fold(e["name"]), e["id"]))
        if not entries:
            continue
        fits = [_comp_ref(c) for c in ranked if (c.get("plan") or {}).get("style") in category.styles]
        categories.append(
            {
                "key": category.key,
                "title": category.title,
                "hint": category.hint,
                "comps_label": category.comps_label,
                "comps": fits[:COMPS_SHOWN],
                "more": max(0, len(fits) - COMPS_SHOWN),
                "augments": entries,
            }
        )
    heroes.sort(key=lambda e: fold(e["name"]))
    return {
        "traits": traits,
        "heroes": heroes,
        "categories": categories,
        "count": len(gamedata.augments),
        "localized": any(a.local_name for a in gamedata.augments.values()),
    }


def comp_augments(guide: dict, comp: dict) -> dict:
    """For a comp sheet: the trait augments of the traits it plays, and the kinds of augments
    its plan likes."""
    groups = {t["id"]: t for t in guide.get("traits", [])}
    seen: list[str] = []
    main = (comp.get("main_trait") or {}).get("id")
    for trait in [main, *(t.get("id") for t in comp.get("traits", []) if t.get("frequency", 0) >= FIT_SHARE)]:
        if trait and trait in groups and trait not in seen:
            seen.append(trait)
    usual = {t.get("id"): t.get("units") for t in comp.get("traits", [])}
    traits = [{**groups[t], "units": usual.get(t)} for t in seen]
    style = (comp.get("plan") or {}).get("style")
    categories = [{"key": c.key, "title": c.title} for c in CATEGORIES if style in c.styles]
    return {"traits": traits, "categories": categories}


def language_name(locale: str | None) -> str | None:
    """``fr_fr`` -> ``French``; ``None`` for English or an unknown code."""
    if not locale:
        return None
    code = locale.lower().split("_")[0]
    return None if code == "en" else LANGUAGES.get(code, locale)
