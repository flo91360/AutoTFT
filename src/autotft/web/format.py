"""Small formatting helpers for the web pages: numbers, times and labels read at a glance."""

from __future__ import annotations

import re
from datetime import datetime, timezone

# Average placements run from 1 (always first) to 8 (always last).
PLACE_MIN, PLACE_MAX = 1.0, 8.0
PLAN_LABELS = {"fast9": "Fast 9", "standard": "Lvl 8 roll"}
FRESH_HOURS = 6.0  # data older than this is shown as stale


def percent(value: float | None) -> str:
    return "–" if value is None else f"{value * 100:.0f}%"


def placement(value: float | None) -> str:
    return "–" if value is None else f"{value:.2f}"


def delta(value: float | None) -> str:
    if value is None:
        return "–"
    value = round(value, 2) + 0.0  # no "-0.00"
    return f"{value:+.2f}" if value else "0.00"


def margin(value: float | None) -> str:
    return "" if value is None else f"± {value:.2f}"


def number(value: int | float | None) -> str:
    """``14400`` -> ``14,400``. (Not named count: Jinja's own count filter is the length of a list.)"""
    return "–" if value is None else f"{value:,.0f}"


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def when(value: str | None) -> str:
    moment = parse_time(value)
    if moment is None:
        return value or "never"
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _span(seconds: float) -> str:
    minutes = seconds / 60
    if minutes < 59.5:
        return f"{max(minutes, 1):.0f} min"
    hours = minutes / 60
    if hours < 23.5:
        return f"{hours:.0f} h"
    days = round(hours / 24)
    return f"{days} day{'s' if days != 1 else ''}"


def ago(value: str | None, now: datetime | None = None) -> str:
    """``"12 min ago"``, ``"3 h ago"``, ``"2 days ago"``: how old a moment is, in a few characters."""
    moment = parse_time(value)
    if moment is None:
        return "never"
    seconds = ((now or datetime.now(timezone.utc)) - moment).total_seconds()
    return "just now" if seconds < 60 else _span(seconds) + " ago"


def until(value: str | None, now: datetime | None = None) -> str:
    """``"in 2 h"``: how long until a moment (the next update)."""
    moment = parse_time(value)
    if moment is None:
        return ""
    seconds = (moment - (now or datetime.now(timezone.utc))).total_seconds()
    return "any minute now" if seconds < 60 else "in " + _span(seconds)


def hours_since(value: str | None, now: datetime | None = None) -> float | None:
    moment = parse_time(value)
    if moment is None:
        return None
    return ((now or datetime.now(timezone.utc)) - moment).total_seconds() / 3600


def fresh(value: str | None, now: datetime | None = None) -> bool:
    hours = hours_since(value, now)
    return hours is not None and hours <= FRESH_HOURS


def initials(name: str | None) -> str:
    """Letters shown while a portrait loads, or when it cannot: ``Dr. Mundo`` -> ``DM``."""
    words = re.findall(r"[^\W\d_]+", name or "")
    if not words:
        return "?"
    if len(words) >= 2:
        return (words[0][0] + words[1][0]).upper()
    return words[0][:2].capitalize()


def plan_label(plan: dict | None) -> str:
    """Short name of a leveling plan for the tier list: ``Fast 9``, ``Lvl 8 roll``, ``Reroll lvl 6``."""
    if not plan:
        return ""
    style = plan.get("style")
    if style == "reroll":
        level = re.search(r"\d+", plan.get("summary", ""))
        return f"Reroll lvl {level.group(0)}" if level else "Reroll"
    return PLAN_LABELS.get(style, plan.get("summary", ""))


def place_position(value: float | None) -> float:
    """Where an average placement sits on a 1-to-8 scale, in percent (for the range bars)."""
    if value is None:
        return 50.0
    clamped = min(max(value, PLACE_MIN), PLACE_MAX)
    return round((clamped - PLACE_MIN) / (PLACE_MAX - PLACE_MIN) * 100, 1)


def place_span(margin_value: float | None) -> float:
    """Width of a margin of error (both sides) on the same scale, in percent."""
    if not margin_value:
        return 0.0
    return round(min(2 * margin_value, PLACE_MAX - PLACE_MIN) / (PLACE_MAX - PLACE_MIN) * 100, 1)


def place_class(value: float | None) -> str:
    """Color of an average placement: good under 4.0, fine up to 4.5, weak above."""
    if value is None:
        return ""
    if value <= 4.0:
        return "good"
    if value <= 4.5:
        return "fine"
    return "weak"


def ms_date(value: int | None) -> str:
    """A game's date from Riot's milliseconds: ``2026-12-14`` (UTC)."""
    if not value:
        return ""
    return datetime.fromtimestamp(int(value) / 1000, timezone.utc).strftime("%Y-%m-%d")


FILTERS = {
    "ms_date": ms_date,
    "percent": percent,
    "placement": placement,
    "delta": delta,
    "margin": margin,
    "number": number,
    "when": when,
    "ago": ago,
    "until": until,
    "initials": initials,
    "plan_label": plan_label,
    "place_position": place_position,
    "place_span": place_span,
    "place_class": place_class,
}
