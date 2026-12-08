"""Champions locked at the start of a game, and the quest that unlocks each one.

Since Set 16, part of each set's champions start every game locked: a quest in the game adds
them to the shop (in the next shop once done, then for the rest of the game). Riot's static
data (Data Dragon) does not say which champions are locked nor how to unlock them, so this
table is kept by hand for each set, from the launch guides, and keyed by the champion ids
of Data Dragon and the match data. A set missing here simply shows no unlock reminders.

The numbers are the ones of the set's launch patch: a later patch can change them, and the
champion's tooltip in the game always has the exact quest.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Unlock:
    name: str
    cost: int
    how: str  # what to do, as a sentence
    level: int | None = None  # player level the quest also needs
    note: str | None = None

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
    "DA_Pyke19": Unlock("Pyke", 5, "End a combat with 85 gold or more."),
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


def unlocks_for(set_number: int | None) -> dict[str, Unlock]:
    """Locked champions of a set by champion id; empty for a set not listed here."""
    return UNLOCKS.get(set_number, {}) if set_number is not None else {}


def unlock_info(set_number: int | None, champion_id: str | None) -> dict | None:
    """What a page shows for a locked champion, ``None`` for one in the shop from the start."""
    found = unlocks_for(set_number).get(champion_id or "")
    if found is None:
        return None
    return {"how": found.how, "level": found.level, "text": found.text, "note": found.note}
