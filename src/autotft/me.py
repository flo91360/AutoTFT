"""My games: the player's own recent ranked games, each matched to a meta comp and compared.

Post-game analysis only, as Riot's TFT policy encourages: nothing here looks at a game
in progress. The games come from TFT-MATCH-V1 once they are over.
"""

from __future__ import annotations

import json
import logging
import statistics
import threading
from collections import defaultdict
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from autotft.charts import progress
from autotft.config import APEX_TIERS, DIVISION_TIERS, DOUBLE_UP, LEAGUE_QUEUES, MODES, SOLO
from autotft.gamedata.models import GameData
from autotft.coach import coach_strengths, coach_tips, next_game_focus, participant_metrics
from autotft.meta.boards import Board, parse_participant
from autotft.meta.builds import find_comp
from autotft.meta.comps import find_carry, item_count, match_comp
from autotft.meta.stats import margin95
from autotft.gamesheet import board_value
from autotft.habits import best_games, session_report
from autotft.riot.client import RiotApiError, RiotClient
from autotft.riot.routing import region_for

log = logging.getLogger(__name__)

RECENT_GAMES = 30  # the summary and the coach read your latest games: habits change
PAGE_SIZE = 50  # match ids per request when walking back through your history
MAX_HISTORY = 1000  # games kept, at most
RANKED_QUEUE = LEAGUE_QUEUES[SOLO]
# Each mode's LP history in the games cache: Double Up has its own ladder.
HISTORY_KEYS = {SOLO: "lp_history", DOUBLE_UP: "lp_history_doubleup"}
# Bump when the saved report changes shape: an older report is rebuilt from the local games, the page
# never renders a report its template does not know.
REPORT_VERSION = 3
MY_GAMES_LOCK = threading.Lock()  # the update, the game watcher and the page all write the My games files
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


async def fetch_my_games(
    client: RiotClient,
    riot_id: str,
    platform: str,
    cache: dict,
    *,
    count: int = RECENT_GAMES,
    max_games: int = MAX_HISTORY,
    set_number: int | None = None,
) -> dict:
    """Every game of the account in the current set, the newest first, and a snapshot of its rank.

    Games already in ``cache`` are kept and not fetched again, so the history grows past the
    latest ``count`` games. The walk back stops at a page of ids it already has (a refresh costs
    one request when nothing new was played) and at the first game of an earlier set than
    ``set_number``, as the ids come newest first. The rank (tier, LP, wins and losses) is read
    after the games: one snapshot per change, to tell the LP each game won or lost.
    """
    name, tag = split_riot_id(riot_id)
    region = region_for(platform)
    account = await client.account_by_riot_id(region, name, tag)
    if not account:
        raise RiotIdError(f"No Riot account named {riot_id}")
    puuid = account["puuid"]
    same = cache.get("puuid") == puuid
    known: dict = dict(cache.get("matches", {})) if same else {}
    matches = dict(known)
    start = 0
    older_set = False
    while start < max_games and not older_set:
        size = min(max(count, PAGE_SIZE) if start == 0 else PAGE_SIZE, max_games - start)
        batch = await client.match_ids(region, puuid, count=size, start=start)
        for match_id in batch:
            if match_id in matches:
                continue
            match = await client.match(region, match_id)
            if not match:
                continue
            game_set = (match.get("info") or {}).get("tft_set_number")
            if set_number and game_set and game_set < set_number:
                older_set = True  # every game after this one is older still
                break
            matches[match_id] = match
        if len(batch) < size or all(i in known for i in batch):
            break  # the end of the history, or games AutoTFT already has
        start += len(batch)
    newest = sorted(matches.items(), key=lambda kv: -int((kv[1].get("info") or {}).get("game_datetime") or 0))
    matches = dict(newest[:max_games])
    histories = {key: list(cache.get(key, [])) if same else [] for key in HISTORY_KEYS.values()}
    try:
        entries = await client.league_by_puuid(platform, puuid)
    except RiotApiError as exc:  # the games still count without the rank
        log.warning("Rank not read: %s", exc)
        entries = []
    for mode, key in HISTORY_KEYS.items():
        record_rank(histories[key], entries, queue=LEAGUE_QUEUES[mode])
    lobby_ranks = dict(cache.get("lobby_ranks") or {}) if same else {}
    await read_lobby_ranks(client, platform, puuid, matches, lobby_ranks)
    return {
        "riot_id": f"{account.get('gameName', name)}#{account.get('tagLine', tag)}",
        "puuid": puuid,
        "platform": platform,
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "matches": matches,
        **histories,
        "lobby_ranks": {m: r for m, r in lobby_ranks.items() if m in matches},
    }


