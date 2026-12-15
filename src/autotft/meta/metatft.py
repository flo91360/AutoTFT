"""MetaTFT's augment tier list, for the Augments page.

Riot's match data stopped listing the augments players take in Set 13, and MetaTFT's site
no longer shows augment win rates either: it publishes a tier list of the augments, kept by
its esports team, by Data Dragon id. AutoTFT reads it at each update, with each augment's
rarity, tags and pick stages from MetaTFT's lookup file, and saves it as
``augment_stats.json`` (see ``autotft.meta.augment_tiers``).

MetaTFT has no public API: these are the addresses its own pages read. A change on their
side stops the import, never the update, and the last saved copy stays until a read works
again. It is static data, published before any game: nothing here looks at a game.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from autotft import __version__
from autotft.gamedata.ddragon import plain_text
from autotft.meta.augment_tiers import STAGES, load_augment_stats, save_augment_stats
from autotft.meta.stats import TIER_ORDER

log = logging.getLogger(__name__)

PAGE_URL = "https://www.metatft.com/augments"
TIER_LIST_URL = "https://api-hc.metatft.com/tft-stat-api/augments_tiers"
LOOKUP_URL = "https://data.metatft.com/lookups/{set_key}_latest_{language}.json"
HEADERS = {"User-Agent": f"AutoTFT/{__version__} (personal TFT coach)", "Accept": "application/json"}
RARITIES = ("Silver", "Gold", "Prismatic")
REFRESH_AFTER = timedelta(hours=12)  # at start, a saved tier list older than this is read again
CURVE_VALUE = re.compile(r"<TFTCurveTable\b([^>]*)>")  # a value in an augment's text
ATTRIBUTE = re.compile(r'(\w+)="([^"]*)"')
PERCENT = {  # the formats of a value shown as a percentage
    "percent": lambda value: value,
    "p": lambda value: value,
    "percentminusone": lambda value: value - 1,
    "invertedpercent": lambda value: 1 - value,
}


class MetaTFTError(ValueError):
    """MetaTFT answered something AutoTFT cannot read."""


def _tier(label: object) -> str | None:
    """``S`` from ``S`` or ``S+``; ``None`` for a label that is not a tier."""
    text = str(label or "").strip().upper()
    return text[0] if text and text[0] in TIER_ORDER else None


def parse_tier_list(payload: dict) -> tuple[str | None, str | None, list[tuple[str, str]]]:
    """The set, the time of the last edit and ``(augment id, tier)`` pairs, best tier first."""
    try:
        content = payload["content"]
        tiers = content["content"]["tierList"]
    except (KeyError, TypeError) as exc:
        raise MetaTFTError(f"no tier list in MetaTFT's answer ({exc!r})") from exc
    pairs: list[tuple[str, str]] = []
    seen: set[str] = set()
    for group in tiers if isinstance(tiers, list) else []:
        tier = _tier(group.get("label")) if isinstance(group, dict) else None
        for item in (group.get("content") or []) if tier else []:
            augment = item.get("id") if isinstance(item, dict) else None
            if isinstance(augment, str) and augment and augment not in seen:
                seen.add(augment)
                pairs.append((augment, tier))
    if not pairs:
        raise MetaTFTError("MetaTFT's tier list is empty")
    pairs.sort(key=lambda pair: TIER_ORDER.index(pair[1]))
    set_key = payload.get("tier_list_set") or payload.get("tft_set")
    return (set_key if isinstance(set_key, str) else None), content.get("updated_at"), pairs


def _number(value: float) -> str:
    """``8`` from ``8.0``, ``12.5`` from ``12.5``."""
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _curve_value(augment: dict, row: str) -> float | None:
    """The first value of ``row`` in the augment's curve values, else in its curve table (some
    rows are only in one of them, or spelled with another case)."""
    for table in (augment.get("curveValues"), augment.get("curveTable")):
        if not isinstance(table, dict):
            continue
        values = table.get(row)
        if values is None:
            values = next((v for k, v in table.items() if k.strip().lower() == row.strip().lower()), None)
        try:
            return float(values[0][1])
        except (IndexError, KeyError, TypeError, ValueError):
            continue
    return None


def describe(augment: dict) -> str | None:
    """An augment's text in MetaTFT's lookup, its values filled in from the augment's curve
    values: ``percent`` 0.08 is 8%, ``percentMinusOne`` 1.15 is 15%, ``invertedPercent`` 0.97
    is 3%; a value not found is ``?``."""
    text = augment.get("desc")

    def value(match: re.Match) -> str:
        attributes = dict(ATTRIBUTE.findall(match.group(1)))
        number = _curve_value(augment, attributes.get("row", ""))
        if number is None:
            return "?"
        shift = PERCENT.get(attributes.get("format", "").lower())
        return f"{_number(shift(number) * 100)}%" if shift else _number(number)

    return plain_text(CURVE_VALUE.sub(value, text)) if isinstance(text, str) else None


def parse_lookup(payload: dict) -> dict[str, dict]:
    """Each augment's English name, its name and text in the file's language (``shown`` and
    ``description``), its rarity, tags and the stages it is offered at, by id."""
    found = {}
    augments = payload.get("augments") if isinstance(payload, dict) else None
    for augment in augments if isinstance(augments, list) else []:
        if not isinstance(augment, dict) or not isinstance(augment.get("apiName"), str):
            continue
        rarity = augment.get("rarity")
        found[augment["apiName"]] = {
            "name": augment.get("en_name") or augment.get("name"),
            "shown": augment.get("name"),
            "description": describe(augment),
            "rarity": rarity if rarity in RARITIES else None,
            "tags": [t for t in augment.get("manual_tags") or [] if isinstance(t, str)],
            "rounds": [r for r in augment.get("rounds") or [] if r in STAGES],
        }
    return found


def parse_planner_codes(payload: dict) -> dict[str, int]:
    """Team Planner indexes from MetaTFT's lookup: ``{champion api name: index}``. MetaTFT reads
    them from the game files (``codeValue``, 1001 and up since Set 18), before CommunityDragon."""
    codes: dict[str, int] = {}
    for unit in payload.get("units") or []:
        if not isinstance(unit, dict) or not unit.get("apiName"):
            continue
        value = unit.get("codeValue")
        if not isinstance(value, int) and isinstance(unit.get("code"), str):
            try:
                value = int(unit["code"], 16)
            except ValueError:
                value = None
        if isinstance(value, int) and 0 < value <= 0xFFF:
            codes[unit["apiName"]] = value
            for alias in unit.get("assetNames") or []:
                if isinstance(alias, str):
                    codes.setdefault(alias, value)
    return codes


def fetch_planner_codes(client: httpx.Client, set_key: str) -> dict[str, int]:
    response = client.get(LOOKUP_URL.format(set_key=set_key, language="en_us"), headers=HEADERS)
    response.raise_for_status()
    return parse_planner_codes(response.json())


def _lookup(client: httpx.Client, set_key: str, language: str) -> dict[str, dict]:
    """MetaTFT's details of each augment, in ``language`` (``en_us``, ``fr_fr``...); empty when
    they cannot be read, since they only add to the tiers."""
    try:
        response = client.get(LOOKUP_URL.format(set_key=set_key, language=language), headers=HEADERS)
        response.raise_for_status()
        return parse_lookup(response.json())
    except (httpx.HTTPError, ValueError) as exc:
        log.warning("MetaTFT's augment details in %s not read (%s)", language, exc)
        return {}


def fetch_tier_list(client: httpx.Client, now: datetime | None = None, language: str | None = None) -> dict:
    """MetaTFT's augment tier list, shaped like ``augment_stats.json``. Raises on a failure to
    read the tier list. Each augment also gets its rarity, tags and stages, and its name and
    text in English and in the game's ``language``, for the augments Data Dragon lacks yet."""
    response = client.get(TIER_LIST_URL, headers=HEADERS)
    response.raise_for_status()
    set_key, updated_at, pairs = parse_tier_list(response.json())
    details = _lookup(client, set_key, "en_us") if set_key else {}
    language = (language or "").lower()
    local = _lookup(client, set_key, language) if set_key and language and not language.startswith("en") else {}
    augments = []
    for augment, tier in pairs:
        row = {"id": augment, "tier": tier}
        english, shown = details.get(augment) or {}, local.get(augment) or {}
        for key in ("name", "rarity", "tags", "rounds"):  # the same in each language's file
            if value := english.get(key) or shown.get(key):
                row[key] = value
        if english.get("description"):
            row["description"] = english["description"]
        if shown.get("shown") and shown["shown"] != row.get("name"):
            row["local_name"] = shown["shown"]
        if shown.get("description") and shown["description"] != row.get("description"):
            row["local_description"] = shown["description"]
        augments.append(row)
    return {
        "source": "MetaTFT",
        "url": PAGE_URL,
        "kind": "tier list",
        "by": "MetaTFT's esports team",
        "set": set_key,
        "updated_at": updated_at if isinstance(updated_at, str) else None,
        "fetched_at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "augments": augments,
    }


def refresh_augment_tiers(
    path: Path, client: httpx.Client | None = None, *, max_age: timedelta | None = None, language: str | None = None
) -> bool:
    """Read MetaTFT's tier list and save it to ``path``. With ``max_age``, a saved copy younger
    than that is kept as is. Never raises: returns whether a new copy was saved."""
    if max_age is not None and (saved := load_augment_stats(path)):
        try:
            fetched = datetime.fromisoformat(saved.get("fetched_at") or "")
        except ValueError:
            fetched = None
        if fetched and fetched.tzinfo and datetime.now(timezone.utc) - fetched < max_age:
            return False
    try:
        if client is None:
            with httpx.Client(timeout=20.0, follow_redirects=True) as own:
                data = fetch_tier_list(own, language=language)
        else:
            data = fetch_tier_list(client, language=language)
        save_augment_stats(path, data)
    except Exception as exc:  # a change on MetaTFT's side never stops an update
        log.warning("MetaTFT's augment tier list not read (%s); keeping the saved one", exc)
        return False
    log.info("Augment tier list: %d augments from MetaTFT", len(data["augments"]))
    return True
