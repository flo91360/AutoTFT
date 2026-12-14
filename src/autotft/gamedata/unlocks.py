"""Champions locked at the start of a game, and the quest that unlocks each one.

Since Set 16, part of each set's champions start every game locked: a quest in the game adds
them to the shop (in the next shop once done, then for the rest of the game). Since Set 19,
Data Dragon publishes the quests (``tft-unlockable.json``): each update reads it and compares
it with the table kept by hand below, from the launch guides. The hand-written wording stays
while it carries the same numbers; a champion whose numbers or level changed takes Riot's text,
a new locked champion is added and one no longer listed is dropped. Without Data Dragon's file
(an older set, or no network) the hand table is used as it is.
"""

from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import asdict, dataclass, replace
from pathlib import Path

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Unlock:
    name: str
    cost: int
    how: str  # what to do, as a sentence
    level: int | None = None  # player level the quest also needs
    note: str | None = None
    local: str | None = None  # the quest in the game client's language, from Data Dragon

    @property
    def text(self) -> str:
        """``"Level 7+: put a Chain Vest on a Caster or Marksman."``"""
        if not self.level:
            return self.how
        return f"Level {self.level}+: {self.how[0].lower()}{self.how[1:]}"


# Set 19 (Prismatic Tour), launch patch 19.1: 32 of the 94 champions are locked.
_SET_19 = {
    # 1-cost
    "DA_Kobuko19": Unlock("Kobuko", 1, "Get Ziggs to 2 stars holding an item."),
    # 2-cost
    "DA_Ashe19": Unlock("Ashe", 2, "Field a Beach Pop champion holding 2 items."),
    "DA_Lulu19": Unlock("Lulu", 2, "Have your Hyperpop champions cast their ability 10 times while Hyperpop is active."),
    "DA_Samira19": Unlock("Samira", 2, "Give 2 items to a Classical, Renegade or Trickshot champion."),
    "DA_Seraphine19_Indie": Unlock("Seraphine", 2, "Reroll the shop 4 times before the stage 2 carousel."),
    "DA_Tristana19": Unlock("Tristana", 2, "Get 5 kills while Hyperpop is active."),
    # 3-cost
    "DA_Evelynn19": Unlock("Evelynn", 3, "Field 3 different K/DA or Renegade champions."),
    "DA_Tibbers19": Unlock("Tibbers", 3, "Get Annie to 2 stars holding an item."),
    # 4-cost
    "DA_Alistar19": Unlock("Alistar", 4, "Put a Chain Vest on a Caster or Marksman.", level=7),
    "DA_Alune19": Unlock("Alune", 4, "Field 4 different Heartsteel or Prodigy champions.", level=7),
    "DA_Jinx19": Unlock("Jinx", 4, "Put 3 items on an Ionic Spark or Hitmaker champion.", level=7),
    "DA_Kayle19": Unlock("Kayle", 4, "Field 4 different Pentakill or Swiftstriker champions.", level=7),
    "DA_Thresh19": Unlock("Thresh", 4, "Keep enemies Captivated by Classical for 275 seconds in total."),
    "DA_Vayne19": Unlock(
        "Vayne", 4, "Field Rock or Trickshot champions worth 5 star levels (each champion counted once).", level=7
    ),
    "DA_Wukong19": Unlock("Wukong", 4, "Have your units deal 25,000 damage while Xayah is on your board."),
    "DA_Yasuo19": Unlock(
        "Yasuo", 4, "Field True Damage or Slayer champions worth 6 star levels (each champion counted once).", level=7
    ),
    "DA_Zac19": Unlock("Zac", 4, "Field 5 different Beach Pop or Juggernaut champions.", level=7),
    # 5-cost
    "DA_AkaliKDA19": Unlock(
        "Akali (K/DA)",
        5,
        "Field K/DA champions worth 12 star levels (each champion counted once).",
        note="One Akali per game: unlocking True Damage Akali closes this one.",
    ),
    "DA_Akali_TrueDamage19": Unlock(
        "Akali (True Damage)",
        5,
        "Earn 320 True Damage Bling.",
        note="One Akali per game: unlocking K/DA Akali closes this one.",
    ),
    "DA_Aphelios19": Unlock("Aphelios", 5, "Get Alune or Yone to 2 stars."),
    "DA_Gwen19": Unlock("Gwen", 5, "Make Ionic Spark fans cheer 250 times."),
    "DA_Janna19": Unlock("Janna", 5, "Earn 25 gold of interest while Xayah is on your board."),
    "DA_LeeSin19": Unlock("Lee Sin", 5, "Deal 40 damage to other players while Xayah is on your board."),
    "DA_Mordekaiser19": Unlock(
        "Mordekaiser", 5, "Field Pentakill champions worth 9 star levels (each champion counted once)."
    ),
    "DA_Pyke19": Unlock("Pyke", 5, "End a combat with 85 gold or more.", level=7),
    "DA_Taliyah19": Unlock("Taliyah", 5, "Start a combat with one champion of each cost on Beach Pop hexes."),
    "DA_Teemo19": Unlock("Teemo", 5, "Collect 900 Hyperpop Hype."),
    "DA_Vladimir19": Unlock("Vladimir", 5, "Start a combat with only one champion in your two front rows.", level=8),
    # 7-cost
    "DA_BaronNashor19": Unlock(
        "Baron Nashor", 7, "Collect all 5 members of Baron's ensemble and deal 60,000 damage with your strongest Malzahar."
    ),
    "DA_Rakan19": Unlock("Rakan", 7, "Win 4 combats in a row or lose 3 in a row.", level=8),
    "DA_Smeech19": Unlock("Smeech", 7, "Have 9 or more non-unique traits active.", level=9),
    "DA_Sona19": Unlock("Sona", 7, "Have Collab champions get inspired 20 times during player combat.", level=10),
}

