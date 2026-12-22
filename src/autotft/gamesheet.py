"""The sheet of one of your finished games: your board against the comp's usual board, and
against the players who went out at the same time in that lobby, with the three gaps that
mattered most. In Double Up, your partner's board stands next to yours.

Post-game analysis only: the game is over and comes from TFT-MATCH-V1.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from autotft.coach import participant_metrics
from autotft.config import DOUBLE_UP_QUEUE_ID
from autotft.gamedata.models import GameData
from autotft.meta.boards import Board, parse_participant
from autotft.meta.comps import carry_ids, closest_comp, find_carry, match_comp
from autotft.partner import SHORT, partner_of, shared_champions
from autotft.places import PLAYERS, TEAMS, Places

CORE_FREQUENCY = 0.6  # a comp unit on at least this share of its boards is one you are expected to field
STAR_VALUE = {1: 1, 2: 3, 3: 9}  # copies of a unit behind each star level
SAME_TIME_ROUNDS = 2  # players out within this many rounds of you count as "at the same time"
MAX_GAPS = 3


def board_value(board: Board, gamedata: GameData | None) -> int:
    """Gold spent on the units of the final board: cost times copies (a 2-star 4-cost is 12)."""
    total = 0
    for unit in board.units:
        if gamedata is not None and not gamedata.is_playable(unit.character_id):
            continue
        cost = gamedata.champion_cost(unit.character_id) if gamedata else 1
        total += (cost or 1) * STAR_VALUE.get(unit.stars, 1)
    return total


def _name(gamedata: GameData | None, api_name: str) -> str:
    return gamedata.champion_name(api_name) if gamedata else api_name


def _item(gamedata: GameData | None, api_name: str) -> str:
    return gamedata.item_name(api_name) if gamedata else api_name


def _units(board: Board, comp: dict | None, gamedata: GameData | None) -> list[dict]:
    wanted = {u["id"]: u for u in (comp or {}).get("units", [])}
    rows = []
    for unit in sorted(board.units, key=lambda u: (-(gamedata.champion_cost(u.character_id) if gamedata else 0), u.character_id)):
        if gamedata is not None and not gamedata.is_playable(unit.character_id):
            continue
        usual = wanted.get(unit.character_id)
        rows.append(
            {
                "id": unit.character_id,
                "name": _name(gamedata, unit.character_id),
                "stars": unit.stars,
                "items": [_item(gamedata, i) for i in unit.items],
                "in_comp": usual is not None,
                "usual_stars": usual.get("stars") if usual else None,
            }
        )
    return rows


def _peers(me: dict, others: Sequence[dict], gamedata: GameData | None) -> dict | None:
    """The players of the lobby who went out within SAME_TIME_ROUNDS rounds of you."""
    my_round = int(me.get("last_round") or 0)
    peers = [p for p in others if abs(int(p.get("last_round") or 0) - my_round) <= SAME_TIME_ROUNDS]
    if not peers:
        return None
    boards = [parse_participant(p, match_id="", patch="") for p in peers]
    n = len(peers)
    return {
        "players": n,
        "level": round(sum(b.level for b in boards) / n, 1),
        "value": round(sum(board_value(b, gamedata) for b in boards) / n),
        "gold_left": round(sum(int(p.get("gold_left") or 0) for p in peers) / n),
    }


def lobby(
    participants: Sequence[dict],
    puuid: str,
    comps: Sequence[dict],
    gamedata: GameData | None,
    places: Places = PLAYERS,
    mate: dict | None = None,
) -> list[dict]:
    """The 8 final boards of the game, best place first, without any player's identity: place,
    level, the comp each board matches and its units. ``me`` marks your own board, ``partner``
    your partner's."""
    rows = []
    for raw in sorted(participants, key=lambda p: int(p.get("placement") or 8)):
        board = parse_participant(raw, match_id="", patch="")
        comp = match_comp(board, comps, gamedata)
        rows.append(
            {
                "place": places.of(board.placement),
                "level": board.level,
                "me": raw.get("puuid") == puuid,
                "partner": raw is mate,
                "comp": {k: comp[k] for k in ("id", "name", "tier")} if comp else None,
                "units": _units(board, None, gamedata),
                "unit_ids": [u.character_id for u in board.units],
            }
        )
    return rows


