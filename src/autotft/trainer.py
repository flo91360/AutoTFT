"""The opening trainer: made-up 2-1 openings, the comp you would head for, and why.

An opening is five champions, four components and three augments, as a player may have them at
2-1. AutoTFT makes them up from the shop odds and the patch's comps, never from a game: you train
between games. You pick a direction among four comps, then see the three that fit best. A missed
opening comes back the next day, then 3 and 7 days later.

After a real, finished game, its sheet also takes the opening you had: the same reading then says
which comps it led to, next to the one you played.

How well an opening fits a comp is read from the tier list: the usual items its components
already make, the champions of the comp's first boards, an augment for its traits or its plan, and
the comp's average place. Riot's data only has final boards, so nobody can measure what an
opening is worth: it is a rule of thumb, and an opening is only asked when one comp stands out.
"""

from __future__ import annotations

import itertools
import random
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from autotft.files import load_own, save_own
from autotft.gamedata.models import GameData
from autotft.gamedata.unlocks import unlocks_for
from autotft.meta.augments import CATEGORY_BY_KEY, FIT_SHARE, augment_guide, guide_entries
from autotft.meta.openers import ROLES, roles_in
from autotft.meta.stats import AVERAGE_PLACEMENT

CHAMPIONS, COMPONENTS, AUGMENTS = 5, 4, 3
STAGE = "2-1"
RARITIES = {"Silver": 0.35, "Gold": 0.45, "Prismatic": 0.2}  # the three augments offered share one

# What each thing an opening has is worth for a comp, in points.
ITEM = 1.5  # one of its usual items, that the components already make
CARRY_FIRST = 0.3  # more when it is the carry's
FIRST_BOARD = 1.0  # a champion of its level-4 board
ROLE = {"carry": 1.5, "holder": 1.5, "alternative": 1.0, "unit": 0.5}  # and what that champion does in it
TRAIT_AUGMENT, PLAN_AUGMENT = 1.0, 0.5  # an augment for a trait it plays, for the way it levels
FIRST_BOARD_LABEL = "is on its level 4 board"
PLAN_REASONS = {
    "economy": "gold, for a comp that levels up",
    "levels": "XP, for a comp that goes to level 9",
    "rolls": "free rolls, for a reroll comp",
    "champions": "copies, for a reroll comp",
}

CLEAR = 1.0  # points between the right comp and the other choices
CLOSE = 0.5  # a comp this close to the best one is right too
CHOICES = 4
MIN_COMPS = 8  # comps with many games before the others are left out
TRIES = 40  # made-up openings tried before giving up on one question
COMES_BACK = (1, 3, 7)  # days before a missed opening is asked again, then forgotten once right


@dataclass(frozen=True)
class Opening:
    champions: tuple[str, ...] = ()
    components: tuple[str, ...] = ()
    augments: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {"champions": list(self.champions), "components": list(self.components), "augments": list(self.augments)}


@dataclass(frozen=True)
class Fit:
    """How an opening fits a comp: the points, and what they come from."""

    comp: dict
    score: float
    items: tuple[tuple[str, dict], ...] = ()  # (item, the unit that holds it)
    champions: tuple[tuple[str, str | None], ...] = ()  # (champion, its role; None: first board only)
    augment: tuple[str, str] | None = None  # (augment, the trait or the plan it helps)


@dataclass
class _Needs:
    """What a comp wants from an opening."""

    comp: dict
    items: list[tuple[str, dict]] = field(default_factory=list)
    first_board: set[str] = field(default_factory=set)
    traits: dict[str, str] = field(default_factory=dict)
    style: str | None = None


