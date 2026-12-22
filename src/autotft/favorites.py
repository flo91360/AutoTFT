"""Starred comps, kept on this computer in favorites.json; the tier list shows them first."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from autotft.files import load_own, save_own
from autotft.meta.builds import find_comp

MAX_FAVORITES = 12


def load_favorites(path: Path) -> list[str]:
    return [c for c in load_own(path, list) or [] if isinstance(c, str)][:MAX_FAVORITES]


def current_ids(favorites: Sequence[str], comps: Sequence[dict]) -> list[str]:
    """The starred ids as the tier list knows them now: a comp put together with another one, or
    renamed, keeps its star. An id the tier list does not have (another elo or mode) stays as it is."""
    found = (find_comp(comps, comp_id) for comp_id in favorites)
    return list(dict.fromkeys(comp["id"] if comp else comp_id for comp, comp_id in zip(found, favorites)))


def toggle_favorite(path: Path, comp_id: str, comps: Sequence[dict] = ()) -> bool:
    """Star or unstar a comp; returns whether it is starred now."""
    favorites = current_ids(load_favorites(path), comps)
    comp_id = current_ids([comp_id], comps)[0]
    starred = comp_id not in favorites
    favorites = ([comp_id] + favorites)[:MAX_FAVORITES] if starred else [c for c in favorites if c != comp_id]
    save_own(path, favorites)
    return starred


# The tier list's style filter: the comp's leveling plan.
STYLES = {"reroll": "Reroll", "fast8": "Fast 8", "fast9": "Fast 9"}


def comp_style(comp: dict) -> str:
    style = (comp.get("plan") or {}).get("style")
    return {"reroll": "reroll", "fast9": "fast9"}.get(style, "fast8")
