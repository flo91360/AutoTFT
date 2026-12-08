"""Locked champions: the quest table, the early boards that do without them, the reminders."""

import html

import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.gamedata.unlocks import UNLOCKS, Unlock, unlock_info, unlocks_for
from autotft.meta.early import SIZES, early_guide
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards

# The test set reuses Set 19's number with its own champion ids: lock three of them.
LOCKED = {
    "TFT19_Karthus": Unlock("Karthus", 4, "Win 3 combats in a row.", level=7),
    "TFT19_Olaf": Unlock("Olaf", 2, "Reroll 4 times before the stage 2 carousel."),
    "TFT19_Evelynn": Unlock("Evelynn", 3, "Field 3 different K/DA champions."),
}


@pytest.fixture
def locked(monkeypatch):
    monkeypatch.setitem(UNLOCKS, 19, LOCKED)


def test_set_19_table():
    table = unlocks_for(19)
    assert len(table) == 32  # 32 of the 94 Set 19 champions start locked
    assert table["DA_Kobuko19"].text == "Get Ziggs to 2 stars holding an item."
    assert table["DA_Alistar19"].text == "Level 7+: put a Chain Vest on a Caster or Marksman."
    assert all(u.cost in (1, 2, 3, 4, 5, 7) and u.how.endswith(".") for u in table.values())
    assert unlock_info(19, "DA_Ziggs19") is None  # in the shop from the start
    assert unlock_info(19, "DA_Teemo19")["text"] == "Collect 900 Hyperpop Hype."
    assert unlocks_for(18) == {} and unlocks_for(None) == {}


def test_early_boards_wait_for_unlocks(gamedata, locked):
    guide = early_guide(gamedata)
    first, *later = guide["boards"]
    assert first["size"] == min(SIZES)
    for board in first["cheap"] + first["with_three"]:
        # Around 2-1 nothing is unlocked yet: no locked unit, nor as a swap.
        assert not board["locked"]
        assert all(o["id"] not in LOCKED for u in board["units"] for o in u["or"])
    assert "Evelynn" not in {u["name"] for u in first["with_three"][0]["units"]}  # it led this list before
    seen = set()
    for size in later:
        for board in size["cheap"] + size["with_three"]:
            assert set(board["locked"]) <= set(LOCKED)
            assert len(board["locked"]) <= size["size"] - min(SIZES)  # one more at most per size
            seen.update(board["locked"])
    assert "TFT19_Evelynn" in seen  # a later board still completes K/DA with it


def test_reminders_on_the_pages(tmp_path, gamedata, locked):
    settings = Settings(data_dir=tmp_path)
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    stats["early"] = early_guide(gamedata, stats["comps"])
    save_stats(stats, settings.stats_path)
    gamedata.save(settings.gamedata_path)
    client = TestClient(create_app(settings))

    sheet = html.unescape(client.get("/comp/pentakill-karthus").text)
    assert "ATTENTION" in sheet and "Don't forget to unlock them" in sheet
    warning = sheet[sheet.index("unlock-warning") : sheet.index("</section>", sheet.index("unlock-warning"))]
    # The carry first, then the unit that holds its items early, then the rest of the board.
    assert warning.index("Karthus") < warning.index("Olaf") < warning.index("Evelynn")
    assert "Level 7+: win 3 combats in a row." in warning and "the carry" in warning
    assert "holds the items early" in warning
    assert 'class="unit lg c4 carry locked' in sheet  # the padlock on the board

    tiers = html.unescape(client.get("/").text)
    assert tiers.count('class="unlock-chip"') == 3
    assert "Unlock Karthus, Olaf, Evelynn" in tiers
    assert 'href="/comp/pentakill-karthus#unlocks"' in tiers  # the chip opens the sheet's reminder

    early = html.unescape(client.get("/early").text)
    assert "Unlock <b>Evelynn</b> first. Field 3 different K/DA champions." in early

    picks = html.unescape(client.get("/picks?u=TFT19_Olaf").text)
    assert 'class="pick c2 locked"' in picks and "starts locked: Reroll 4 times" in picks
    assert 'class="unlock-chip"' in picks


def test_no_reminder_without_locked_champions(tmp_path, gamedata, monkeypatch):
    monkeypatch.setitem(UNLOCKS, 19, {})
    settings = Settings(data_dir=tmp_path)
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    client = TestClient(create_app(settings))
    assert "ATTENTION" not in client.get("/comp/pentakill-karthus").text
    assert 'class="unlock-chip"' not in client.get("/").text
