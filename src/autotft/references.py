"""Reference players (C4): a few players you choose, and their last finished games.

You learn a comp from those who play it best: the References page shows the final boards of
their latest ranked games (comp, units, stars, items, place). Finished games only, read from
Riot's match history the way the My games page reads yours; nothing about a game in progress.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

from autotft.config import RANKED_TFT_QUEUE_ID
from autotft.me import split_riot_id
from autotft.riot.client import RiotApiError, RiotClient
from autotft.riot.routing import region_for

log = logging.getLogger(__name__)
GAMES_PER_PLAYER = 10


def load_references(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _final_board(raw: dict, info: dict, match_id: str) -> dict:
    return {
        "match_id": match_id,
        "played_at": datetime.fromtimestamp(int(info.get("game_datetime") or 0) / 1000, timezone.utc).isoformat(timespec="minutes"),
        "placement": int(raw.get("placement") or 8),
        "level": int(raw.get("level") or 0),
        "raw": {k: raw.get(k) for k in ("placement", "level", "units", "traits", "last_round")},
    }


async def fetch_references(
    client: RiotClient, riot_ids: tuple[str, ...], platform: str, cache: dict, *, count: int = GAMES_PER_PLAYER,
    set_number: int | None = None,
) -> dict:
    """The last ``count`` ranked games of each player, reusing the games already in ``cache``."""
    region = region_for(platform)
    players = {}
    for riot_id in riot_ids:
        try:
            name, tag = split_riot_id(riot_id)
            account = await client.account_by_riot_id(region, name, tag)
            if not account:
                players[riot_id] = {"riot_id": riot_id, "error": "No Riot account with this name", "games": []}
                continue
            puuid = account["puuid"]
            known = {g["match_id"]: g for g in (cache.get("players", {}).get(riot_id, {}).get("games") or [])}
            games = []
            for match_id in await client.match_ids(region, puuid, count=count * 2):
                if len(games) >= count:
                    break
                if match_id in known:
                    games.append(known[match_id])
                    continue
                match = await client.match(region, match_id)
                info = (match or {}).get("info") or {}
                if info.get("queue_id") != RANKED_TFT_QUEUE_ID:
                    continue
                if set_number and info.get("tft_set_number") != set_number:
                    break
                raw = next((p for p in info.get("participants") or [] if p.get("puuid") == puuid), None)
                if raw is not None:
                    games.append(_final_board(raw, info, match_id))
            players[riot_id] = {
                "riot_id": f"{account.get('gameName', name)}#{account.get('tagLine', tag)}",
                "games": games,
            }
        except (RiotApiError, ValueError) as exc:
            log.warning("Reference player %s not read: %s", riot_id, exc)
            players[riot_id] = cache.get("players", {}).get(riot_id) or {"riot_id": riot_id, "error": str(exc), "games": []}
    return {"fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "players": players}
