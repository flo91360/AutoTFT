"""Double Up: which comps do well together on one team, from finished Double Up games.

Riot gives each player of a Double Up game a place from 1 to 8; the two partners of a team
hold two places next to each other, so the team's place is ``(place + 1) // 2``: 1 to 4.
Each team of a game whose two boards both match a comp of the tier list gives one pair of
comps and the place that team finished. Static data from finished games only: nothing here
reads a game in progress.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.meta.comps import match_comp
from autotft.meta.stats import margin95

MIN_PAIR_GAMES = 4  # teams on a pair of comps before it is listed
PARTNERS_SHOWN = 6  # partner comps listed on a comp sheet
AVERAGE_TEAM_PLACE = 2.5


def team_place(placement: int) -> int:
    """Riot's place of a player in Double Up (1-8) to their team's place (1-4)."""
    return (int(placement) + 1) // 2


def duo_stats(
    boards: Sequence[Board],
    comps: Sequence[dict],
    gamedata: GameData | None,
    teams: Mapping[tuple[str, str], int],
) -> dict:
    """``{"teams": n, "comps": {comp_id: {"team_avg", "games", "partners": [...]}}}``.

    ``partners`` lists the partner comps of each comp, best team place first, each with
    ``id``, ``name``, ``tier``, ``games``, ``team_avg``, ``top2_rate`` and ``margin``."""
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
    counted = 0
    for members in by_team.values():
        if len(members) != 2:
            continue
        place = team_place(min(b.placement for b in members))
        found = [comp_of[(b.match_id, b.puuid)] for b in members]
        for comp in found:
            if comp:
                own[comp["id"]].append(place)
        a, b = found
        if a and b:
            counted += 1
            pairs[(a["id"], b["id"])].append(place)
            if a["id"] != b["id"]:
                pairs[(b["id"], a["id"])].append(place)
    by_id = {c["id"]: c for c in comps}
    out: dict[str, dict] = {}
    for comp_id, places in own.items():
        partners = []
        for (first, other), team_places in pairs.items():
            if first != comp_id or len(team_places) < MIN_PAIR_GAMES or other not in by_id:
                continue
            partners.append(
                {
                    "id": other,
                    "name": by_id[other]["name"],
                    "tier": by_id[other].get("tier"),
                    "games": len(team_places),
                    "team_avg": round(sum(team_places) / len(team_places), 2),
                    "top2_rate": round(sum(p <= 2 for p in team_places) / len(team_places), 3),
                    "margin": round(margin95(team_places), 2),
                }
            )
        partners.sort(key=lambda p: (p["team_avg"], -p["games"]))
        out[comp_id] = {
            "games": len(places),
            "team_avg": round(sum(places) / len(places), 2),
            "top2_rate": round(sum(p <= 2 for p in places) / len(places), 3),
            "partners": partners[:PARTNERS_SHOWN],
        }
    return {"teams": counted, "min_games": MIN_PAIR_GAMES, "average": AVERAGE_TEAM_PLACE, "comps": out}
