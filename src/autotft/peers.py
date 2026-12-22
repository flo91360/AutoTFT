"""The reference players: which habits are rare among the Diamond+ players AutoTFT follows.

The games behind the stats hold many games of the same players. Each of these players is read
exactly like you are on My games, which gives the coach two things:

* a cut per habit: the gap that only 1 of them in 10 goes beyond. A tip shows past it;
* a check of the whole coach: any tip that more than 1 in 10 of them would get is silenced,
  whatever rule it follows. Such a tip describes the game, not your mistakes.

Finished games only, and nothing about any player is shown or kept but these averages.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter
from collections.abc import Collection, Iterable, Sequence

from autotft.coach import HABITS, coach_tips, off_meta_share, read_habit
from autotft.me import by_comp
from autotft.places import PLAYERS, Places

PEER_GAMES = 10  # games of a player before their habits say something
MIN_PEERS = 30  # players before their distribution does; the coach's own cuts stand in until then
RARE = 0.1  # a tip shows only when fewer than this share of them would get it


def regular_players(boards: Iterable, match_ids: Collection[str] | None = None) -> set[str]:
    """The players with at least PEER_GAMES of these boards (of ``match_ids`` when given)."""
    counts = Counter(b.puuid for b in boards if match_ids is None or b.match_id in match_ids)
    return {puuid for puuid, games in counts.items() if puuid and games >= PEER_GAMES}


def _cut(values: Sequence[float], worse: int) -> float:
    """The value that fewer than RARE of ``values`` go beyond."""
    ordered = sorted(values, reverse=worse > 0)  # the worst first
    return ordered[math.ceil(RARE * len(ordered)) - 1]


def peer_profile(players: Sequence[Sequence[dict]], base: dict, comps: Sequence[dict], places: Places = PLAYERS) -> dict:
    """The coach's cuts from the My games rows of each reference player; {} with too few players."""
    players = [games for games in players if len(games) >= PEER_GAMES]
    if len(players) < MIN_PEERS:
        return {}
    cuts, usual = {}, {}
    for habit in HABITS:
        gaps = [r.gap for games in players if (r := read_habit(games, base, habit)) is not None]
        if len(gaps) >= MIN_PEERS:
            cuts[habit.key] = round(_cut(gaps, habit.worse), 6)
            usual[habit.key] = round(statistics.median(gaps), 6)
    off_meta = [off_meta_share(games) for games in players]
    cuts["off_meta"], usual["off_meta"] = round(_cut(off_meta, 1), 6), round(statistics.median(off_meta), 6)
    profile = {"players": len(players), "cuts": cuts, "usual": usual}
    shares = tip_shares(players, {**base, "players": profile}, comps, places)
    profile["too_common"] = sorted(key for key, share in shares.items() if share >= RARE)
    return profile


def tip_shares(
    players: Sequence[Sequence[dict]], base: dict, comps: Sequence[dict], places: Places = PLAYERS
) -> dict[str, float]:
    """The share of these players who would get each of the coach's tips."""
    by_id = {c["id"]: c for c in comps}
    seen: Counter[str] = Counter()
    for games in players:
        seen.update({tip["key"] for tip in coach_tips(games, base, by_comp(games, by_id, places), places)})
    return {key: n / len(players) for key, n in seen.items()}
