"""Static game data for one TFT set: champions, traits, items and augments."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from dataclasses import asdict, dataclass, field
from functools import cached_property
from pathlib import Path

ITEM_KINDS = ("component", "completed", "emblem", "radiant", "artifact", "other")
# The defensive components, by the end of their api names (the same in every set).
TANK_COMPONENTS = ("ChainVest", "NegatronCloak", "GiantsBelt")


def prettify_api_name(api_name: str) -> str:
    """Readable fallback for an unknown api name: ``TFT_Item_InfinityEdge`` -> ``Infinity Edge``."""
    name = re.sub(r"^TFT\d*[A-Za-z]?_", "", api_name)
    name = re.sub(r"^(Item|Augment|Trait)_", "", name)
    name = name.replace("_", " ")
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name)
    return re.sub(r"\s+", " ", name).strip() or api_name


@dataclass(frozen=True)
class Trait:
    api_name: str
    name: str
    breakpoints: tuple[int, ...] = ()
    icon: str | None = None
    local_name: str | None = None  # name in the game client's language, when it is not English

    @property
    def is_unique(self) -> bool:
        """Single-champion traits (one breakpoint at 1) say little about a comp."""
        return self.breakpoints in ((), (1,))


@dataclass(frozen=True)
class Champion:
    api_name: str
    name: str
    cost: int
    traits: tuple[str, ...] = ()
    icon: str | None = None
    planner_code: int | None = None
    local_name: str | None = None


@dataclass(frozen=True)
class Item:
    api_name: str
    name: str
    kind: str = "other"
    components: tuple[str, ...] = ()
    icon: str | None = None
    local_name: str | None = None


@dataclass(frozen=True)
class Augment:
    api_name: str
    name: str
    icon: str | None = None
    associated_traits: tuple[str, ...] = ()
    description: str | None = None  # Data Dragon's text, e.g. what a hero augment does to its champion
    # Name and text in the game client's language (``AUTOTFT_GAME_LOCALE``), when it is not English.
    local_name: str | None = None
    local_description: str | None = None


@dataclass
class GameData:
    set_number: int
    set_mutator: str
    set_name: str
    source: str = ""
    champions: dict[str, Champion] = field(default_factory=dict)
    traits: dict[str, Trait] = field(default_factory=dict)
    items: dict[str, Item] = field(default_factory=dict)
    augments: dict[str, Augment] = field(default_factory=dict)
    # Hash of the published content (not icons, not inferred data): a change means a new patch.
    fingerprint: str = ""
    # TFT patch number when the source gives one, e.g. "19.2".
    version_label: str | None = None

    def compute_fingerprint(self, extra: object = None) -> str:
        """Hash names, costs, traits, recipes and the augment list; icons and URLs are left out."""
        payload = {
            "set": self.set_number,
            "champions": sorted([c.api_name, c.name, c.cost, sorted(c.traits)] for c in self.champions.values()),
            "traits": sorted([t.api_name, t.name, list(t.breakpoints)] for t in self.traits.values()),
            "items": sorted([i.api_name, i.name, i.kind, list(i.components)] for i in self.items.values()),
            "augments": sorted([a.api_name, a.name] for a in self.augments.values()),
            "extra": extra,
        }
        text = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
        return hashlib.sha1(text.encode("utf-8")).hexdigest()

    # -- lookups -------------------------------------------------------------
    def is_playable(self, api_name: str) -> bool:
        return api_name in self.champions

    def champion_name(self, api_name: str) -> str:
        champion = self.champions.get(api_name)
        return champion.name if champion else prettify_api_name(api_name)

    def champion_traits(self, api_name: str) -> tuple[str, ...]:
        champion = self.champions.get(api_name)
        return champion.traits if champion else ()

    def champion_cost(self, api_name: str) -> int:
        champion = self.champions.get(api_name)
        return champion.cost if champion else 0

    def trait_name(self, api_name: str) -> str:
        trait = self.traits.get(api_name)
        return trait.name if trait else prettify_api_name(api_name)

    def item_name(self, api_name: str) -> str:
        item = self.items.get(api_name)
        return item.name if item else prettify_api_name(api_name)

    def augment_name(self, api_name: str) -> str:
        augment = self.augments.get(api_name)
        return augment.name if augment else prettify_api_name(api_name)

    def local_names(self) -> dict[str, str]:
        """English name -> name in the game client's language, for champions, traits and items
        whose names differ. Stats keep English names (comp ids come from them); pages show these."""
        names: dict[str, str] = {}
        for group in (self.traits, self.items, self.champions):  # a champion wins a shared name
            for entry in group.values():
                if entry.local_name and entry.local_name != entry.name:
                    names[entry.name] = entry.local_name
        return names

    def item_kind(self, api_name: str) -> str:
        item = self.items.get(api_name)
        return item.kind if item else "other"

    def components_of(self, api_name: str) -> tuple[str, ...]:
        item = self.items.get(api_name)
        return item.components if item else ()

    @cached_property
    def tank_items(self) -> frozenset[str]:
        """The items made mostly of defensive components (Warmog's Armor, not Titan's Resolve) and
        their radiant versions. An artifact has no components to tell."""
        plain = {
            item.name: api
            for api, item in self.items.items()
            if sum(part.endswith(TANK_COMPONENTS) for part in item.components) * 2 > len(item.components)
        }
        radiant = {
            api
            for api, item in self.items.items()
            if item.kind == "radiant" and item.name.removeprefix("Radiant ") in plain
        }
        return frozenset(plain.values()) | radiant

    def is_tank_item(self, api_name: str) -> bool:
        return api_name in self.tank_items

    # -- persistence ---------------------------------------------------------
    def to_dict(self) -> dict:
        return {
            "set_number": self.set_number,
            "set_mutator": self.set_mutator,
            "set_name": self.set_name,
            "source": self.source,
            "fingerprint": self.fingerprint,
            "version_label": self.version_label,
            "champions": [asdict(c) for c in self.champions.values()],
            "traits": [asdict(t) for t in self.traits.values()],
            "items": [asdict(i) for i in self.items.values()],
            "augments": [asdict(a) for a in self.augments.values()],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "GameData":
        def tupled(record: dict, *keys: str) -> dict:
            return {k: tuple(v) if k in keys and v is not None else v for k, v in record.items()}

        return cls(
            set_number=int(data["set_number"]),
            set_mutator=data["set_mutator"],
            set_name=data.get("set_name", ""),
            source=data.get("source", ""),
            fingerprint=data.get("fingerprint", ""),
            version_label=data.get("version_label"),
            champions={c["api_name"]: Champion(**tupled(c, "traits")) for c in data.get("champions", [])},
            traits={t["api_name"]: Trait(**tupled(t, "breakpoints")) for t in data.get("traits", [])},
            items={i["api_name"]: Item(**tupled(i, "components")) for i in data.get("items", [])},
            augments={
                a["api_name"]: Augment(**tupled(a, "associated_traits")) for a in data.get("augments", [])
            },
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        # One temporary file per writer: the updater and the start-up step may save at the same time.
        tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    @classmethod
    def load(cls, path: Path) -> "GameData":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
