"""Final boards read from TFT-MATCH-V1 participants."""

from __future__ import annotations

import re
from dataclasses import dataclass

_VERSION = re.compile(r"(\d+)\.(\d+)\.\d+")


def patch_from_version(game_version: str | None) -> str:
    """``"Version 16.24.712.3453 (Dec 01 2026/...) [PUBLIC]"`` -> ``"16.24"``."""
    match = _VERSION.search(game_version or "")
    return f"{match.group(1)}.{match.group(2)}" if match else "unknown"


def patch_sort_key(patch: str) -> tuple[int, ...]:
    parts = [int(p) for p in re.findall(r"\d+", patch)]
    return tuple(parts) if parts else (-1,)


@dataclass(frozen=True)
class Unit:
    character_id: str
    stars: int
    items: tuple[str, ...] = ()


@dataclass(frozen=True)
class TraitState:
    name: str
    num_units: int
    style: int
    tier_current: int
    tier_total: int

    @property
    def active(self) -> bool:
        return self.tier_current > 0


@dataclass(frozen=True)
class Board:
    match_id: str
    puuid: str
    placement: int
    level: int
    patch: str
    augments: tuple[str, ...]
    units: tuple[Unit, ...]
    traits: tuple[TraitState, ...]
    played_at: int = 0  # game_datetime in ms, 0 when unknown

    @property
    def unit_ids(self) -> frozenset[str]:
        return frozenset(u.character_id for u in self.units)

    @property
    def active_traits(self) -> list[TraitState]:
        return [t for t in self.traits if t.active]

    @property
    def top4(self) -> bool:
        return self.placement <= 4


ABNORMAL_MAX_UNITS = 2  # a final board this empty...
ABNORMAL_MAX_LEVEL = 5  # ...at this level or lower: a player who left or never played (AFK)


def is_abnormal(board: Board, playable: int | None = None) -> bool:
    """A board of a player who was not playing: almost no unit and a low level when out.

    ``playable``: units on the board that count (without summons); all units when not given.
    Such boards add noise to every average, so the stats leave them out."""
    units = len(board.units) if playable is None else playable
    return units <= ABNORMAL_MAX_UNITS and board.level <= ABNORMAL_MAX_LEVEL


def parse_unit(raw: dict) -> Unit | None:
    character_id = raw.get("character_id")
    if not isinstance(character_id, str) or not character_id:
        return None
    items = raw.get("itemNames") or []
    return Unit(
        character_id=character_id,
        stars=int(raw.get("tier") or 1),
        items=tuple(i for i in items if isinstance(i, str) and i),
    )


def parse_trait(raw: dict) -> TraitState | None:
    name = raw.get("name")
    if not isinstance(name, str) or not name:
        return None
    return TraitState(
        name=name,
        num_units=int(raw.get("num_units") or 0),
        style=int(raw.get("style") or 0),
        tier_current=int(raw.get("tier_current") or 0),
        tier_total=int(raw.get("tier_total") or 0),
    )


def parse_participant(raw: dict, *, match_id: str, patch: str) -> Board:
    units = tuple(u for u in (parse_unit(r) for r in raw.get("units") or []) if u)
    traits = tuple(t for t in (parse_trait(r) for r in raw.get("traits") or []) if t)
    augments = tuple(a for a in raw.get("augments") or [] if isinstance(a, str) and a)
    return Board(
        match_id=match_id,
        puuid=str(raw.get("puuid", "")),
        placement=int(raw.get("placement") or 8),
        level=int(raw.get("level") or 0),
        patch=patch,
        augments=augments,
        units=units,
        traits=traits,
    )
