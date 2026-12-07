"""Download and parse TFT static data from CommunityDragon.

Two files are used:

* ``cdragon/tft/<locale>.json``: champions, traits, items and augments of every set.
* ``tftchampions-teamplanner.json``: the champions of the in-game Team Planner, with
  the index used in Team Planner codes.

The parser is deliberately tolerant: Riot changes these files between sets, so every
field is read with a fallback and unknown entries are skipped rather than fatal.
"""

from __future__ import annotations

import logging
import re
from typing import Any

import httpx

from autotft.gamedata.ddragon import fetch_ddragon_files, parse_ddragon
from autotft.gamedata.models import Augment, Champion, GameData, Item, Trait

log = logging.getLogger(__name__)

CDRAGON_BASE = "https://raw.communitydragon.org"
_SET_MUTATOR = re.compile(r"^TFTSet(\d+)$")
_TAGS = re.compile(r"<[^>]+>")


def tft_data_url(channel: str = "latest", locale: str = "en_us") -> str:
    return f"{CDRAGON_BASE}/{channel}/cdragon/tft/{locale}.json"


def team_planner_url(channel: str = "latest") -> str:
    return (
        f"{CDRAGON_BASE}/{channel}/plugins/rcp-be-lol-game-data/global/default/v1/"
        "tftchampions-teamplanner.json"
    )


def asset_url(path: str | None, channel: str = "latest") -> str | None:
    """Turn a game asset path (``ASSETS/.../x.tex``) into a CommunityDragon PNG URL."""
    if not path:
        return None
    clean = path.strip().lower().lstrip("/")
    for ext in (".tex", ".dds"):
        if clean.endswith(ext):
            clean = clean[: -len(ext)] + ".png"
            break
    return f"{CDRAGON_BASE}/{channel}/game/{clean}"