def partner_board(raw: dict, mate: dict, comps: Sequence[dict], gamedata: GameData | None) -> dict:
    """Your partner's final board, to read next to yours, and the champions you both had."""
    mine, board = (parse_participant(p, match_id="", patch="") for p in (raw, mate))
    comp = match_comp(board, comps, gamedata)
    metrics = participant_metrics(mate, gamedata)
    carry_id = find_carry(board, gamedata)
    return {
        "name": mate.get("riotIdGameName") or None,
        "comp": {k: comp[k] for k in ("id", "name", "tier")} if comp else None,
        "units": _units(board, comp, gamedata),
        "carry": _name(gamedata, carry_id) if carry_id else None,
        "level": board.level,
        "value": board_value(board, gamedata),
        "items_count": metrics["items"],
        "metrics": metrics,
        "shared": shared_champions(mine, board, gamedata),
    }


def game_sheet(match: dict, puuid: str, stats: dict, gamedata: GameData | None, *, level_baseline: dict | None = None) -> dict | None:
    """Everything the sheet shows for ``puuid``'s game, or ``None`` if they are not in it."""
    info = match.get("info") or {}
    participants = info.get("participants") or []
    raw = next((p for p in participants if p.get("puuid") == puuid), None)
    if raw is None:
        return None
    places = TEAMS if info.get("queue_id", info.get("queueId")) == DOUBLE_UP_QUEUE_ID else PLAYERS
    mate = partner_of(participants, raw)
    match_id = (match.get("metadata") or {}).get("match_id") or str(info.get("gameId") or "")
    board = parse_participant(raw, match_id=match_id, patch="")
    comps = stats.get("comps", [])
    comp = match_comp(board, comps, gamedata)
    # Off-meta: the comp this board was closest to, and what it lacked to be it.
    closest = closest_comp(board, comps, gamedata) if comp is None else None
    metrics = participant_metrics(raw, gamedata)
    mine = {u.character_id: u for u in board.units}
    wanted = comp or closest

    missing, low_stars = [], []
    core = [u for u in (wanted or {}).get("units", []) if u.get("frequency", 0) >= CORE_FREQUENCY]
    for unit in core:
        have = mine.get(unit["id"])
        if have is None:
            missing.append(unit["name"])
        elif comp and unit.get("stars") and have.stars < unit["stars"]:
            low_stars.append(f"{unit['name']} {have.stars}★ (usually {unit['stars']}★)")

    # The carry is the unit that ended with the items; the comp's own when none has two.
    carry_id = find_carry(board, gamedata) or next((c for c in carry_ids(comp or {}) if c in mine), None)
    held = mine.get(carry_id)
    carry_items = [
        _item(gamedata, i) for i in (held.items if held else ()) if gamedata is None or gamedata.item_kind(i) != "component"
    ]
    fielded = any(c in mine for c in carry_ids(comp)) if comp and comp.get("carry") else True

    table = lobby(participants, puuid, comps, gamedata, places, mate)
    against = [row for row in table if not row["me"] and not row["partner"]]
    contested = sum(1 for row in against if carry_id in row["unit_ids"]) if carry_id else None
    same_comp = sum(1 for row in against if comp and row["comp"] and row["comp"]["id"] == comp["id"])
    for row in table:
        row.pop("unit_ids")
    peers = _peers(raw, [p for p in participants if p is not raw and p is not mate], gamedata)
    partner = partner_board(raw, mate, comps, gamedata) if mate else None
    place = places.of(board.placement)
    value = board_value(board, gamedata)
    baseline = level_baseline or {}
    level_gap = board.level - baseline[board.placement] if board.placement in baseline and board.level else None
    # The players out at the same round, across all the reference games (not only this lobby).
    same_round = (stats.get("round_baseline") or {}).get(str(raw.get("last_round")))
    my_items = metrics["items"]

    gaps: list[tuple[float, str]] = []
    if closest:  # always first: the other gaps read better knowing what the board was close to
        shared = [u["name"] for u in core if u["id"] in mine]
        lacked = f"; it lacked {', '.join(missing)}" if missing else ""
        gaps.append(
            (math.inf, f"The board matches no meta comp. The closest is {closest['name']} "
                       f"({len(shared)} of its {len(core)} usual units){lacked}.")
        )
    elif not comp:
        gaps.append((math.inf, "The board matches no meta comp, and none is close."))
    if comp and missing:
        gaps.append((len(missing) * 1.5, f"Missing from the comp's usual board: {', '.join(missing)}."))
    if low_stars:
        gaps.append((len(low_stars) * 1.2, f"Less upgraded than usual: {', '.join(low_stars)}."))
    if not fielded:
        gaps.append((2.0, f"You did not field the comp's carry, {comp['carry']['name']}."))
    elif not metrics["carry_full"]:
        who = f"Your carry, {_name(gamedata, carry_id)}, held {len(carry_items)}" if carry_id else "No unit held three"
        gaps.append((2.5, f"{who} finished item{'s' if not carry_id or len(carry_items) != 1 else ''}: "
                          "a carry with three wins far more fights, whichever they are."))
    if level_gap is not None and level_gap <= -0.5:
        gaps.append((-level_gap * 2, f"Level {board.level}: {-level_gap:.1f} below the reference players at the same place."))
    # The reference players out at the same round say more than one or two players of this lobby.
    if same_round and same_round.get("value"):
        usual = same_round["value"]
        if value < usual * SHORT:
            gaps.append(
                ((usual - value) / usual * 6,
                 f"Board worth {value} gold; the reference players out at the same round had {usual:.0f}.")
            )
        if partner and partner["value"] < usual * SHORT:
            gaps.append(
                ((usual - partner["value"]) / usual * 6,
                 f"Your partner's board was worth {partner['value']} gold (yours: {value}); the reference players out at "
                 f"the same round had {usual:.0f}. Both boards count the same for your team's place.")
            )
    elif peers and peers["players"] >= 2 and value < peers["value"] * SHORT:
        gaps.append(
            ((peers["value"] - value) / max(peers["value"], 1) * 6,
             f"Board worth {value} gold, against {peers['value']} for the players who went out at the same time.")
        )
    if board.placement > 4 and metrics["gold_left"] >= 20:
        gaps.append((metrics["gold_left"] / 10, f"Out with {metrics['gold_left']} gold left: it could have been units or levels."))
    if metrics["components"] >= 2:
        gaps.append((metrics["components"] * 0.8, f"{metrics['components']} unfinished components on the board."))
    if metrics["empty_slots"]:
        gaps.append((metrics["empty_slots"] * 1.5, f"{metrics['empty_slots']} empty slot{'s' if metrics['empty_slots'] > 1 else ''} at level {board.level}."))
    if contested and contested >= 2 and board.placement > 4:
        rivals = "players of the other teams" if places is TEAMS else "other players"
        gaps.append((contested * 0.9, f"{contested} {rivals} ended with {_name(gamedata, carry_id)}: a contested carry. "
                                      "Look at the other boards by stage 3 and pivot when two players share yours."))
    gaps.sort(key=lambda g: -g[0])

    return {
        "match_id": match_id,
        "played_at": info.get("game_datetime"),
        "placement": board.placement,
        "place": place,
        "places": places,
        "partner": partner,
        "level": board.level,
        "last_round": raw.get("last_round"),
        "comp": {k: comp[k] for k in ("id", "name", "tier", "avg_placement")} if comp else None,
        "closest": {k: closest[k] for k in ("id", "name", "tier", "avg_placement")} if closest else None,
        "units": _units(board, wanted, gamedata),
        "missing": missing,
        "low_stars": low_stars,
        "carry": _name(gamedata, carry_id) if carry_id else None,
        "carry_items": carry_items,
        "value": value,
        "peers": peers,
        "same_round": same_round,
        "items_count": my_items,
        "level_gap": round(level_gap, 1) if level_gap is not None else None,
        "metrics": metrics,
        "damage": raw.get("total_damage_to_players"),
        "eliminated": raw.get("players_eliminated"),
        "gaps": [text for _, text in gaps[:MAX_GAPS]],
        "lobby": table,
        "winner": table[0]["comp"] if table else None,
        "contested": contested,
        "same_comp": same_comp,
    }
