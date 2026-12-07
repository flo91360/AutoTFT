"""Team Planner codes, the strings the TFT client accepts in its Team Planner.

Format, as documented by the community (Riot does not publish it):
``01`` + ten two-digit hexadecimal champion indexes (``00`` for an empty slot,
blanks at the end) + the set mutator, for example ``010102030405060708090ATFTSet13``.
Each index comes from CommunityDragon's ``tftchampions-teamplanner.json``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from autotft.gamedata.models import GameData

CODE_PREFIX = "01"
SLOTS = 10
_CODE = re.compile(r"^01((?:[0-9A-Fa-f]{2}){10})(TFTSet\d+\w*)$")


class PlannerCodeError(ValueError):
    pass


def encode_team(champions: Iterable[str], gamedata: GameData, *, strict: bool = False) -> str:
    """Build a Team Planner code from champion api names (up to 10, extra ones dropped).

    Champions without a known planner index are skipped, or raise with ``strict=True``.
    """
    indexes: list[int] = []
    seen: set[str] = set()
    for api_name in champions:
        if api_name in seen:
            continue
        seen.add(api_name)
        champion = gamedata.champions.get(api_name)
        if champion is None or champion.planner_code is None:
            if strict:
                raise PlannerCodeError(f"{api_name} has no Team Planner index")
            continue
        if not 0 < champion.planner_code <= 0xFF:
            raise PlannerCodeError(f"Index {champion.planner_code} of {api_name} does not fit in two hex digits")
        indexes.append(champion.planner_code)
        if len(indexes) == SLOTS:
            break
    if not indexes:
        raise PlannerCodeError("No champion of this team has a Team Planner index")
    slots = [f"{index:02X}" for index in indexes] + ["00"] * (SLOTS - len(indexes))
    return CODE_PREFIX + "".join(slots) + gamedata.set_mutator


def decode_team(code: str, gamedata: GameData) -> list[str]:
    """Champion api names in a Team Planner code (unknown indexes are skipped)."""
    match = _CODE.match(code.strip())
    if not match:
        raise PlannerCodeError(f"Not a Team Planner code: {code!r}")
    hex_slots, mutator = match.groups()
    if mutator != gamedata.set_mutator:
        raise PlannerCodeError(f"Code is for {mutator}, game data is {gamedata.set_mutator}")
    by_index = {c.planner_code: c.api_name for c in gamedata.champions.values() if c.planner_code}
    champions = []
    for i in range(0, len(hex_slots), 2):
        index = int(hex_slots[i : i + 2], 16)
        if index and index in by_index:
            champions.append(by_index[index])
    return champions