class Trainer:
    """Reads the comps of a tier list once, then makes up openings and marks the answers."""

    def __init__(self, comps: Sequence[dict], gamedata: GameData, augment_data: dict | None = None):
        self.gamedata = gamedata
        self.recipes = {
            api: Counter(item.components)
            for api, item in gamedata.items.items()
            if item.kind == "completed" and len(item.components) == 2
        }
        used = Counter(c for recipe in self.recipes.values() for c in recipe)
        # The eight components of the carousel: a Spatula or a Pan makes few items, and is rarely one of the first.
        self.components = sorted((c for c in used if used[c] > max(used.values(), default=0) / 2), key=self._name)
        locked = unlocks_for(gamedata.set_number)
        self.shop = {
            cost: sorted(c.api_name for c in gamedata.champions.values() if c.cost == cost and c.traits and c.api_name not in locked)
            for cost in (1, 2)
        }
        guide = {e["id"]: e for e in guide_entries(augment_guide(gamedata))} if gamedata.augments else {}
        self.guide = guide
        self.offered: dict[str, list[str]] = {}
        for augment in (augment_data or {}).get("augments", []):
            if STAGE in (augment.get("rounds") or ()) and augment.get("rarity") in RARITIES and augment.get("id") in guide:
                self.offered.setdefault(augment["rarity"], []).append(augment["id"])
        self.offered = {rarity: sorted(ids) for rarity, ids in self.offered.items() if len(ids) >= AUGMENTS}
        solid = [c for c in comps if not c.get("low_sample")]
        self.needs = [self._needs(c) for c in (solid if len(solid) >= MIN_COMPS else comps)]
        self.rarity = {a["id"]: a.get("rarity") for a in (augment_data or {}).get("augments", []) if a.get("id")}

    def _name(self, api: str) -> str:
        return self.gamedata.item_name(api)

    def _needs(self, comp: dict) -> _Needs:
        needs = _Needs(comp, style=(comp.get("plan") or {}).get("style"))
        for unit in (comp.get("key_units") or [])[:2]:
            for item in (unit.get("items") or [])[:3]:
                if item["id"] in self.recipes and item["id"] not in {i for i, _ in needs.items}:
                    needs.items.append((item["id"], unit))
        levels = (comp.get("early_boards") or {}).get("levels") or []
        needs.first_board = {u["id"] for u in levels[0]["units"]} if levels else set()
        needs.traits = {t["id"]: t["name"] for t in comp.get("traits", []) if t.get("frequency", 0) >= FIT_SHARE}
        return needs

    # -- how an opening fits a comp ----------------------------------------------------------
    def _items(self, needs: _Needs, have: Counter) -> tuple[float, tuple[tuple[str, dict], ...]]:
        """The best one or two of the comp's usual items that the components make together."""
        carry = (needs.comp.get("carry") or {}).get("id")

        def worth(entry: tuple[str, dict]) -> float:
            return ITEM + (CARRY_FIRST if entry[1].get("id") == carry else 0)

        ready = [entry for entry in needs.items if self.recipes[entry[0]] <= have]
        best: tuple[float, tuple[tuple[str, dict], ...]] = (0.0, ())
        for size in (1, 2):
            for made in itertools.combinations(ready, size):
                if sum((self.recipes[i] for i, _ in made), Counter()) <= have:
                    points = sum(worth(entry) for entry in made)
                    if points > best[0]:
                        best = (points, made)
        return best

    def _augment(self, needs: _Needs, augments: Iterable[str]) -> tuple[float, tuple[str, str] | None]:
        best: tuple[float, tuple[str, str] | None] = (0.0, None)
        for api in augments:
            entry = self.guide.get(api) or {}
            category = CATEGORY_BY_KEY.get(entry.get("kind"))
            if entry.get("trait") in needs.traits:
                found = (TRAIT_AUGMENT, (api, needs.traits[entry["trait"]]))
            elif category and needs.style in category.styles:
                found = (PLAN_AUGMENT, (api, PLAN_REASONS.get(category.key, category.title)))
            else:
                continue
            if found[0] > best[0]:
                best = found
        return best

    def fit(self, needs: _Needs, opening: Opening) -> Fit:
        item_points, items = self._items(needs, Counter(opening.components))
        champions, champion_points = [], 0.0
        for champion in opening.champions:
            role = roles_in(needs.comp, champion)
            if champion in needs.first_board or role:
                champions.append((champion, role))
                champion_points += (FIRST_BOARD if champion in needs.first_board else 0) + ROLE.get(role, 0)
        augment_points, augment = self._augment(needs, opening.augments)
        strength = AVERAGE_PLACEMENT - needs.comp["avg_placement"]
        champions.sort(key=lambda c: (-ROLE.get(c[1], 0), c[0]))
        return Fit(needs.comp, round(item_points + champion_points + augment_points + strength, 3), items, tuple(champions), augment)

    def ranking(self, opening: Opening) -> list[Fit]:
        """Every comp of the tier list, the best fit first."""
        fits = [self.fit(needs, opening) for needs in self.needs]
        return sorted(fits, key=lambda f: (-f.score, f.comp["avg_placement"], f.comp["id"]))

    # -- for the pages ---------------------------------------------------------------------------
    def _champion(self, api: str) -> dict:
        champion = self.gamedata.champions[api]
        return {"id": api, "name": champion.name, "cost": champion.cost, "icon": champion.icon}

    def _item(self, api: str) -> dict:
        item = self.gamedata.items[api]
        return {"id": api, "name": item.name, "kind": item.kind, "icon": item.icon}

    def describe(self, opening: Opening) -> dict:
        """An opening with names and pictures."""
        return {
            "champions": [self._champion(c) for c in opening.champions],
            "components": [self._item(c) for c in opening.components],
            "augments": [{**(self.guide.get(a) or {"id": a, "name": a}), "rarity": self.rarity.get(a)} for a in opening.augments],
        }

    def explain(self, fit: Fit) -> dict:
        """Why an opening fits a comp, in names and pictures."""
        augment = None
        if fit.augment:
            entry = self.guide[fit.augment[0]]
            augment = {**entry, "for_trait": bool(entry.get("trait")), "why": fit.augment[1]}
        return {
            "comp": fit.comp,
            "items": [
                {"item": self._item(api), "parts": [self._item(c) for c in self.recipes[api].elements()], "unit": unit}
                for api, unit in fit.items
            ],
            "champions": [
                {**self._champion(api), "role": role or "first", "label": ROLES[role][1] if role else FIRST_BOARD_LABEL}
                for api, role in fit.champions
            ],
            "augment": augment,
        }

    # -- making up an opening ------------------------------------------------------------------
    def _draw(self, rng: random.Random, target: _Needs) -> Opening:
        """An opening that leans towards one comp, as when a player buys what goes together."""
        cheap = {*self.shop[1], *self.shop[2]}
        plan = sorted(c for c in target.first_board if c in cheap)
        champions = rng.sample(plan, min(2, len(plan)))
        while len(champions) < CHAMPIONS:
            pick = rng.choice(self.shop[1] if rng.random() < 0.75 or not self.shop[2] else self.shop[2])  # the odds at level 3
            if pick not in champions:
                champions.append(pick)
        components: list[str] = []
        wanted = [item for item, _ in target.items if set(self.recipes[item]) <= set(self.components)]
        if wanted:
            components += self.recipes[rng.choice(wanted)].elements()
        while len(components) < COMPONENTS:
            components.append(rng.choice(self.components))
        rarities = [r for r in RARITIES if r in self.offered]
        augments: list[str] = []
        if rarities:
            offered = self.offered[rng.choices(rarities, [RARITIES[r] for r in rarities])[0]]
            fitting = [a for a in offered if self._augment(target, [a])[1]]
            augments = rng.sample(fitting, 1) if fitting and rng.random() < 0.6 else []
            augments += rng.sample([a for a in offered if a not in augments], AUGMENTS - len(augments))
        for group in (champions, components, augments):
            rng.shuffle(group)
        cost = {c: self.gamedata.champions[c].cost for c in champions}
        return Opening(tuple(sorted(champions, key=cost.get)), tuple(components), tuple(augments))

    def question(self, number: int) -> dict | None:
        """The opening of this number, with four comps to choose from: always the same one for the
        same tier list. ``None`` when nothing can be asked."""
        if len(self.needs) < CHOICES or len(self.shop[1]) < CHAMPIONS or len(self.components) < 2:
            return None
        # Every comp takes its turn before one comes back.
        turn, place = divmod(number, len(self.needs))
        order = sorted(self.needs, key=lambda n: n.comp["id"])
        random.Random(f"turn:{turn}").shuffle(order)
        rng = random.Random(f"opening:{number}")
        for _ in range(TRIES):
            opening = self._draw(rng, order[place])
            choices = self.choices(opening, rng)
            if choices:
                return {"number": number, "opening": opening, "choices": choices}
        return None

    def choices(self, opening: Opening, rng: random.Random) -> list[str] | None:
        """The best comp and three that clearly fit less: the closest two and the strongest comp
        left, so that neither a champion in common nor a good tier is enough. ``None`` when no
        comp stands out."""
        ranking = self.ranking(opening)
        best, others = ranking[0], [f for f in ranking[1:] if ranking[0].score - f.score >= CLEAR]
        if len(others) < CHOICES - 1 or not (best.items or best.champions):
            return None
        wrong = others[: CHOICES - 2]
        wrong.append(min(others[CHOICES - 2 :], key=lambda f: f.comp["avg_placement"]))
        ids = [f.comp["id"] for f in (best, *wrong)]
        rng.shuffle(ids)
        return ids

    def usable(self, opening: Opening, choices: Collection[str]) -> bool:
        """Whether a saved question still has one clear answer with the tier list of today."""
        known = (
            all(c in self.gamedata.champions for c in opening.champions)
            and all(c in self.gamedata.items for c in opening.components)
            and all(a in self.guide for a in opening.augments)
        )
        if not known:
            return False
        ranking = self.ranking(opening)
        return set(choices) <= {f.comp["id"] for f in ranking} and sum(is_right(ranking, c) for c in choices) == 1