UNLOCKS: dict[int, dict[str, Unlock]] = {19: _SET_19}
SOURCES: dict[int, str] = {19: "Set 19 launch guides, patch 19.1"}


# Quests read from Data Dragon, merged with the hand table, by set: they win over UNLOCKS.
_FETCHED: dict[int, dict[str, Unlock]] = {}


def unlocks_for(set_number: int | None) -> dict[str, Unlock]:
    """Locked champions of a set by champion id; empty for a set AutoTFT knows nothing about."""
    if set_number is None:
        return {}
    return _FETCHED.get(set_number) or UNLOCKS.get(set_number, {})


def unlock_info(set_number: int | None, champion_id: str | None) -> dict | None:
    """What a page shows for a locked champion, ``None`` for one in the shop from the start."""
    found = unlocks_for(set_number).get(champion_id or "")
    if found is None:
        return None
    return {"how": found.how, "level": found.level, "text": found.text, "note": found.note, "local": found.local}


def _plain(text: object) -> str:
    text = re.sub(r"<[^>]+>", " ", str(text or ""))
    return re.sub(r"\s+([.,])", r"\1", re.sub(r"\s+", " ", text)).strip()


_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _numbers(text: str) -> set[int]:
    """The numbers of a quest, written in digits or in words ("only one champion" = "only 1")."""
    found = {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text)}
    return found | {_WORDS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in _WORDS}


def _sentence(parts: list[str]) -> str:
    # Several conditions may be all needed (Baron) or either one (Rakan): the file does not say.
    text = "; ".join(p.rstrip(".") for p in parts if p)
    return f"{text[:1].upper()}{text[1:]}." if text else ""


def parse_unlockables(data: dict, names: dict[str, tuple[str, int]], local: dict | None = None) -> dict[str, Unlock]:
    """Data Dragon's ``tft-unlockable`` file -> quests by champion id. ``names`` gives each
    champion's name and cost; ``local`` is the same file in the game client's language."""
    found: dict[str, Unlock] = {}
    local_data = (local or {}).get("data") or {}
    for champion_id, raw in ((data or {}).get("data") or {}).items():
        if not isinstance(raw, dict):
            continue
        conditions = [c for c in raw.get("conditions") or [] if isinstance(c, dict)]
        how = _sentence([_plain(c.get("description")) for c in conditions])
        if not how:
            continue
        local_conditions = (local_data.get(champion_id) or {}).get("conditions") or []
        local_how = _sentence([_plain(c.get("description")) for c in local_conditions if isinstance(c, dict)])
        name, cost = names.get(champion_id, (champion_id, 0))
        level = raw.get("requiredPlayerLevel")
        found[champion_id] = Unlock(
            name, cost, how, level=int(level) if isinstance(level, int) and level > 0 else None,
            local=local_how if local_how and local_how != how else None,
        )
    return found


def _same_level(mine: Unlock, riot: Unlock) -> bool:
    """Riot sometimes writes the level in the quest ("at Level 8+") instead of its own field."""
    if mine.level == riot.level:
        return True
    if riot.level is not None or mine.level is None:
        return False
    return re.search(rf"\blevel {mine.level}\b", riot.how.lower()) is not None


def merge_unlocks(hand: dict[str, Unlock], fetched: dict[str, Unlock]) -> tuple[dict[str, Unlock], list[str]]:
    """Data Dragon's quests, worded as the hand table where the numbers and the level agree.
    Returns the merged table and what differs from the hand table, one line each."""
    merged: dict[str, Unlock] = {}
    changes: list[str] = []
    for champion_id, riot in fetched.items():
        mine = hand.get(champion_id)
        if mine is None:
            merged[champion_id] = riot
            changes.append(f"{riot.name}: new locked champion ({riot.text})")
        elif _same_level(mine, riot) and _numbers(riot.how) - {1} <= _numbers(mine.text):
            merged[champion_id] = replace(mine, local=riot.local)
        else:
            merged[champion_id] = replace(riot, name=mine.name, note=mine.note)
            changes.append(f"{mine.name}: {mine.text} -> {riot.text}")
    for champion_id, mine in hand.items():
        if champion_id not in fetched:
            changes.append(f"{mine.name}: no longer locked")
    return merged, changes


def use_fetched(set_number: int, unlocks: dict[str, Unlock]) -> None:
    if unlocks:
        _FETCHED[set_number] = unlocks
    else:
        _FETCHED.pop(set_number, None)


def save_unlocks(path: Path, set_number: int, unlocks: dict[str, Unlock], changes: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    payload = {"set": set_number, "changes": changes, "unlocks": {k: asdict(v) for k, v in unlocks.items()}}
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


def load_unlocks(path: Path) -> dict | None:
    """The saved quests (``{"set", "changes", "unlocks"}``), and puts them in use."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        unlocks = {k: Unlock(**v) for k, v in data["unlocks"].items()}
        set_number = int(data["set"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    use_fetched(set_number, unlocks)
    return data
