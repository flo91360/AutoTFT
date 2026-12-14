"""Starred comps, kept on this computer in favorites.json; the tier list shows them first."""

from __future__ import annotations

import json
import os
from pathlib import Path

MAX_FAVORITES = 12


def load_favorites(path: Path) -> list[str]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return [c for c in data if isinstance(c, str)][:MAX_FAVORITES] if isinstance(data, list) else []


def toggle_favorite(path: Path, comp_id: str) -> bool:
    """Star or unstar a comp; returns whether it is starred now."""
    favorites = load_favorites(path)
    starred = comp_id not in favorites
    favorites = ([comp_id] + favorites)[:MAX_FAVORITES] if starred else [c for c in favorites if c != comp_id]
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(favorites), encoding="utf-8")
    tmp.replace(path)
    return starred


# The tier list's style filter: the comp's leveling plan.
STYLES = {"reroll": "Reroll", "fast8": "Fast 8", "fast9": "Fast 9"}


def comp_style(comp: dict) -> str:
    style = (comp.get("plan") or {}).get("style")
    return {"reroll": "reroll", "fast9": "fast9"}.get(style, "fast8")
