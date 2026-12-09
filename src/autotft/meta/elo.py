"""Elo bands: the rank each game was played at, and the games each band keeps.

Riot's match data has no rank. AutoTFT knows the rank of the players it collects games
from (the ``players`` table), and matchmaking puts players of the same level together:
a game's rank is the middle rank of the players it knows in that lobby (the lower one
when two are in the middle).

A band keeps the games at a rank and above: "Master+" is Master, Grandmaster and
Challenger games. The widest band keeps every game, including the few whose rank is
unknown.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence

from autotft.config import TIER_ORDER, tiers_at_or_above

# The band the pages show until the player picks another one: the high-elo meta.
DEFAULT_TIER = "DIAMOND"
# Fewer games than this make a tier list of noise: such a band is shown but cannot be picked.
MIN_BAND_MATCHES = 100


def band_label(tier: str) -> str:
    """``Challenger``, ``Master+``, ``Gold+``..."""
    tier = tier.upper()
    return tier.title() if tier == TIER_ORDER[0] else f"{tier.title()}+"


def lobby_tiers(rows: Iterable[tuple[str, str | None]]) -> dict[str, str]:
    """``match_id -> tier`` from ``(match_id, tier)`` rows, one per known player of a game."""
    known: dict[str, list[int]] = defaultdict(list)
    for match_id, tier in rows:
        tier = (tier or "").upper()
        if tier in TIER_ORDER:
            known[match_id].append(TIER_ORDER.index(tier))
    # TIER_ORDER starts at Challenger: the upper middle index is the lower rank of the two middle ones.
    return {match_id: TIER_ORDER[sorted(ranks)[len(ranks) // 2]] for match_id, ranks in known.items()}


def at_or_above(tier: str | None, band: str) -> bool:
    """Whether a game of this lobby tier is at ``band`` or higher; ``False`` when its rank is unknown."""
    return tier is not None and TIER_ORDER.index(tier) <= TIER_ORDER.index(band)


def in_band(tier: str | None, band: str, widest: str) -> bool:
    """Whether a game of this lobby tier counts in ``band``; the widest band counts every game."""
    return band == widest or at_or_above(tier, band)


def elo_bands(
    lobbies: Mapping[str, str],
    match_ids: Collection[str],
    min_tier: str,
    min_matches: int | None = None,
) -> list[dict]:
    """One band per tier from Challenger down to ``min_tier``, highest first.

    Each band: ``tier``, ``label``, ``matches`` (games at that tier and above),
    ``available`` and, when it is not, a ``note`` saying why: too few games, or the
    same games as the band above (no game of its own tier yet).
    """
    min_matches = MIN_BAND_MATCHES if min_matches is None else min_matches
    tiers = tiers_at_or_above(min_tier)
    widest = tiers[-1]
    bands: list[dict] = []
    for tier in tiers:
        count = sum(1 for m in match_ids if in_band(lobbies.get(m), tier, widest))
        band = {"tier": tier, "label": band_label(tier), "matches": count, "available": True, "note": None}
        same = next((b for b in bands if b["matches"] == count), None)
        if count < min_matches:
            band.update(available=False, note="too few games" if count else "no games yet")
        elif same is not None:
            band.update(available=False, note=f"same games as {same['label']}")
        bands.append(band)
    if match_ids and not any(b["available"] for b in bands):
        bands[-1].update(available=True, note=None)  # few games in all: still show them all
    return bands


def default_band(bands: Sequence[dict]) -> str | None:
    """Diamond+ (or the band above with the same games) when it can be shown, otherwise the widest band that can."""
    available = [b for b in bands if b["available"]]
    if not available:
        return None
    wanted = next((b for b in bands if b["tier"] == DEFAULT_TIER), None)
    if wanted is not None:
        # Bands are nested: the same number of games means the same games.
        same = next((b for b in available if b["matches"] == wanted["matches"]), None)
        if same is not None:
            return same["tier"]
    return max(available, key=lambda b: b["matches"])["tier"]


def band_index(bands: Sequence[dict], tier: str, default: str) -> dict:
    """What a stats file says about its band, for the pages' elo menu."""
    return {"tier": tier, "label": band_label(tier), "default": default, "bands": list(bands)}
