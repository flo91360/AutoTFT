"""My games: the player's own recent ranked games, each matched to a meta comp and compared.

Post-game analysis only, as Riot's TFT policy encourages: nothing here looks at a game
in progress. The games come from TFT-MATCH-V1 once they are over.
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from autotft.config import RANKED_TFT_QUEUE_ID
from autotft.gamedata.models import GameData
from autotft.coach import coach_strengths, coach_tips, participant_metrics
from autotft.meta.boards import Board, parse_participant
from autotft.meta.comps import core_units, find_carry, item_count, weighted_jaccard
from autotft.riot.client import RiotClient
from autotft.riot.routing import region_for

ASSIGN_THRESHOLD = 0.35  # same as the clustering: below it, the board is off-meta
CARRY_BONUS = 0.2
MIN_COMP_GAMES = 2  # games on one comp before saying anything about it
WEAK_GAP = 0.75  # places worse than the meta on a comp before calling it out


class RiotIdError(ValueError):
    pass


def split_riot_id(riot_id: str) -> tuple[str, str]:
    name, sep, tag = riot_id.strip().rpartition("#")
    if not sep or not name or not tag:
        raise RiotIdError(f"Riot ID {riot_id!r} should look like Name#TAG")
    return name, tag


# -- fetching ------------------------------------------------------------------
def load_cache(path: Path) -> dict:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return {}


def save_json(data: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)


async def fetch_my_games(client: RiotClient, riot_id: str, platform: str, cache: dict, *, count: int = 30) -> dict:
    """The account's last ``count`` games; matches already in ``cache`` are not fetched again."""
    name, tag = split_riot_id(riot_id)
    region = region_for(platform)
    account = await client.account_by_riot_id(region, name, tag)
    if not account:
        raise RiotIdError(f"No Riot account named {riot_id}")
    puuid = account["puuid"]
    known = cache.get("matches", {}) if cache.get("puuid") == puuid else {}
    ids = await client.match_ids(region, puuid, count=count)
    matches = {}
    for match_id in ids:
        match = known.get(match_id) or await client.match(region, match_id)
        if match:
            matches[match_id] = match
    return {
        "riot_id": f"{account.get('gameName', name)}#{account.get('tagLine', tag)}",
        "puuid": puuid,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "matches": matches,
    }


# -- analysis ------------------------------------------------------------------
def match_comp(board: Board, comps: Sequence[dict], gamedata: GameData | None) -> dict | None:
    """The meta comp this board belongs to, the way the clustering assigns boards."""
    units = [u.character_id for u in core_units(board, gamedata)]
    carry = find_carry(board, gamedata)
    best, best_score = None, ASSIGN_THRESHOLD
    for comp in comps:
        profile = {u["id"]: u["frequency"] for u in comp.get("units", [])}
        score = weighted_jaccard(units, profile)
        if carry and comp.get("carry") and comp["carry"]["id"] == carry:
            score += CARRY_BONUS
        if score >= best_score:
            best, best_score = comp, score
    return best


def _carry_items(board: Board, comp: dict | None, gamedata: GameData | None) -> tuple[str | None, list[str]]:
    """The unit to judge items on (the comp's carry if fielded, else the board's) and its items."""
    wanted = comp["carry"]["id"] if comp and comp.get("carry") else None
    holder = wanted if wanted and any(u.character_id == wanted for u in board.units) else find_carry(board, gamedata)
    for unit in board.units:
        if unit.character_id == holder:
            items = [i for i in unit.items if gamedata is None or gamedata.item_kind(i) not in ("component", "emblem")]
            return holder, items
    return holder, []


def analyze_my_games(my_games: dict, stats: dict, gamedata: GameData | None) -> dict:
    puuid = my_games.get("puuid")
    comps = stats.get("comps", [])
    by_id = {c["id"]: c for c in comps}
    baseline = {int(k): v for k, v in (stats.get("level_baseline") or {}).items()}
    names = {c["id"]: c for c in comps}

    games = []
    for match_id, match in (my_games.get("matches") or {}).items():
        info = match.get("info") or {}
        if info.get("queue_id", info.get("queueId")) != RANKED_TFT_QUEUE_ID:
            continue
        if stats.get("set_number") and info.get("tft_set_number") != stats["set_number"]:
            continue
        raw = next((p for p in info.get("participants", []) if p.get("puuid") == puuid), None)
        if raw is None:
            continue
        board = parse_participant(raw, match_id=match_id, patch="")
        comp = match_comp(board, comps, gamedata)
        holder, items = _carry_items(board, comp, gamedata)
        top_items = [i["id"] for i in (comp["carry"]["items"][:3] if comp and comp.get("carry") else [])]
        item_match = len(set(items) & set(top_items)) if top_items and holder == (comp or {}).get("carry", {}).get("id") else None
        level_delta = board.level - baseline[board.placement] if board.placement in baseline and board.level else None
        games.append(
            {
                "match_id": match_id,
                "played_at": datetime.fromtimestamp(int(info.get("game_datetime") or 0) / 1000, timezone.utc)
                .isoformat(timespec="minutes"),
                "placement": board.placement,
                "level": board.level,
                "level_delta": round(level_delta, 2) if level_delta is not None else None,
                "last_round": raw.get("last_round"),
                "comp": {k: comp[k] for k in ("id", "name", "tier", "avg_placement")} if comp else None,
                "carry": (gamedata.champion_name(holder) if gamedata else holder) if holder else None,
                "carry_items": [gamedata.item_name(i) if gamedata else i for i in items],
                "meta_items": [i["name"] for i in comp["carry"]["items"][:3]] if comp and comp.get("carry") else [],
                "item_match": item_match,
                "metrics": participant_metrics(raw, gamedata),
            }
        )
    games.sort(key=lambda g: g["played_at"], reverse=True)
    summary = summarize(games)
    comps_report = by_comp(games, by_id)
    return {
        "riot_id": my_games.get("riot_id"),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "set_number": stats.get("set_number"),
        "games": games,
        "summary": summary,
        "by_comp": comps_report,
        "insights": insights(games, summary, comps_report, names),
        "coach": coach_tips(games, stats.get("coach_baseline"), comps_report),
        "strengths": coach_strengths(games, stats.get("coach_baseline")),
    }