def is_right(ranking: Sequence[Fit], comp_id: str) -> bool:
    """The best comp, or one as good."""
    score = next((f.score for f in ranking if f.comp["id"] == comp_id), None)
    return score is not None and ranking[0].score - score <= CLOSE


# -- your answers, in openings.json -------------------------------------------------------------
def opening_of(saved: dict | None) -> Opening:
    """An opening read back from a file."""
    saved = saved or {}
    return Opening(*(tuple(str(x) for x in saved.get(key) or ()) for key in ("champions", "components", "augments")))


def load_answers(path: Path) -> dict:
    return {"next": 0, "asked": 0, "right": 0, "again": [], "open": None, "last": None, **(load_own(path) or {})}


def due_again(answers: dict, today: date | None = None) -> list[dict]:
    """The missed openings to ask today, the oldest first."""
    today = (today or date.today()).isoformat()
    return sorted((o for o in answers["again"] if o["due"] <= today), key=lambda o: o["due"])


def current_question(path: Path, trainer: Trainer, today: date | None = None) -> dict | None:
    """The opening to answer now: the one already on the page, else a missed one that is due, else a
    new one. It is saved before it shows, so an update of the tier list never changes it halfway."""
    answers = load_answers(path)
    if (opened := answers["open"]) and trainer.usable(opening_of(opened["opening"]), opened["choices"]):
        return opened
    answers["open"] = None
    for missed in due_again(answers, today):
        if trainer.usable(opening_of(missed["opening"]), missed["choices"]):
            answers["open"] = {"opening": missed["opening"], "choices": missed["choices"], "again": True}
            break
        answers["again"].remove(missed)  # the patch changed its answer
    else:
        for number in range(answers["next"], answers["next"] + TRIES):
            if question := trainer.question(number):
                answers["next"] = number + 1
                answers["open"] = {"opening": question["opening"].to_dict(), "choices": question["choices"], "again": False}
                break
    save_own(path, answers)
    return answers["open"]


def answer(path: Path, trainer: Trainer, given: str, today: date | None = None) -> dict | None:
    """Mark the opening on the page. A missed one comes back 1, 3 and 7 days later; one that is
    right the first time does not."""
    today = today or date.today()
    answers = load_answers(path)
    opened = answers["open"]
    if not opened or given not in opened["choices"]:
        return None
    right = is_right(trainer.ranking(opening_of(opened["opening"])), given)
    answers["asked"] += 1
    answers["right"] += right
    missed = next((o for o in answers["again"] if o["opening"] == opened["opening"]), None)
    if not right and missed is None:
        missed = {"opening": opened["opening"], "choices": opened["choices"]}
        answers["again"].append(missed)
    if missed is not None:
        missed["box"] = missed.get("box", 0) + 1 if right else 0
        if missed["box"] < len(COMES_BACK):
            missed["due"] = (today + timedelta(days=COMES_BACK[missed["box"]])).isoformat()
        else:
            answers["again"].remove(missed)
    answers["last"] = {**opened, "given": given, "right": right}
    answers["open"] = None
    save_own(path, answers)
    return answers["last"]