LOBBY_GAMES_PER_REFRESH = 10  # 7 requests a game: the newest games first, the rest at later refreshes


async def read_lobby_ranks(
    client: RiotClient, platform: str, puuid: str, matches: dict, lobby_ranks: dict, *, limit: int = LOBBY_GAMES_PER_REFRESH
) -> int:
    """The rank of the 7 other players of each finished game, read after the game (their rank of
    today, not of that day): ``lobby_ranks[match_id]`` lists their ladder points, ``None`` for an
    unranked player. Up to ``limit`` games per call, newest first. Returns how many were read."""
    todo = sorted(
        (m for m in matches if m not in lobby_ranks),
        key=lambda m: -int((matches[m].get("info") or {}).get("game_datetime") or 0),
    )[:limit]
    seen: dict[str, int | None] = {}
    done = 0
    for match_id in todo:
        others = [p for p in (matches[match_id].get("metadata") or {}).get("participants") or [] if p != puuid]
        points: list[int | None] = []
        try:
            for other in others:
                if other not in seen:
                    entries = await client.league_by_puuid(platform, other)
                    entry = next((e for e in entries if e.get("queueType") == RANKED_QUEUE), None)
                    seen[other] = ladder_points(entry.get("tier"), entry.get("rank"), entry.get("leaguePoints")) if entry else None
                points.append(seen[other])
        except RiotApiError as exc:  # the next refresh tries again
            log.warning("Lobby ranks not read: %s", exc)
            break
        lobby_ranks[match_id] = {"points": points, "read_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        done += 1
    return done


MIN_LOBBY_RANKS = 4  # fewer ranked players in the lobby: no average shown


def points_label(points: float | None) -> str | None:
    """Ladder points back to a rank: 2350 -> "Platinum II", 2950 -> "Master+ 150 LP"."""
    if points is None:
        return None
    if points >= 2800:
        return f"Master+ {round(points - 2800)} LP"
    points = max(points, 0)
    tier = DIVISION_TIERS[len(DIVISION_TIERS) - 1 - min(int(points // 400), len(DIVISION_TIERS) - 1)]
    division = ("IV", "III", "II", "I")[min(int(points % 400 // 100), 3)]
    return f"{tier.title()} {division}"


def lobby_rank(entry: dict | None) -> dict | None:
    """The average rank of a game's other players, when enough of them are ranked."""
    known = [p for p in (entry or {}).get("points") or [] if isinstance(p, (int, float))]
    if len(known) < MIN_LOBBY_RANKS:
        return None
    average = sum(known) / len(known)
    return {"points": round(average), "label": points_label(average), "known": len(known),
            "players": len((entry or {}).get("points") or [])}


def lobby_split(games: Sequence[dict]) -> dict | None:
    """Your average place in the stronger half of your lobbies against the weaker half."""
    rated = sorted((g for g in games if g.get("lobby_rank")), key=lambda g: g["lobby_rank"]["points"])
    if len(rated) < 8:
        return None
    half = len(rated) // 2
    weak, strong = rated[:half], rated[-half:]
    avg = lambda rows: round(sum(g["placement"] for g in rows) / len(rows), 2)  # noqa: E731
    return {
        "games": len(rated),
        "weaker": {"avg_placement": avg(weak), "label": points_label(sum(g["lobby_rank"]["points"] for g in weak) / half)},
        "stronger": {"avg_placement": avg(strong), "label": points_label(sum(g["lobby_rank"]["points"] for g in strong) / half)},
    }


async def latest_game_is_new(client: RiotClient, riot_id: str, platform: str, cache: dict) -> bool:
    """Whether the account finished a game AutoTFT has not fetched yet: one cheap request.

    TFT-MATCH-V1 lists a game only once it is over, so this never looks at a game in progress.
    """
    puuid = cache.get("puuid")
    if not puuid or (cache.get("riot_id") or "").casefold() != riot_id.strip().casefold():
        return True  # first fetch, or another account: let the full refresh find out
    ids = await client.match_ids(region_for(platform), puuid, count=1)
    return bool(ids) and ids[0] not in (cache.get("matches") or {})


async def refresh_rank(client: RiotClient, platform: str, cache: dict) -> bool:
    """Read the rank again and keep a snapshot in ``cache`` if it moved; ``True`` when it did.

    Riot's league data can lag a minute or two behind the match, so the watcher reads it again
    after a game to pin the LP on that game.
    """
    puuid = cache.get("puuid")
    if not puuid:
        return False
    entries = await client.league_by_puuid(platform, puuid)
    moved = False
    for mode, key in HISTORY_KEYS.items():
        history = cache.setdefault(key, [])
        before = len(history)
        record_rank(history, entries, queue=LEAGUE_QUEUES[mode])
        moved |= len(history) > before
    return moved


# -- rank and LP ---------------------------------------------------------------
def ladder_points(tier: str | None, division: str | None, lp: int | None) -> int | None:
    """One number for a rank, 100 per division: Iron IV 0 LP is 0, Master 0 LP is 2800.

    Only to tell how many LP a game moved, across promotions; it is the official LP, not a rating.
    """
    tier = (tier or "").upper()
    if tier in APEX_TIERS:
        return 2800 + int(lp or 0)
    if tier not in DIVISION_TIERS:
        return None
    from_bottom = len(DIVISION_TIERS) - 1 - DIVISION_TIERS.index(tier)
    divisions = {"IV": 0, "III": 1, "II": 2, "I": 3}
    return from_bottom * 400 + divisions.get((division or "").upper(), 0) * 100 + int(lp or 0)


def record_rank(
    history: list[dict], entries: list[dict], *, now: datetime | None = None, queue: str = RANKED_QUEUE
) -> dict | None:
    """Add the ``queue`` entry (ranked TFT by default) to ``history`` when it changed since the last
    snapshot; returns it."""
    entry = next((e for e in entries if e.get("queueType") == queue), None)
    if entry is None:
        return None
    snapshot = {
        "at": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "tier": entry.get("tier"),
        "division": entry.get("rank"),
        "lp": int(entry.get("leaguePoints") or 0),
        "games": int(entry.get("wins") or 0) + int(entry.get("losses") or 0),
    }
    last = history[-1] if history else None
    keys = ("tier", "division", "lp", "games")
    if last is None or any(last.get(k) != snapshot[k] for k in keys):
        history.append(snapshot)
    return snapshot


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def lp_by_match(history: Sequence[dict], ranked: Sequence[tuple[str, int]]) -> dict[str, int]:
    """LP won or lost by each game, when exactly one ranked game ended between two snapshots.

    ``ranked``: ``(match_id, end_ms)`` of the ranked games. With several games between two
    snapshots (AutoTFT was closed), the change is not split between them.
    """
    out: dict[str, int] = {}
    for before, after in zip(history, history[1:]):
        if after.get("games", 0) - before.get("games", 0) != 1:
            continue
        a, b = ladder_points(before["tier"], before["division"], before["lp"]), ladder_points(
            after["tier"], after["division"], after["lp"]
        )
        if a is None or b is None:
            continue
        lo, hi = _ms(before["at"]), _ms(after["at"])
        inside = [m for m, end in ranked if lo < end <= hi]
        if len(inside) == 1:
            out[inside[0]] = b - a
    return out


# -- analysis ------------------------------------------------------------------
def _carry_items(board: Board, comp: dict | None, gamedata: GameData | None) -> tuple[str | None, list[str]]:
    """The unit to judge items on (the comp's carry if fielded, else the board's) and its items."""
    wanted = comp["carry"]["id"] if comp and comp.get("carry") else None
    holder = wanted if wanted and any(u.character_id == wanted for u in board.units) else find_carry(board, gamedata)
    for unit in board.units:
        if unit.character_id == holder:
            items = [i for i in unit.items if gamedata is None or gamedata.item_kind(i) not in ("component", "emblem")]
            return holder, items
    return holder, []


def best_build_match(comp: dict | None, holder: str | None, items: Sequence[str], gamedata: GameData | None) -> int | None:
    """Items of the comp's best full build (S1) your carry held, out of 3; None without a build."""
    builds = ((comp or {}).get("carry") or {}).get("builds") or []
    if not builds or holder != comp["carry"]["id"]:
        return None
    best = {i["id"] for i in builds[0]["items"]}
    return len(best & set(items))


def level_reference(stats: dict) -> dict[int, float]:
    """The reference players' average final level at each place; the stats band's when unknown."""
    coach_base = stats.get("coach_baseline") or {}
    return {int(k): v["level"] for k, v in coach_base.items() if k.isdigit() and v.get("level")} or {
        int(k): v for k, v in (stats.get("level_baseline") or {}).items()
    }


def analyze_my_games(my_games: dict, stats: dict, gamedata: GameData | None, mode: str = SOLO) -> dict:
    """The report of one mode's games (ranked or Double Up), against that mode's stats only."""
    puuid = my_games.get("puuid")
    queue_id = MODES[mode]
    comps = stats.get("comps", [])
    by_id = {c["id"]: c for c in comps}
    ref = stats.get("coach_ref") or "Diamond+"
    baseline = level_reference(stats)
    names = {c["id"]: c for c in comps}

    games = []
    ended: list[tuple[str, int]] = []
    for match_id, match in (my_games.get("matches") or {}).items():
        info = match.get("info") or {}
        if info.get("queue_id", info.get("queueId")) != queue_id:
            continue
        started = int(info.get("game_datetime") or 0)
        ended.append((match_id, started + int(float(info.get("game_length") or 0) * 1000)))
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
                "played_at": datetime.fromtimestamp(started / 1000, timezone.utc).isoformat(timespec="minutes"),
                "placement": board.placement,
                "team_place": (board.placement + 1) // 2 if mode == DOUBLE_UP else None,
                "level": board.level,
                "level_delta": round(level_delta, 2) if level_delta is not None else None,
                "last_round": raw.get("last_round"),
                "comp": {k: comp[k] for k in ("id", "name", "tier", "avg_placement")} if comp else None,
                "carry": (gamedata.champion_name(holder) if gamedata else holder) if holder else None,
                "carry_items": [gamedata.item_name(i) if gamedata else i for i in items],
                "meta_items": [i["name"] for i in comp["carry"]["items"][:3]] if comp and comp.get("carry") else [],
                "item_match": item_match,
                "best_build": best_build_match(comp, holder, items, gamedata),
                "value": board_value(board, gamedata),
                "metrics": participant_metrics(raw, gamedata),
                "lp_delta": None,
                "lobby_rank": lobby_rank((my_games.get("lobby_ranks") or {}).get(match_id)),
            }
        )
    history = my_games.get(HISTORY_KEYS[mode]) or []
    deltas = lp_by_match(history, ended)
    rounds = stats.get("round_baseline") or {}
    for game in games:
        game["lp_delta"] = deltas.get(game["match_id"])
        game["loss_kind"] = loss_kind(game, rounds)
    games.sort(key=lambda g: g["played_at"], reverse=True)
    recent = games[:RECENT_GAMES]
    summary = summarize(recent)
    recent_comps = by_comp(recent, by_id)
    held_back: list[str] = []
    tips = coach_tips(recent, stats.get("coach_baseline"), recent_comps, ref=ref, held_back=held_back)
    comps_report = by_comp(games, by_id)
    now = datetime.now(timezone.utc)
    plan = my_games.get("week_plan")
    # A new plan each Monday, kept all week; an empty one (the meta was not known yet) is redone.
    plan = follow_plan(plan, comps)
    if not plan or plan.get("week") != week_of(now) or not plan.get("comps"):
        plan = make_week_plan(comps_report, stats, summary, now)
    return {
        "version": REPORT_VERSION,
        "mode": mode,
        "riot_id": my_games.get("riot_id"),
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "set_number": stats.get("set_number"),
        "games": games,
        "summary": summary,
        "history": summarize(games),
        "by_comp": comps_report,
        "week_plan": plan,
        "losses": loss_profile(recent),
        "lobby_split": lobby_split(games),
        "sessions": session_report(games),
        "best_games": best_games(games),
        "progress": progress(games, history),
        "week": week_review(plan, games),
        "rank": rank_card(history, recent),
        "coach_ref": ref,
        "insights": insights(recent, summary, recent_comps, names, ref=ref),
        "coach": tips,
        "coach_held_back": held_back,
        "focus": next_game_focus(tips, games),
        "strengths": coach_strengths(recent, stats.get("coach_baseline"), ref=ref),
    }


def rank_card(history: Sequence[dict], recent: Sequence[dict]) -> dict | None:
    """The latest rank, and the LP won or lost over the recent games AutoTFT could tell."""
    if not history:
        return None
    last = history[-1]
    known = [g["lp_delta"] for g in recent if g.get("lp_delta") is not None]
    first = history[0]
    a = ladder_points(first["tier"], first["division"], first["lp"])
    b = ladder_points(last["tier"], last["division"], last["lp"])
    return {
        "tier": last["tier"],
        "division": None if (last["tier"] or "").upper() in APEX_TIERS else last["division"],
        "lp": last["lp"],
        "at": last["at"],
        "recent_lp": sum(known) if known else None,
        "recent_lp_games": len(known),
        "since": first["at"],
        "since_lp": b - a if a is not None and b is not None else None,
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
        **_team_summary(games),
    }


def _team_summary(games: Sequence[dict]) -> dict:
    """Double Up: the team's place (1 to 4), how often the team made top 2 and won."""
    teams = [g["team_place"] for g in games if g.get("team_place")]
    if not teams:
        return {}
    return {
        "team_avg": _avg(teams),
        "team_top2_rate": round(sum(t <= 2 for t in teams) / len(teams), 3),
        "team_win_rate": round(sum(t == 1 for t in teams) / len(teams), 3),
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
        lp = [g["lp_delta"] for g in members if g.get("lp_delta") is not None]
        places = [g["placement"] for g in members]
        margin = round(margin95(places), 2)
        oldest_first = places[::-1]
        half = len(oldest_first) // 2
        # Getting better on it: the recent half's average against the older half's (negative is better).
        trend = round(_avg(oldest_first[half:]) - _avg(oldest_first[:half]), 2) if half >= 3 else None
        best = [g["best_build"] for g in members if g.get("best_build") is not None]
        builds = ((comp.get("carry") or {}).get("builds") or []) if isinstance(comp, dict) else []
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
                "lp": sum(lp) if lp else None,
                "lp_games": len(lp),
                "margin": margin,
                "trend": trend,
                "best_build_match": _avg(best),
                "best_build": [i["name"] for i in builds[0]["items"]] if builds else [],
                "mastery": mastery(len(members), mine, comp["avg_placement"], margin),
            }
        )
    rows.sort(key=lambda r: (-r["games"], r["my_avg"]))
    return rows


STAGE_4_ROUND = 19  # Riot's round count: stage 1 has 4 rounds, the next ones 7 each; 4-1 is the 19th
LOSS_KINDS = {
    "early": "out before stage 4",
    "weaker": "weaker board than the players out at the same round",
    "late": "a fair board, beaten in the late game",
}


def loss_kind(game: dict, round_baseline: dict) -> str | None:
    """Why a game outside the top 4 went wrong: out early, a weaker board than the players out at
    the same round, or a fair board beaten late. None for a top 4 or without the end round."""
    if game["placement"] <= 4:
        return None
    last_round = int(game.get("last_round") or 0)
    if not last_round:
        return None
    if last_round < STAGE_4_ROUND:
        return "early"
    same = round_baseline.get(str(last_round))
    if same and same.get("value") and game.get("value") is not None and game["value"] < same["value"] * 0.85:
        return "weaker"
    if same and same.get("level") and game.get("level") and game["level"] < same["level"] - 0.75:
        return "weaker"
    return "late" if same else None


def loss_profile(games: Sequence[dict]) -> dict | None:
    """Where the bottom-4 games went wrong, as shares: early, weaker board, or late."""
    bottom = [g for g in games if g["placement"] > 4]
    kinds = [g["loss_kind"] for g in bottom if g.get("loss_kind")]
    if not kinds:
        return None
    counts = {kind: kinds.count(kind) for kind in LOSS_KINDS}
    worst = max(counts, key=counts.get)
    return {
        "games": len(kinds),
        "unread": len(bottom) - len(kinds),
        "counts": counts,
        "labels": LOSS_KINDS,
        "worst": worst,
    }


MASTERY_GAMES = 5


def mastery(games: int, mine: float, meta: float, margin: float) -> str:
    """"mastered": at least as good as the meta on it with a margin that rules out luck;
    "solid": as good as the meta; "learning": below it or too few games to say."""
    if games < MASTERY_GAMES:
        return "learning"
    if mine + margin <= meta + 0.5:
        return "mastered"
    if mine <= meta:
        return "solid"
    return "learning"


# -- the week's plan -------------------------------------------------------------
PLAN_COMPS = 3


def week_of(moment: datetime) -> str:
    year, week, _ = moment.isocalendar()
    return f"{year}-W{week:02d}"


def follow_plan(plan: dict | None, comps: Sequence[dict]) -> dict | None:
    """The saved plan with its comps as the tier list knows them now: a comp renamed or put together
    with another one since Monday stays in the plan, once. One gone from the tier list keeps its line."""
    if not plan or not comps:
        return plan
    kept: dict[str, dict] = {}
    for pick in plan.get("comps") or []:
        comp = find_comp(comps, pick.get("id"))
        pick = {**pick, "id": comp["id"], "name": comp["name"], "tier": comp["tier"]} if comp else pick
        kept.setdefault(pick["id"], pick)
    return {**plan, "comps": list(kept.values())}


def make_week_plan(by_comp_rows: Sequence[dict], stats: dict, summary: dict, now: datetime) -> dict:
    """Two or three comps to master this week: strong in the meta (S, A, B) and working for you
    first, then the meta's best comps you have not learned yet. Plus a number to reach."""
    comps = {c["id"]: c for c in stats.get("comps", [])}
    picks: list[dict] = []
    for row in sorted(by_comp_rows, key=lambda r: (r["diff"], -r["games"])):
        comp = comps.get(row["id"])
        if comp and comp["tier"] in ("S", "A", "B") and row["games"] >= 2 and row["diff"] <= 0.25:
            picks.append({"id": comp["id"], "name": comp["name"], "tier": comp["tier"],
                          "why": f"strong in the meta and it works for you ({row['my_avg']:.2f} over {row['games']} games)"})
        if len(picks) >= 2:
            break
    for comp_id in stats.get("learn_first", []):
        if len(picks) >= PLAN_COMPS:
            break
        comp = comps.get(comp_id)
        if comp and comp["tier"] in ("S", "A") and all(p["id"] != comp_id for p in picks):
            picks.append({"id": comp["id"], "name": comp["name"], "tier": comp["tier"],
                          "why": f"{comp['tier']} tier in the meta ({comp['avg_placement']:.2f}): worth learning"})
    top4 = summary.get("top4_rate")
    goal = max(0.5, round((top4 or 0.45) + 0.05, 2))
    return {"week": week_of(now), "created_at": now.isoformat(timespec="seconds"), "comps": picks, "goal_top4": goal}


def week_review(plan: dict, games: Sequence[dict]) -> dict:
    """How this week's games went against the plan."""
    ids = {c["id"] for c in plan.get("comps", [])}
    week = [g for g in games if week_of(datetime.fromisoformat(g["played_at"])) == plan["week"]]
    on_plan = [g for g in week if g.get("comp") and g["comp"]["id"] in ids]
    places = [g["placement"] for g in week]
    lp = [g["lp_delta"] for g in week if g.get("lp_delta") is not None]
    top4 = round(sum(p <= 4 for p in places) / len(places), 3) if places else None
    return {
        "games": len(week),
        "on_plan": len(on_plan),
        "on_plan_avg": _avg([g["placement"] for g in on_plan]),
        "avg_placement": _avg(places),
        "top4_rate": top4,
        "goal_met": top4 is not None and top4 >= plan["goal_top4"],
        "lp": sum(lp) if lp else None,
    }


def insights(
    games: Sequence[dict], summary: dict, comps: Sequence[dict], names: dict[str, Any], *, ref: str = "Diamond+"
) -> list[str]:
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
            f"You end {-delta:.1f} level below the {ref} players who finish at the same place: "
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


def rebuild_me(
    my_games: dict, stats: dict, gamedata: GameData | None, me_path: Path, cache_path: Path, mode: str = SOLO
) -> dict:
    """Analyse the cached games again (no API call), keep the week's plan, and save the report."""
    plan_key = "week_plan" if mode == SOLO else f"week_plan_{mode}"
    view = {**my_games, "week_plan": my_games.get(plan_key)}
    report = analyze_my_games(view, stats, gamedata, mode)
    if my_games.get(plan_key) != report["week_plan"]:  # the week's plan stays the same all week
        my_games[plan_key] = report["week_plan"]
        save_json(my_games, cache_path)
    save_me(report, me_path)
    return report


def current_me(
    me_path: Path, cache_path: Path, stats: dict | None, gamedata: GameData | None, mode: str = SOLO
) -> dict | None:
    """The saved report, rebuilt from the cached games when an older AutoTFT wrote it.

    A report from an older version lacks fields the page reads; with no games or stats to rebuild it from,
    it is dropped rather than shown half-filled.
    """
    report = load_me(me_path)
    if report is None or report.get("version") == REPORT_VERSION:
        return report
    with MY_GAMES_LOCK:
        report = load_me(me_path)  # the watcher may have just rebuilt it
        if report is None or report.get("version") == REPORT_VERSION:
            return report
        cache = load_cache(cache_path)
        if stats is None or not cache.get("matches"):
            log.warning("My games: the saved report is from an older AutoTFT and no games are cached to rebuild it")
            return None
        log.info("My games: rebuilding the report saved by an older AutoTFT")
        return rebuild_me(cache, stats, gamedata, me_path, cache_path, mode)
