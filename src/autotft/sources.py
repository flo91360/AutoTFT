"""Daily check of the sources AutoTFT reads: Data Dragon, CommunityDragon and MetaTFT.

Each one is read the way the update reads it, and parsed: a source that is down or that
changed its format shows in a banner the same day, while AutoTFT keeps its last good data.
Riot's own API is checked by every update and shown on the Data page.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from autotft.gamedata.cdragon import team_planner_url, tft_data_url
from autotft.gamedata.ddragon import DDRAGON_BASE, data_url
from autotft.meta.livepatch import fetch_live_patch
from autotft.meta.metatft import HEADERS, LOOKUP_URL, TIER_LIST_URL, MetaTFTError, parse_planner_codes, parse_tier_list

log = logging.getLogger(__name__)

CHECK_EVERY = timedelta(hours=24)
MIN_CHAMPIONS = 40  # a set has 50 to 100 champions: fewer means a changed or broken file


def _check(name: str, run) -> dict:
    try:
        detail = run()
        return {"source": name, "ok": True, "detail": detail}
    except (httpx.HTTPError, ValueError, KeyError, TypeError, MetaTFTError) as exc:
        return {"source": name, "ok": False, "detail": f"{type(exc).__name__}: {exc}"[:300]}


def check_ddragon(client: httpx.Client) -> str:
    response = client.get(f"{DDRAGON_BASE}/api/versions.json")
    response.raise_for_status()
    version = response.json()[0]
    response = client.get(data_url(version, "tft-champion", "en_US"))
    response.raise_for_status()
    data = response.json()["data"]
    good = [v for v in data.values() if isinstance(v, dict) and v.get("name") and isinstance(v.get("cost", v.get("tier")), int)]
    if len(good) < MIN_CHAMPIONS:
        raise ValueError(f"only {len(good)} champions with a name and a cost in tft-champion.json")
    unlockable = client.get(data_url(version, "tft-unlockable", "en_US")).status_code == 200
    return f"version {version}, {len(good)} champions" + (", unlock quests" if unlockable else ", no unlock quests")


def check_cdragon(client: httpx.Client, set_mutator: str | None) -> str:
    response = client.head(tft_data_url())
    response.raise_for_status()
    response = client.get(team_planner_url())
    response.raise_for_status()
    sets = sorted(k for k in response.json() if str(k).startswith("TFTSet"))
    if not sets:
        raise ValueError("no TFTSet entry in the Team Planner file")
    has_set = set_mutator in sets if set_mutator else True
    return f"Team Planner up to {sets[-1]}" + ("" if has_set else f", nothing for {set_mutator} (MetaTFT's indexes are used)")


def check_metatft(client: httpx.Client, set_mutator: str | None) -> str:
    patch = fetch_live_patch(client)
    response = client.get(TIER_LIST_URL, headers=HEADERS)
    response.raise_for_status()
    set_key, _, pairs = parse_tier_list(response.json())
    key = set_mutator or set_key
    detail = f"patch {patch.label}, {len(pairs)} augments in the tier list"
    if key:
        response = client.get(LOOKUP_URL.format(set_key=key, language="en_us"), headers=HEADERS)
        response.raise_for_status()
        codes = parse_planner_codes(response.json())
        detail += f", {len(codes)} Team Planner indexes for {key}"
    return detail


def check_sources(client: httpx.Client | None = None, set_mutator: str | None = None) -> dict:
    own = client is None
    client = client or httpx.Client(timeout=30.0, follow_redirects=True)
    try:
        results = [
            _check("Data Dragon", lambda: check_ddragon(client)),
            _check("CommunityDragon", lambda: check_cdragon(client, set_mutator)),
            _check("MetaTFT", lambda: check_metatft(client, set_mutator)),
        ]
    finally:
        if own:
            client.close()
    for row in results:
        (log.info if row["ok"] else log.warning)("Source %s: %s", row["source"], row["detail"])
    return {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "results": results}


def load_sources(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and isinstance(data.get("results"), list) else None


def save_sources(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(report, indent=1), encoding="utf-8")
    tmp.replace(path)


def check_if_due(path: Path, set_mutator: str | None, *, now: datetime | None = None, client: httpx.Client | None = None) -> dict | None:
    """Check the sources once a day; returns the new report, or ``None`` when not due."""
    saved = load_sources(path)
    now = now or datetime.now(timezone.utc)
    if saved:
        try:
            if now - datetime.fromisoformat(saved["checked_at"]) < CHECK_EVERY:
                return None
        except (KeyError, ValueError):
            pass
    report = check_sources(client, set_mutator)
    save_sources(path, report)
    return report


def problems(path: Path) -> list[dict]:
    return [r for r in (load_sources(path) or {}).get("results", []) if not r.get("ok")]