def _clean_name(value: Any, fallback: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return fallback
    return _TAGS.sub("", value).strip() or fallback


def pick_set(tft_json: dict, set_number: int | None = None) -> tuple[int, str, dict]:
    """Return ``(number, mutator, entry)`` for the requested set, or the newest standard set."""
    candidates: list[tuple[int, str, dict]] = []
    for entry in tft_json.get("setData") or []:
        match = _SET_MUTATOR.match(str(entry.get("mutator", "")))
        if match:
            candidates.append((int(match.group(1)), entry["mutator"], entry))
    if not candidates:
        for key, entry in (tft_json.get("sets") or {}).items():
            if str(key).isdigit():
                candidates.append((int(key), f"TFTSet{int(key)}", entry))
    if not candidates:
        raise ValueError("No TFT set found in the CommunityDragon data")
    if set_number is not None:
        candidates = [c for c in candidates if c[0] == set_number]
        if not candidates:
            raise ValueError(f"Set {set_number} not found in the CommunityDragon data")
    return max(candidates, key=lambda c: c[0])


def parse_planner_codes(planner_json: dict | None, mutator: str) -> dict[str, int]:
    """Map champion api names to their Team Planner index for one set."""
    if not planner_json:
        return {}
    entries = planner_json.get(mutator)
    if entries is None:
        number = _SET_MUTATOR.match(mutator)
        for key, value in planner_json.items():
            key_match = re.match(r"^TFTSet(\d+)", str(key))
            if number and key_match and key_match.group(1) == number.group(1):
                entries = value
                break
    if not entries:
        return {}
    codes: dict[str, int] = {}
    if all(isinstance(e.get("team_planner_code"), int) for e in entries):
        for entry in entries:
            codes[entry["character_id"]] = entry["team_planner_code"]
    else:
        # Community-documented fallback: 1-based rank of the champion sorted by character_id.
        for index, entry in enumerate(sorted(entries, key=lambda e: e["character_id"]), start=1):
            codes[entry["character_id"]] = index
    return codes


def _classify_item(api_name: str, composition: tuple[str, ...], components: set[str]) -> str:
    if "Emblem" in api_name:
        return "emblem"
    if api_name in components and not composition:
        return "component"
    if "Radiant" in api_name:
        return "radiant"
    if "Artifact" in api_name or "Ornn" in api_name:
        return "artifact"
    if len(composition) == 2:
        return "completed"
    return "other"


def parse_gamedata(
    tft_json: dict,
    planner_json: dict | None = None,
    *,
    channel: str = "latest",
    set_number: int | None = None,
) -> GameData:
    number, mutator, entry = pick_set(tft_json, set_number)
    prefix = f"TFT{number}_"

    traits: dict[str, Trait] = {}
    trait_by_name: dict[str, str] = {}
    for raw in entry.get("traits") or []:
        api_name = raw.get("apiName")
        if not api_name:
            continue
        name = _clean_name(raw.get("name"), api_name)
        breakpoints = sorted(
            {int(e["minUnits"]) for e in raw.get("effects") or [] if isinstance(e.get("minUnits"), int)}
        )
        traits[api_name] = Trait(api_name, name, tuple(breakpoints), asset_url(raw.get("icon"), channel))
        trait_by_name[name] = api_name

    planner_codes = parse_planner_codes(planner_json, mutator)

    champions: dict[str, Champion] = {}
    for raw in entry.get("champions") or []:
        api_name = raw.get("apiName") or raw.get("characterName")
        if not api_name:
            continue
        cost = raw.get("cost")
        cost = int(cost) if isinstance(cost, (int, float)) else 0
        trait_names = [t for t in raw.get("traits") or [] if isinstance(t, str)]
        trait_ids = tuple(trait_by_name.get(t, t) for t in trait_names)
        in_planner = api_name in planner_codes
        looks_playable = api_name.startswith(prefix) and 1 <= cost <= 7 and bool(trait_ids)
        if not (in_planner or looks_playable):
            continue
        icon = raw.get("squareIcon") or raw.get("tileIcon") or raw.get("icon")
        champions[api_name] = Champion(
            api_name=api_name,
            name=_clean_name(raw.get("name"), api_name),
            cost=cost,
            traits=trait_ids,
            icon=asset_url(icon, channel),
            planner_code=planner_codes.get(api_name),
        )

    raw_items = [i for i in tft_json.get("items") or [] if isinstance(i, dict) and i.get("apiName")]
    components: set[str] = set()
    for raw in raw_items:
        for part in raw.get("composition") or []:
            components.add(part)

    items: dict[str, Item] = {}
    augments: dict[str, Augment] = {}
    for raw in raw_items:
        api_name = raw["apiName"]
        name = _clean_name(raw.get("name"), api_name)
        icon = asset_url(raw.get("icon"), channel)
        if "Augment" in api_name:
            augments[api_name] = Augment(
                api_name, name, icon, tuple(t for t in raw.get("associatedTraits") or [] if isinstance(t, str))
            )
            continue
        composition = tuple(p for p in raw.get("composition") or [] if isinstance(p, str))
        items[api_name] = Item(api_name, name, _classify_item(api_name, composition, components), composition, icon)

    return GameData(
        set_number=number,
        set_mutator=mutator,
        set_name=_clean_name(entry.get("name"), f"Set {number}"),
        source=f"cdragon:{channel}",
        champions=champions,
        traits=traits,
        items=items,
        augments=augments,
    )


def fetch_gamedata(
    channel: str = "latest",
    locale: str = "en_us",
    *,
    set_number: int | None = None,
    client: httpx.Client | None = None,
    ddragon_fallback: bool = True,
) -> GameData:
    """Download the CommunityDragon files and parse them.

    CommunityDragon can lag behind a new set by days or weeks. When Riot's Data Dragon
    already describes a newer set, that set is used instead, with item recipes taken
    from CommunityDragon; champion traits are then inferred from match boards.
    """
    own_client = client is None
    client = client or httpx.Client(timeout=60.0, follow_redirects=True)
    try:
        tft_response = client.get(tft_data_url(channel, locale))
        tft_response.raise_for_status()
        tft_json = tft_response.json()
        planner_json = None
        planner_response = client.get(team_planner_url(channel))
        if planner_response.status_code == 200:
            planner_json = planner_response.json()
        gamedata = parse_gamedata(tft_json, planner_json, channel=channel, set_number=set_number)
        if not ddragon_fallback:
            return gamedata
        try:
            version, files = fetch_ddragon_files(client, locale)
            newer = parse_ddragon(files, version=version, cdragon_items=tft_json.get("items") or [])
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.warning("Data Dragon unavailable (%s); using CommunityDragon only", exc)
            return gamedata
        if set_number is None and newer.set_number > gamedata.set_number:
            log.warning(
                "CommunityDragon has no data for Set %s yet: using Data Dragon %s "
                "(champion traits come from match data, no Team Planner codes)",
                newer.set_number,
                version,
            )
            return newer
        return gamedata
    finally:
        if own_client:
            client.close()
