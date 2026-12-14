"""TFT static data from Riot's Data Dragon, used when CommunityDragon lags behind.

Data Dragon publishes the live set's champions (name, cost), trait names, items and
augments on the TFT patch schedule, but not which champion has which trait, trait
breakpoints, item recipes or Team Planner indexes. Recipes are borrowed from the
CommunityDragon item list when it has the same item; champion traits and trait
breakpoints are filled in later from match boards (see ``autotft.meta.infer``).
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from dataclasses import replace

import httpx

from autotft.gamedata.models import Augment, Champion, GameData, Item, Trait

log = logging.getLogger(__name__)

DDRAGON_BASE = "https://ddragon.leagueoflegends.com"
FILES = ("tft-champion", "tft-trait", "tft-item", "tft-augments")
_SET_IN_ID = re.compile(r"(?:^|_|[A-Za-z])(\d{1,2})(?=_|$)")
_CONSUMABLE = re.compile(r"Consumable|QuestItem|UniqueItem|DangerousItem|Prayer|Encore|CHANGEME|Portal")


def data_url(version: str, name: str, locale: str = "en_US") -> str:
    return f"{DDRAGON_BASE}/cdn/{version}/data/{locale}/{name}.json"


def image_url(version: str, group: str, filename: str | None) -> str | None:
    return f"{DDRAGON_BASE}/cdn/{version}/img/{group}/{filename}" if filename else None


def tft_patch_label(version: str, set_number: int) -> str | None:
    """``"19.2.1"`` -> ``"19.2"`` when Data Dragon carries the TFT patch number (Riot announced it
    for the TFT Unreal pipeline); ``None`` for a League version such as ``"16.23.1"``."""
    match = re.match(rf"^{set_number}\.(\d+)", version or "")
    return f"{set_number}.{match.group(1)}" if match else None


def set_number_from_ids(api_names: list[str]) -> int | None:
    """The set number that most api names carry, e.g. ``DA_Mel19`` / ``TFT19_Ahri`` -> 19."""
    counts: Counter[int] = Counter()
    for api_name in api_names:
        match = re.match(r"^TFT(\d+)_", api_name) or _SET_IN_ID.search(api_name)
        if match:
            counts[int(match.group(1))] += 1
    return counts.most_common(1)[0][0] if counts else None


def _ddragon_locale(locale: str) -> str:
    """``en_us`` (CommunityDragon) -> ``en_US`` (Data Dragon)."""
    if "_" not in locale:
        return locale
    language, region = locale.split("_", 1)
    return f"{language.lower()}_{region.upper()}"


def _classify(api_name: str, composition: tuple[str, ...]) -> str:
    if "Emblem" in api_name:
        return "emblem"
    if "_Component_" in api_name:
        return "component"
    if "Radiant" in api_name:
        return "radiant"
    if "Artifact" in api_name or "Ornn" in api_name:
        return "artifact"
    if len(composition) == 2:
        return "completed"
    if _CONSUMABLE.search(api_name):
        return "other"
    return "completed"


def plain_text(text: object) -> str | None:
    """Data Dragon texts may hold markup (``<br>``, ``<b>``): keep the words only."""
    if not isinstance(text, str) or not text.strip():
        return None
    text = re.sub(r"<br\s*/?>", " ", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", text).strip() or None


def parse_ddragon(
    files: dict[str, dict], *, version: str, cdragon_items: list[dict] | None = None
) -> GameData:
    """Build game data for the set Data Dragon describes. Champions have no traits yet."""
    champions_raw = (files.get("tft-champion") or {}).get("data") or {}
    traits_raw = (files.get("tft-trait") or {}).get("data") or {}
    items_raw = (files.get("tft-item") or {}).get("data") or {}
    augments_raw = (files.get("tft-augments") or {}).get("data") or {}

    number = set_number_from_ids(list(champions_raw))
    if number is None:
        raise ValueError("Could not tell the set number from Data Dragon champion ids")

    champions: dict[str, Champion] = {}
    for api_name, raw in champions_raw.items():
        cost = raw.get("cost") or raw.get("tier")
        image = raw.get("image") or {}
        champions[api_name] = Champion(
            api_name=api_name,
            name=str(raw.get("name") or api_name),
            cost=int(cost) if isinstance(cost, (int, float)) else 0,
            icon=image_url(version, "tft-champion", image.get("icon") or image.get("full")),
        )

    traits = {
        api_name: Trait(
            api_name, str(raw.get("name") or api_name), (), image_url(version, "tft-trait", (raw.get("image") or {}).get("full"))
        )
        for api_name, raw in traits_raw.items()
    }

    recipes = {
        i["apiName"]: tuple(p for p in i.get("composition") or [] if isinstance(p, str))
        for i in cdragon_items or []
        if isinstance(i, dict) and i.get("apiName")
    }
    items: dict[str, Item] = {}
    for api_name, raw in items_raw.items():
        composition = recipes.get(api_name, ())
        items[api_name] = Item(
            api_name,
            str(raw.get("name") or api_name),
            _classify(api_name, composition),
            composition,
            image_url(version, "tft-item", (raw.get("image") or {}).get("full")),
        )
    # Components referenced by a recipe but missing from the list.
    for composition in [i.components for i in list(items.values())]:
        for part in composition:
            if part not in items:
                items[part] = Item(part, part, "component", (), None)

    augments = {
        api_name: Augment(
            api_name,
            str(raw.get("name") or api_name),
            image_url(version, "tft-augment", (raw.get("image") or {}).get("full")),
            description=plain_text(raw.get("description")),
        )
        for api_name, raw in augments_raw.items()
    }

    gamedata = GameData(
        set_number=number,
        set_mutator=f"TFTSet{number}",
        set_name=f"Set {number}",
        source=f"ddragon:{version}",
        champions=champions,
        traits=traits,
        items=items,
        augments=augments,
        version_label=tft_patch_label(version, number),
    )
    # Augment texts change with balance patches even when names do not.
    descriptions = {k: v.get("description") for k, v in augments_raw.items() if isinstance(v, dict)}
    gamedata.fingerprint = gamedata.compute_fingerprint(descriptions)
    return gamedata


def latest_version(client: httpx.Client) -> str:
    response = client.get(f"{DDRAGON_BASE}/api/versions.json")
    response.raise_for_status()
    return str(response.json()[0])


def fetch_ddragon_files(client: httpx.Client, locale: str = "en_us", version: str | None = None) -> tuple[str, dict]:
    version = version or latest_version(client)
    files = {}
    for name in FILES:
        response = client.get(data_url(version, name, _ddragon_locale(locale)))
        response.raise_for_status()
        files[name] = response.json()
    return version, files


def same_language(locale: str | None, other: str | None) -> bool:
    """``fr_fr`` and ``fr_FR`` are the same; an empty locale means the data's own language."""
    return not locale or not other or _ddragon_locale(locale).lower() == _ddragon_locale(other).lower()