def _avg(values: Sequence[float]) -> float | None:
    return round(statistics.fmean(values), 2) if values else None


def summarize(games: Sequence[dict]) -> dict:
    placements = [g["placement"] for g in games]
    meta = [g["placement"] for g in games if g["comp"]]
    off = [g["placement"] for g in games if not g["comp"]]
    matches = [g["item_match"] for g in games if g["item_match"] is not None]
    return {
        "games": len(games),
        "avg_placement": _avg(placements),
        "top4_rate": round(sum(p <= 4 for p in placements) / len(placements), 3) if placements else None,
        "win_rate": round(sum(p == 1 for p in placements) / len(placements), 3) if placements else None,
        "meta_games": len(meta),
        "meta_avg": _avg(meta),
        "off_meta_games": len(off),
        "off_meta_avg": _avg(off),
        "level_delta": _avg([g["level_delta"] for g in games if g["level_delta"] is not None]),
        "item_games": len(matches),
        "item_match": _avg(matches),  # out of 3
    }


def by_comp(games: Sequence[dict], comps: dict[str, dict]) -> list[dict]:
    groups: dict[str, list[dict]] = defaultdict(list)
    for game in games:
        if game["comp"]:
            groups[game["comp"]["id"]].append(game)
    rows = []
    for comp_id, members in groups.items():
        comp = comps.get(comp_id, members[0]["comp"])
        mine = _avg([g["placement"] for g in members])
        rows.append(
            {
                "id": comp_id,
                "name": comp["name"],
                "tier": comp["tier"],
                "games": len(members),
                "my_avg": mine,
                "meta_avg": round(comp["avg_placement"], 2),
                "diff": round(mine - comp["avg_placement"], 2),
                "item_match": _avg([g["item_match"] for g in members if g["item_match"] is not None]),
                "meta_items": members[0]["meta_items"],
            }
        )
    rows.sort(key=lambda r: (-r["games"], r["my_avg"]))
    return rows


def insights(games: Sequence[dict], summary: dict, comps: Sequence[dict], names: dict[str, Any]) -> list[str]:
    """A few plain findings, the strongest first. Rules of thumb, not verdicts: samples are small."""
    out: list[str] = []
    n = summary["games"]
    if not n:
        return out
    if summary["off_meta_games"] and summary["off_meta_games"] / n >= 0.25:
        out.append(
            f"{summary['off_meta_games']} of your {n} games ended on a board that matches no meta comp "
            f"(average {summary['off_meta_avg']:.2f}, against {summary['meta_avg']:.2f} on meta comps)."
            if summary["meta_avg"] is not None
            else f"{summary['off_meta_games']} of your {n} games ended on a board that matches no meta comp."
        )
    delta = summary["level_delta"]
    if delta is not None and delta <= -0.25:
        out.append(
            f"You end {-delta:.1f} level below the Diamond+ players who finish at the same place: "
            "level up earlier, especially to 8 at 4-1."
        )
    elif delta is not None and delta >= 0.25:
        out.append(f"You end {delta:.1f} level above the players who finish at the same place: your econ is not the issue.")
    weak = [c for c in comps if c["games"] >= MIN_COMP_GAMES and c["diff"] >= WEAK_GAP]
    for c in sorted(weak, key=lambda c: -c["diff"] * c["games"])[:2]:
        line = (
            f"On {c['name']} you average {c['my_avg']:.2f} over {c['games']} games, against {c['meta_avg']:.2f} "
            "for the meta"
        )
        if c.get("item_match") is not None and c["item_match"] < 1.5 and c.get("meta_items"):
            line += (
                f", and your carry held {c['item_match']:.1f} of its top 3 items on average: "
                f"aim for {', '.join(c['meta_items'])}."
            )
        else:
            line += ": open its sheet and compare your units and level."
        out.append(line)
    strong = [c for c in comps if c["games"] >= MIN_COMP_GAMES and c["my_avg"] <= 3.0]
    for c in sorted(strong, key=lambda c: (-c["games"], c["my_avg"]))[:2]:
        out.append(
            f"{c['name']} works for you: {c['my_avg']:.2f} on average over {c['games']} games "
            f"(meta {c['meta_avg']:.2f}). Keep it as a go-to when the units come."
        )
    low_tier = [g for g in games if g["comp"] and g["comp"]["tier"] in ("C", "D")]
    low_avg = _avg([g["placement"] for g in low_tier])
    if len(low_tier) >= 3 and len(low_tier) / n >= 0.3 and low_avg > summary["avg_placement"]:
        out.append(
            f"{len(low_tier)} of your games were on C or D tier comps "
            f"(average {_avg([g['placement'] for g in low_tier]):.2f}): the S and A comps are more forgiving."
        )
    if summary["item_games"] >= 3 and summary["item_match"] is not None and summary["item_match"] < 1.5:
        out.append(
            f"Your carry held {summary['item_match']:.1f} of the meta's top 3 items on average: "
            "check each comp's item table before you slam."
        )
    return out


def save_me(report: dict, path: Path) -> None:
    save_json(report, path)


def load_me(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
