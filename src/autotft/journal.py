"""Your game journal (M9): 20 seconds after a game, note what Riot's data no longer says.

Since Set 19 the match data has no augments, and it never had the opener or the streak. After a
game (never during one), you note your 3 augments, your opener, your streak and whether you
pivoted; AutoTFT turns the notes into your own stats: average place by augment, by opener, by
streak, with and without a pivot. Stored on this computer only, in journal.json, with the version
before the last note beside it (see autotft.files).
"""

from __future__ import annotations

import statistics
from collections import defaultdict
from collections.abc import Sequence
from pathlib import Path

from autotft.files import load_own, save_own
from autotft.gamedata.models import GameData

STREAKS = {"win": "Win streak", "loss": "Loss streak", "none": "No streak"}
MIN_JOURNAL_GAMES = 3  # an augment or opener gets a line from this many notes
MAX_TEXT = 80
MAX_CHAMPIONS, MAX_COMPONENTS = 8, 6  # what a player can have at 2-1


def load_journal(path: Path) -> dict[str, dict]:
    return load_own(path) or {}


def save_entry(
    path: Path, match_id: str, form: dict, gamedata: GameData | None, opening: dict[str, list[str]] | None = None
) -> dict:
    """Clean a submitted note and store it under ``match_id``. Augment names typed in the game's
    language or in English are stored by their id when AutoTFT knows them. ``opening``: the
    ``champions`` and ``components`` you had at 2-1, by id."""
    augments = []
    for key in ("augment1", "augment2", "augment3"):
        text = (form.get(key) or "").strip()[:MAX_TEXT]
        if text:
            augments.append(augment_id(text, gamedata) or text)
    streak = form.get("streak") if form.get("streak") in STREAKS else None
    entry = {
        "augments": augments,
        "opener": (form.get("opener") or "").strip()[:MAX_TEXT] or None,
        "streak": streak,
        "pivot": form.get("pivot") == "on",
        "note": (form.get("note") or "").strip()[:280] or None,
    }
    if gamedata and opening and opening.get("champions"):
        entry["opening"] = {
            "champions": [c for c in dict.fromkeys(opening["champions"]) if c in gamedata.champions][:MAX_CHAMPIONS],
            "components": [c for c in opening.get("components") or [] if c in gamedata.items][:MAX_COMPONENTS],
        }
    journal = load_journal(path)
    journal[match_id] = entry
    save_own(path, journal)
    return entry


def augment_id(text: str, gamedata: GameData | None) -> str | None:
    if gamedata is None:
        return None
    wanted = text.casefold()
    for augment in gamedata.augments.values():
        if wanted in (augment.name.casefold(), (augment.local_name or "").casefold(), augment.api_name.casefold()):
            return augment.api_name
    return None


def augment_label(value: str, gamedata: GameData | None) -> str:
    augment = gamedata.augments.get(value) if gamedata else None
    if augment is None:
        return value
    return augment.local_name or augment.name


def _rows(groups: dict[str, list[int]], overall: float) -> list[dict]:
    rows = [
        {
            "label": label,
            "games": len(p),
            "avg_placement": round(statistics.fmean(p), 2),
            "top4_rate": round(sum(x <= 4 for x in p) / len(p), 3),
            "delta": round(statistics.fmean(p) - overall, 2),
        }
        for label, p in groups.items()
        if len(p) >= MIN_JOURNAL_GAMES
    ]
    rows.sort(key=lambda r: (r["avg_placement"], -r["games"]))
    return rows


def journal_stats(journal: dict[str, dict], games: Sequence[dict], gamedata: GameData | None) -> dict | None:
    """Average place by augment, opener, streak and pivot over the games you noted."""
    placement = {g["match_id"]: g["placement"] for g in games}
    noted = [(placement[m], e) for m, e in journal.items() if m in placement]
    if not noted:
        return None
    overall = statistics.fmean(p for p, _ in noted)
    augments: dict[str, list[int]] = defaultdict(list)
    openers: dict[str, list[int]] = defaultdict(list)
    streaks: dict[str, list[int]] = defaultdict(list)
    pivots: dict[str, list[int]] = defaultdict(list)
    for place, entry in noted:
        for augment in entry.get("augments") or []:
            augments[augment_label(augment, gamedata)].append(place)
        if entry.get("opener"):
            openers[entry["opener"]].append(place)
        if entry.get("streak"):
            streaks[STREAKS[entry["streak"]]].append(place)
        pivots["Pivoted" if entry.get("pivot") else "Stayed on the first plan"].append(place)
    return {
        "games": len(noted),
        "overall": round(overall, 2),
        "augments": _rows(augments, overall)[:12],
        "openers": _rows(openers, overall),
        "streaks": _rows(streaks, overall),
        "pivots": _rows(pivots, overall),
        "min_games": MIN_JOURNAL_GAMES,
    }
