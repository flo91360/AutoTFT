"""Your sessions and your best games, read from your finished games (post-game only).

* Sessions and tilt (M10): games less than SESSION_GAP apart form a session. Your average place by
  the game's rank in its session, by time of day, and right after two bottom 4s in a row.
* What works in your best games (C7): what your top 2s have that your bottom 4s lack.

Every figure comes with its game count and 95% margin, and a line shows only from MIN_ROW_GAMES.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime

from autotft.places import PLAYERS, Places

SESSION_GAP_MIN = 75  # minutes between two game starts that still count as one session
MIN_ROW_GAMES = 5
HOURS = (("Morning", 6, 12), ("Afternoon", 12, 18), ("Evening", 18, 23), ("Night", 23, 6))


def _margin(values: Sequence[float]) -> float:
    if len(values) < 2:
        return 3.5
    return 1.96 * statistics.pstdev(values) / math.sqrt(len(values))


def _row(label: str, ended: Sequence[int], overall: float, places: Places) -> dict:
    avg = statistics.fmean(ended)
    margin = _margin(ended)
    return {
        "label": label,
        "games": len(ended),
        "avg_placement": round(avg, 2),
        "top4_rate": round(sum(p <= places.top for p in ended) / len(ended), 3),
        "delta": round(avg - overall, 2),
        "margin": round(margin, 2),
        "sure": abs(avg - overall) > margin,
    }


def _local(played_at: str) -> datetime:
    """The game's start in this computer's time zone."""
    return datetime.fromisoformat(played_at).astimezone()


def sessions(games: Sequence[dict]) -> list[list[dict]]:
    ordered = sorted(games, key=lambda g: g["played_at"])
    out: list[list[dict]] = []
    for game in ordered:
        start = datetime.fromisoformat(game["played_at"])
        if out and (start - datetime.fromisoformat(out[-1][-1]["played_at"])).total_seconds() <= SESSION_GAP_MIN * 60:
            out[-1].append(game)
        else:
            out.append([game])
    return out


def session_report(games: Sequence[dict], places: Places = PLAYERS) -> dict | None:
    if len(games) < 2 * MIN_ROW_GAMES:
        return None
    overall = statistics.fmean(g["place"] for g in games)
    runs = sessions(games)
    by_rank: dict[str, list[int]] = defaultdict(list)
    after_two: list[int] = []
    for run in runs:
        for i, game in enumerate(run):
            by_rank["1st game" if i == 0 else "2nd game" if i == 1 else "3rd game" if i == 2 else "4th game and later"].append(game["place"])
            if i >= 2 and run[i - 1]["placement"] > 4 and run[i - 2]["placement"] > 4:
                after_two.append(game["place"])
    by_hour: dict[str, list[int]] = defaultdict(list)
    for game in games:
        hour = _local(game["played_at"]).hour
        label = next(name for name, a, b in HOURS if (a <= hour < b if a < b else hour >= a or hour < b))
        by_hour[label].append(game["place"])
    order = ["1st game", "2nd game", "3rd game", "4th game and later"]
    rank_rows = [_row(k, by_rank[k], overall, places) for k in order if len(by_rank[k]) >= MIN_ROW_GAMES]
    hour_rows = [_row(name, by_hour[name], overall, places) for name, _, _ in HOURS if len(by_hour[name]) >= MIN_ROW_GAMES]
    two_losses = f"After two games in a row outside the top {places.top}"
    tilt = _row(two_losses, after_two, overall, places) if len(after_two) >= MIN_ROW_GAMES else None
    advice = None
    if tilt and tilt["sure"] and tilt["delta"] > 0:
        advice = f"{two_losses} your next one goes worse: take a break before queueing again."
    else:
        late = next((r for r in rank_rows if r["label"] == "4th game and later"), None)
        if late and late["sure"] and late["delta"] > 0:
            advice = "Your games go worse from the 4th of a session: stop after three."
    return {
        "sessions": len(runs),
        "games_per_session": round(len(games) / len(runs), 1),
        "overall": round(overall, 2),
        "by_rank": rank_rows,
        "by_hour": hour_rows,
        "tilt": tilt,
        "tilt_games": len(after_two),
        "advice": advice,
    }


# What your top 2s have that your bottom 4s lack.
TRAITS_OF_GAMES = (
    ("level", "Final level", "{:.1f}"),
    ("upgraded", "Share of 2-star units or better", "{:.0%}"),
    ("big_twostars", "2-star 4- and 5-costs", "{:.1f}"),
    ("items", "Completed items", "{:.1f}"),
    ("components", "Unfinished components", "{:.1f}"),
)


def best_games(games: Sequence[dict]) -> dict | None:
    top = [g for g in games if g["placement"] <= 2]
    bottom = [g for g in games if g["placement"] > 4]
    if len(top) < MIN_ROW_GAMES or len(bottom) < MIN_ROW_GAMES:
        return None
    rows = []
    for metric, label, fmt in TRAITS_OF_GAMES:
        a = [g["metrics"][metric] for g in top if metric in g.get("metrics", {})]
        b = [g["metrics"][metric] for g in bottom if metric in g.get("metrics", {})]
        if len(a) < MIN_ROW_GAMES or len(b) < MIN_ROW_GAMES:
            continue
        diff = statistics.fmean(a) - statistics.fmean(b)
        margin = math.sqrt(_margin(a) ** 2 + _margin(b) ** 2)
        rows.append(
            {"label": label, "top": fmt.format(statistics.fmean(a)), "bottom": fmt.format(statistics.fmean(b)),
             "sure": abs(diff) > margin, "diff": round(diff, 3)}
        )
    on_meta = lambda gs: sum(1 for g in gs if g.get("comp")) / len(gs)  # noqa: E731
    rows.append({"label": "Ended on a meta comp", "top": f"{on_meta(top):.0%}", "bottom": f"{on_meta(bottom):.0%}",
                 "sure": None, "diff": round(on_meta(top) - on_meta(bottom), 3)})
    comps = Counter(g["comp"]["name"] for g in top if g.get("comp"))
    carries = Counter(g["carry"] for g in top if g.get("carry"))
    return {
        "top_games": len(top),
        "bottom_games": len(bottom),
        "rows": rows,
        "comps": comps.most_common(3),
        "carries": carries.most_common(3),
    }
