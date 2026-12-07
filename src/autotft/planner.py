"""Team Planner codes, the strings the TFT client accepts in its Team Planner.

Riot does not publish the format; the community documents two versions:

* v1 (up to Set 17): ``01`` + ten two-digit hexadecimal champion indexes (``00`` for an
  empty slot) + the set mutator, e.g. ``010102030405060708090ATFTSet13``.
* v2 (from Set 18, the Unreal client): ``02`` + ten three-digit hexadecimal indexes
  (``000`` for an empty slot) + the set mutator, e.g. ``023f7429000...TFTSet18``.

Indexes come from CommunityDragon's ``tftchampions-teamplanner.json``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from autotft.gamedata.models import GameData

SLOTS = 10
V2_FIRST_SET = 18
_CODE = re.compile(r"^(?:01((?:[0-9A-Fa-f]{2}){10})|02((?:[0-9A-Fa-f]{3}){10}))(TFTSet\w+)$")


class PlannerCodeError(ValueError):
    pass


def code_version(gamedata: GameData, indexes: Iterable[int] = ()) -> int:
    if gamedata.set_number >= V2_FIRST_SET or any(i > 0xFF for i in indexes):
        return 2
    return 1


def encode_team(champions: Iterable[str], gamedata: GameData, *, strict: bool = False) -> str:
    """Build a Team Planner code from champion api names (up to 10, extra ones dropped).

    Champions without a known planner index are skipped, or raise with ``strict=True``.
    Raises :class:`PlannerCodeError` when no champion has an index.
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
        if not 0 < champion.planner_code <= 0xFFF:
            raise PlannerCodeError(f"Index {champion.planner_code} of {api_name} does not fit in a Team Planner code")
        indexes.append(champion.planner_code)
        if len(indexes) == SLOTS:
            break
    if not indexes:
        raise PlannerCodeError("No champion of this team has a Team Planner index")
    if code_version(gamedata, indexes) == 2:
        slots = [f"{index:03x}" for index in indexes] + ["000"] * (SLOTS - len(indexes))
        return "02" + "".join(slots) + gamedata.set_mutator
    slots = [f"{index:02X}" for index in indexes] + ["00"] * (SLOTS - len(indexes))
    return "01" + "".join(slots) + gamedata.set_mutator


def decode_team(code: str, gamedata: GameData) -> list[str]:
    """Champion api names in a Team Planner code (unknown indexes are skipped)."""
    match = _CODE.match(code.strip())
    if not match:
        raise PlannerCodeError(f"Not a Team Planner code: {code!r}")
    v1_slots, v2_slots, mutator = match.groups()
    if mutator != gamedata.set_mutator:
        raise PlannerCodeError(f"Code is for {mutator}, game data is {gamedata.set_mutator}")
    hex_slots, width = (v1_slots, 2) if v1_slots else (v2_slots, 3)
    by_index = {c.planner_code: c.api_name for c in gamedata.champions.values() if c.planner_code}
    champions = []
    for i in range(0, len(hex_slots), width):
        index = int(hex_slots[i : i + width], 16)
        if index and index in by_index:
            champions.append(by_index[index])
    return champions
