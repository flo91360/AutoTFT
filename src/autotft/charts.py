"""Progress charts for My games, as plain SVG geometry: the template draws what these return.

Three small charts, each with one measure on one axis: your placement game after game with a
rolling average, your rank in LP over time, and your top 4 rate per week. Each point carries a
``tip`` for the hover title, and each chart a ``table`` for the text view.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from autotft.config import APEX_TIERS, DIVISION_TIERS
from autotft.places import PLAYERS, Places

WIDTH = 640
HEIGHT = 180
PAD_LEFT = 44
PAD_RIGHT = 16
PAD_TOP = 14
PAD_BOTTOM = 26
ROLLING_GAMES = 10
MIN_CHART_GAMES = 5
MIN_WEEK_GAMES = 3


def _x(i: int, n: int) -> float:
    span = WIDTH - PAD_LEFT - PAD_RIGHT
    return round(PAD_LEFT + (span * i / (n - 1) if n > 1 else span / 2), 1)


def _y(value: float, lo: float, hi: float) -> float:
    span = HEIGHT - PAD_TOP - PAD_BOTTOM
    share = (value - lo) / (hi - lo) if hi != lo else 0.5
    return round(HEIGHT - PAD_BOTTOM - span * share, 1)


def _frame() -> dict:
    return {"width": WIDTH, "height": HEIGHT, "left": PAD_LEFT, "right": WIDTH - PAD_RIGHT, "bottom": HEIGHT - PAD_BOTTOM, "top": PAD_TOP}


def placement_chart(games: Sequence[dict], places: Places = PLAYERS) -> dict | None:
    """Each game's place (1 at the top) and the average of the last ROLLING_GAMES games, oldest first."""
    ordered = sorted(games, key=lambda g: g["played_at"])
    if len(ordered) < MIN_CHART_GAMES:
        return None
    n = len(ordered)

    def y(place: float) -> float:
        """Place 1 at the top, the last one at the bottom."""
        return _y(places.last + 1 - place, 1, places.last)

    points, line, table = [], [], []
    for i, game in enumerate(ordered):
        window = ordered[max(0, i - ROLLING_GAMES + 1) : i + 1]
        avg = sum(g["place"] for g in window) / len(window)
        x, place = _x(i, n), game["place"]
        tip = f"{game['played_at'][:10]} · place {place} · average of the last {len(window)}: {avg:.2f}"
        points.append({"x": x, "y": y(place), "place": place, "tip": tip, "match_id": game.get("match_id")})
        line.append(f"{x},{y(avg)}")
        table.append({"date": game["played_at"][:10], "place": place, "average": round(avg, 2)})
    last = ordered[-ROLLING_GAMES:]
    return {
        **_frame(),
        "points": points,
        "line": " ".join(line),
        "line_end": {"x": points[-1]["x"], "y": float(line[-1].split(",")[1]), "value": round(sum(g["place"] for g in last) / len(last), 2)},
        "grid": [{"y": y(p), "label": str(p)} for p in (1, places.top, places.last)],
        "top_band": {"top": y(1), "bottom": y(places.average)},
        "top": places.top,
        "first": ordered[0]["played_at"][:10],
        "last": ordered[-1]["played_at"][:10],
        "table": table,
    }


def _rank_label(points: int) -> str:
    """The rank at ``points`` ladder points, such as "Gold III"."""
    if points >= 2800:
        return "Master+"
    tier = DIVISION_TIERS[len(DIVISION_TIERS) - 1 - points // 400].capitalize()
    return f"{tier} {['IV', 'III', 'II', 'I'][(points % 400) // 100]}"


def lp_chart(history: Sequence[dict]) -> dict | None:
    """Your rank over time, from the snapshots AutoTFT took (100 LP per division)."""
    from autotft.me import ladder_points

    snaps = [(s["at"], ladder_points(s.get("tier"), s.get("division"), s.get("lp")), s) for s in history]
    snaps = [(at, pts, s) for at, pts, s in snaps if pts is not None]
    if len(snaps) < 2:
        return None
    values = [pts for _, pts, _ in snaps]
    lo = (min(values) // 100) * 100
    hi = max(lo + 100, -(-max(values) // 100) * 100)
    n = len(snaps)
    points, table = [], []
    for i, (at, pts, s) in enumerate(snaps):
        division = "" if (s.get("tier") or "").upper() in APEX_TIERS else f" {s.get('division')}"
        rank = f"{(s.get('tier') or '').capitalize()}{division} {s.get('lp')} LP"
        points.append({"x": _x(i, n), "y": _y(pts, lo, hi), "tip": f"{at[:16].replace('T', ' ')} UTC · {rank}"})
        table.append({"date": at[:10], "rank": rank})
    # A gridline per division, or per tier when the curve spans more than a tier.
    step = 100 if hi - lo <= 400 else 400
    start = -(-lo // step) * step
    grid = [{"y": _y(v, lo, hi), "label": _rank_label(v)} for v in range(start, hi + 1, step)]
    return {
        **_frame(),
        "points": points,
        "line": " ".join(f"{p['x']},{p['y']}" for p in points),
        "grid": grid,
        "change": values[-1] - values[0],
        "first": snaps[0][0][:10],
        "last": snaps[-1][0][:10],
        "table": table,
    }


def weekly_chart(games: Sequence[dict], places: Places = PLAYERS) -> dict | None:
    """Top 4 rate (top 2 of a Double Up team) per week, Monday to Sunday, for the weeks with at least
    MIN_WEEK_GAMES games."""
    weeks: dict[str, list[int]] = {}
    for game in games:
        year, week, _ = datetime.fromisoformat(game["played_at"]).isocalendar()
        weeks.setdefault(f"{year}-W{week:02d}", []).append(game["place"])
    rows = [
        {
            "week": week,
            "games": len(ended),
            "top4": sum(p <= places.top for p in ended) / len(ended),
            "avg": round(sum(ended) / len(ended), 2),
        }
        for week, ended in sorted(weeks.items())
        if len(ended) >= MIN_WEEK_GAMES
    ][-12:]
    if not rows:
        return None
    span = WIDTH - PAD_LEFT - PAD_RIGHT
    slot = span / len(rows)
    width = min(48.0, slot - 8)
    bars = []
    for i, row in enumerate(rows):
        y = _y(row["top4"], 0, 1)
        bars.append(
            {
                "x": round(PAD_LEFT + slot * i + (slot - width) / 2, 1),
                "y": y,
                "w": round(width, 1),
                "h": round(HEIGHT - PAD_BOTTOM - y, 1),
                "label": row["week"][5:],
                "tip": f"{row['week']} · {row['games']} games · top {places.top} in {round(row['top4'] * 100)}% · average {row['avg']:.2f}",
                **row,
            }
        )
    return {
        **_frame(),
        "bars": bars,
        "grid": [{"y": _y(v, 0, 1), "label": f"{round(v * 100)}%"} for v in (0, 0.5, 1)],
        "even": _y(0.5, 0, 1),
        "table": rows,
    }


def progress(games: Sequence[dict], history: Sequence[dict], places: Places = PLAYERS) -> dict | None:
    """The three charts; None when there is nothing to draw yet."""
    charts = {"placement": placement_chart(games, places), "lp": lp_chart(history), "weekly": weekly_chart(games, places)}
    return charts if any(charts.values()) else None