def ddragon_version(gamedata: GameData) -> str | None:
    """The Data Dragon version the game data came from, e.g. ``16.24.1``."""
    found = re.search(r"ddragon:(\d[\w.]*)", gamedata.source or "")
    return found.group(1) if found else None


def fetch_augment_texts(client: httpx.Client, locale: str, version: str | None = None) -> dict[str, tuple[str, str | None]]:
    """Augment names and texts in another language: ``{api_name: (name, text)}``."""
    response = client.get(data_url(version or latest_version(client), "tft-augments", _ddragon_locale(locale)))
    response.raise_for_status()
    data = response.json().get("data") or {}
    return {
        api_name: (str(raw.get("name") or api_name), plain_text(raw.get("description")))
        for api_name, raw in data.items()
        if isinstance(raw, dict)
    }


def localize_augments(gamedata: GameData, texts: dict[str, tuple[str, str | None]]) -> GameData:
    """A copy whose augments carry their name and text in the game client's language."""
    augments = {
        api: replace(augment, local_name=texts[api][0], local_description=texts[api][1]) if api in texts else augment
        for api, augment in gamedata.augments.items()
    }
    return replace(gamedata, augments=augments)


def fetch_unlockables(client: httpx.Client, locale: str, version: str | None = None) -> dict | None:
    """``tft-unlockable.json``: the quests of the locked champions (since Set 19); ``None`` when
    this version has no such file."""
    response = client.get(data_url(version or latest_version(client), "tft-unlockable", _ddragon_locale(locale)))
    if response.status_code in (403, 404):
        return None
    response.raise_for_status()
    data = response.json()
    return data if isinstance(data, dict) else None


def fetch_local_names(client: httpx.Client, locale: str, version: str | None = None) -> dict[str, dict[str, str]]:
    """Champion, trait and item names in another language: ``{"tft-champion": {api_name: name}, ...}``."""
    version = version or latest_version(client)
    names: dict[str, dict[str, str]] = {}
    for file in ("tft-champion", "tft-trait", "tft-item"):
        response = client.get(data_url(version, file, _ddragon_locale(locale)))
        response.raise_for_status()
        data = response.json().get("data") or {}
        names[file] = {
            api_name: str(raw["name"]) for api_name, raw in data.items() if isinstance(raw, dict) and raw.get("name")
        }
    return names


def localize_names(gamedata: GameData, names: dict[str, dict[str, str]]) -> GameData:
    """A copy whose champions, traits and items carry their names in the game client's language."""

    def named(group: dict, file: str) -> dict:
        local = names.get(file) or {}
        return {api: replace(entry, local_name=local[api]) if api in local else entry for api, entry in group.items()}

    return replace(
        gamedata,
        champions=named(gamedata.champions, "tft-champion"),
        traits=named(gamedata.traits, "tft-trait"),
        items=named(gamedata.items, "tft-item"),
    )


def has_local_names(gamedata: GameData) -> bool:
    return any(a.local_name for a in gamedata.augments.values()) and any(
        c.local_name for c in gamedata.champions.values()
    )


def add_local_augment_texts(
    gamedata: GameData, client: httpx.Client, game_locale: str | None, data_locale: str = "en_us"
) -> GameData:
    """Augment names and texts, and champion, trait and item names, as the game client shows
    them (French by default): pages show the words of the client, and a search by the name seen
    in game finds them. On any failure the game data stays as it is."""
    if same_language(game_locale, data_locale):
        return gamedata
    version = ddragon_version(gamedata)
    if gamedata.augments:
        try:
            gamedata = localize_augments(gamedata, fetch_augment_texts(client, game_locale, version))
        except (httpx.HTTPError, ValueError, AttributeError) as exc:
            log.warning("Augment names in %s unavailable (%s); they stay in English", game_locale, exc)
    try:
        gamedata = localize_names(gamedata, fetch_local_names(client, game_locale, version))
    except (httpx.HTTPError, ValueError, AttributeError) as exc:
        log.warning("Champion and item names in %s unavailable (%s); they stay in English", game_locale, exc)
    return gamedata
