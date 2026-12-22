"""Desktop notifications (U2): a game analysed, a new patch, the tier list ready.

The Windows app's tray icon registers itself as the sink; elsewhere (``autotft serve`` from
source, the tests) notifications are only logged. A failing sink never stops the work.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from autotft.config import DOUBLE_UP

log = logging.getLogger(__name__)
_sink: Callable[[str, str], None] | None = None


def set_sink(sink: Callable[[str, str], None] | None) -> None:
    global _sink
    _sink = sink


def notify(title: str, message: str) -> None:
    log.info("%s: %s", title, message)
    if _sink is None:
        return
    try:
        _sink(title, message)
    except Exception as exc:  # the notification area may be gone
        log.debug("Notification not shown: %s", exc)


def game_message(report: dict | None) -> str | None:
    """One line about the newest game of a My games report."""
    games = (report or {}).get("games") or []
    if not games:
        return None
    game = games[0]
    comp = game["comp"]["name"] if game.get("comp") else "an off-meta board"
    lp = f", {game['lp_delta']:+d} LP" if game.get("lp_delta") is not None else ""
    focus = (report.get("focus") or {}).get("title")
    tail = f" Next focus: {focus}." if focus else ""
    place = "Your team's place:" if report.get("mode") == DOUBLE_UP else "Place"
    return f"{place} {game['place']} on {comp}{lp}. The game sheet is ready.{tail}"
