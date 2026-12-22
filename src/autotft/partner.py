"""Double Up for two: your partner's board next to yours, and how the two of you do together.

Riot gives both players of a team the same ``partner_group_id``. Measured on the 3,664 teams of
the games collected in December 2026:

* both boards count the same for the team's place: the larger one's worth in gold goes with it as
  much (-0.50) as the smaller one's (-0.47), and their sum a little more (-0.53);
* fielding the same champions as your partner costs nothing: with none, one, two or three in
  common, teams end 2.50, 2.54, 2.45 and 2.51 on average.

So the pages show both boards with what usual boards are worth at the same round, and the champions
you shared without calling them a mistake. Finished games only.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence

from autotft.gamedata.models import GameData
from autotft.meta.boards import Board
from autotft.places import TEAMS, Places

TEAMS_MEASURED = 3664
MIN_TOGETHER = 3  # games with the same partner before telling how you do together
SHORT = 0.85  # a board worth less than this share of the usual ones at its round is a short one
COMPS_SHOWN = 6
# What the two boards are compared on: the game row's field, its label, the digits shown.
BOARD_LINES = (
    ("value", "Board value", 0),
    ("level", "Level", 1),
    ("items", "Completed items", 1),
    ("big_twostars", "4- and 5-cost at 2 stars", 1),
)


def partner_of(participants: Sequence[dict], me: dict) -> dict | None:
    """The other player of your team in a finished Double Up game; ``None`` in a ranked one."""
    team = me.get("partner_group_id")
    if not isinstance(team, int):
        return None
    return next((p for p in participants if p is not me and p.get("partner_group_id") == team), None)


def _stars(board: Board, gamedata: GameData | None) -> dict[str, int]:
    stars: dict[str, int] = {}
    for unit in board.units:
        if gamedata is None or gamedata.is_playable(unit.character_id):
            stars[unit.character_id] = max(unit.stars, stars.get(unit.character_id, 0))
    return stars


def shared_champions(mine: Board, theirs: Board, gamedata: GameData | None) -> list[dict]:
    """The champions both final boards had, the most expensive first, with the stars each had."""
    a, b = _stars(mine, gamedata), _stars(theirs, gamedata)
    both = sorted(a.keys() & b.keys(), key=lambda c: (-(gamedata.champion_cost(c) if gamedata else 0), c))
    return [
        {"id": c, "name": gamedata.champion_name(c) if gamedata else c, "mine": a[c], "theirs": b[c]} for c in both
    ]


# -- over your games -------------------------------------------------------------
def _measure(row: dict, metric: str) -> float | None:
    return row.get(metric) if metric in ("value", "level") else (row.get("metrics") or {}).get(metric)


def _mean(values: Sequence[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return round(statistics.fmean(known), 2) if known else None


def _results(games: Sequence[dict], places: Places) -> dict:
    ended = [g["place"] for g in games]
    return {
        "games": len(games),
        "avg_placement": round(statistics.fmean(ended), 2),
        "top4_rate": round(sum(p <= places.top for p in ended) / len(ended), 3),
    }


def together(games: Sequence[dict], stats: dict, places: Places = TEAMS) -> dict | None:
    """How you do with the partner you play the most with: both boards against each other and
    against the boards out at the same rounds, the comps they end on, the pairs of comps you played
    twice or more, and the champions you both field. ``None`` below MIN_TOGETHER games with them."""
    by_partner: dict[str, list[dict]] = defaultdict(list)
    for game in games:
        if game.get("partner"):
            by_partner[game["partner"]["id"]].append(game)
    regular = sorted((g for g in by_partner.values() if len(g) >= MIN_TOGETHER), key=len, reverse=True)
    if not regular:
        return None
    played = regular[0]
    rounds = stats.get("round_baseline") or {}
    lines = []
    for metric, label, digits in BOARD_LINES:
        usual = [(rounds.get(str(g.get("last_round"))) or {}).get(metric) for g in played]
        lines.append(
            {
                "label": label,
                "digits": digits,
                "mine": _mean([_measure(g, metric) for g in played]),
                "theirs": _mean([_measure(g["partner"], metric) for g in played]),
                "usual": _mean(usual),
            }
        )
    # In the games that went wrong, whose board was short.
    bad = {"games": 0, "mine": 0, "theirs": 0}
    for game in played:
        usual = (rounds.get(str(game.get("last_round"))) or {}).get("value")
        if game["place"] > places.top and usual:
            bad["games"] += 1
            bad["mine"] += game["value"] < usual * SHORT
            bad["theirs"] += game["partner"]["value"] < usual * SHORT
    gaps = [g["value"] - g["partner"]["value"] for g in played]
    gap, margin = statistics.fmean(gaps), 1.96 * statistics.pstdev(gaps) / math.sqrt(len(gaps))

    advised = (stats.get("duo") or {}).get("comps") or {}
    theirs: dict[str, list[dict]] = defaultdict(list)
    pairs: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for game in played:
        if comp := game["partner"]["comp"]:
            theirs[comp["id"]].append(game)
            if game["comp"]:
                pairs[(game["comp"]["id"], comp["id"])].append(game)
    comps = [
        {
            **rows[0]["partner"]["comp"],
            **_results(rows, places),
            "with": (advised.get(comp_id) or {}).get("partners", [])[:2],
        }
        for comp_id, rows in theirs.items()
    ]
    twice = [
        {"mine": rows[0]["comp"], "theirs": rows[0]["partner"]["comp"], **_results(rows, places)}
        for rows in pairs.values()
        if len(rows) >= 2
    ]
    shared = Counter(name for g in played for name in g["partner"]["shared"])
    return {
        "name": played[0]["partner"]["name"],
        **_results(played, places),
        "lines": lines,
        "gap": round(gap, 1),
        "margin": round(margin, 1),
        "sure": abs(gap) > margin,
        "bad": bad,
        "smaller": {"mine": sum(x < 0 for x in gaps), "theirs": sum(x > 0 for x in gaps)},
        "comps": sorted(comps, key=lambda c: (-c["games"], c["avg_placement"]))[:COMPS_SHOWN],
        "pairs": sorted(twice, key=lambda p: (-p["games"], p["avg_placement"]))[:COMPS_SHOWN],
        "shared": [(name, n) for name, n in shared.most_common(COMPS_SHOWN) if n >= 2],
        "shared_games": sum(bool(g["partner"]["shared"]) for g in played),
        "others": [{"name": rows[0]["partner"]["name"], **_results(rows, places)} for rows in regular[1:]],
    }
