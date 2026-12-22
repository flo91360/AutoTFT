"""Double Up: which comps do well together on one team, from finished Double Up games.

Riot gives each player of a Double Up game a place from 1 to 8; the two partners of a team
hold two places next to each other, so the team's place is ``(place + 1) // 2``: 1 to 4.
Each team of a game whose two boards both match a comp of the tier list gives one pair of
comps and the place that team finished. Static data from finished games only: nothing here
reads a game in progress.

There are hundreds of pairs and a dozen teams on each: listed by plain average, the best ones
are the lucky ones (measured on the audit's games: 2.0 on the games that picked them, 2.5 on the
others, no better than the average team). So a pair's place starts from the strength of its two
comps, moves with its own games as far as pairs are seen to differ from that, and is listed only
when it is surely better than the average team.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.meta.comps import match_comp

MIN_PAIR_GAMES = 10  # teams on a pair of comps before it can be listed
SURE = 1.645  # standard errors that leave 1 chance in 20 of being wrong
PARTNERS_SHOWN = 6  # partner comps listed on a comp sheet
AVERAGE_TEAM_PLACE = 2.5
TEAM_PLACE_VARIANCE = 1.25  # of a place from 1 to 4


def team_place(placement: int) -> int:
    """Riot's place of a player in Double Up (1-8) to their team's place (1-4)."""
    return (int(placement) + 1) // 2


def _true_spread(gaps: Iterable[tuple[float, int]]) -> float:
    """How far apart the real averages are (their variance), from ``(gap, games)`` of each group:
    what is left of the gaps once the luck of so few games is taken out."""
    gaps = list(gaps)
    weight = sum(n * n for _, n in gaps)
    seen = sum(n * n * gap * gap for gap, n in gaps) - TEAM_PLACE_VARIANCE * sum(n for _, n in gaps)
    return max(0.0, seen / weight) if weight else 0.0


def _pulled(places: Sequence[int], expected: float, spread: float) -> tuple[float, float, float]:
    """The likely average of a group: its own, pulled to the expected one the fewer its games.
    Returns it with the variance left and the weight of the group's own games."""
    noise = TEAM_PLACE_VARIANCE / len(places)
    weight = spread / (spread + noise)
    return expected + weight * (statistics.fmean(places) - expected), spread * (1 - weight), weight


def duo_stats(
    boards: Sequence[Board],
    comps: Sequence[dict],
    gamedata: GameData | None,
    teams: Mapping[tuple[str, str], int],
) -> dict:
    """``{"teams": n, "comps": {comp_id: {"team_avg", "games", "top2_rate", "partners": [...]}}}``.

    ``partners`` lists the comps that surely make a better team than average with this one, best
    first, each with ``id``, ``name``, ``tier``, ``games``, ``team_avg`` and ``margin``."""
    comp_of: dict[tuple[str, str], dict | None] = {}
    by_team: dict[tuple[str, int], list[Board]] = defaultdict(list)
    for board in boards:
        team = teams.get((board.match_id, board.puuid))
        if team is None:
            continue
        by_team[(board.match_id, team)].append(board)
        comp_of[(board.match_id, board.puuid)] = match_comp(board, comps, gamedata)
    own: dict[str, list[int]] = defaultdict(list)
    pairs: dict[tuple[str, str], list[int]] = defaultdict(list)
    for members in by_team.values():
        if len(members) != 2:
            continue
        place = team_place(min(b.placement for b in members))
        found = [comp["id"] for b in members if (comp := comp_of[(b.match_id, b.puuid)])]
        for comp_id in found:
            own[comp_id].append(place)
        if len(found) == 2:
            pairs[tuple(sorted(found))].append(place)

    average = AVERAGE_TEAM_PLACE
    spread = _true_spread((statistics.fmean(p) - average, len(p)) for p in own.values())
    strength = {comp_id: _pulled(places, average, spread) for comp_id, places in own.items()}
    expected = {(a, b): strength[a][0] + strength[b][0] - average for a, b in pairs}
    pair_spread = _true_spread((statistics.fmean(p) - expected[pair], len(p)) for pair, p in pairs.items())
    by_id = {c["id"]: c for c in comps}
    partners: dict[str, list[dict]] = defaultdict(list)
    for (a, b), places in pairs.items():
        if len(places) < MIN_PAIR_GAMES:
            continue
        likely, left, weight = _pulled(places, expected[(a, b)], pair_spread)
        both = (strength[a][1] + strength[b][1]) * (2 if a == b else 1)
        error = math.sqrt(left + (1 - weight) ** 2 * both)
        if likely + SURE * error >= average:
            continue
        for comp_id, other in {(a, b), (b, a)}:
            partners[comp_id].append(
                {
                    "id": other,
                    "name": by_id[other]["name"],
                    "tier": by_id[other].get("tier"),
                    "games": len(places),
                    "team_avg": round(likely, 2),
                    "margin": round(1.96 * error, 2),
                }
            )
    out = {
        comp_id: {
            "games": len(places),
            "team_avg": round(statistics.fmean(places), 2),
            "top2_rate": round(sum(p <= 2 for p in places) / len(places), 3),
            "partners": sorted(partners[comp_id], key=lambda p: (p["team_avg"], -p["games"]))[:PARTNERS_SHOWN],
        }
        for comp_id, places in own.items()
    }
    return {"teams": sum(map(len, pairs.values())), "min_games": MIN_PAIR_GAMES, "average": average, "comps": out}
