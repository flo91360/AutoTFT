"""Locked champions: the quest table, the early boards that do without them, the reminders."""

import html
from dataclasses import replace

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
    # The carry first, then the rest of the board by cost.
    assert warning.index("Karthus") < warning.index("Olaf") < warning.index("Evelynn")
    assert "Level 7+: win 3 combats in a row." in warning and "the carry" in warning
    # Locked, Olaf is not in the shop when the carry's first items come: a champion of the
    # shop holds them, and Olaf is on the reminder for the final board only.
    assert "holds the items early" not in warning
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


UNLOCKABLE = {
    "type": "tft-unlockable",
    "data": {
        "DA_Alistar19": {
            "requiredPlayerLevel": 7,
            "conditions": [{"name": "DA_Alistar19_Unlock", "description": "A Chain Vest equipped to a <img id=\"Icon.Caster\"/> Caster.", "requiredValue": 1}],
        },
        "DA_Pyke19": {
            "requiredPlayerLevel": 7,
            "conditions": [{"name": "DA_Pyke19_Unlock", "description": "Have 95 or more gold at the end of combat.", "requiredValue": 95}],
        },
        "DA_Rakan19": {
            "requiredPlayerLevel": 0,
            "conditions": [
                {"name": "a", "description": "Win 4 combats in a row at Level 8+", "requiredValue": 4},
                {"name": "b", "description": "Lose 3 combats in a row at Level 8+", "requiredValue": 3},
            ],
        },
        "DA_New19": {"requiredPlayerLevel": 0, "conditions": [{"name": "c", "description": "Field <b>two</b> Mages.", "requiredValue": 2}]},
    },
}
UNLOCKABLE_FR = {"data": {"DA_Alistar19": {"conditions": [{"description": "Une Cotte de mailles équipée sur un Lanceur."}]}}}


def test_quests_from_data_dragon_are_compared_with_the_hand_table():
    from autotft.gamedata.unlocks import merge_unlocks, parse_unlockables

    hand = {k: v for k, v in UNLOCKS[19].items() if k in ("DA_Alistar19", "DA_Pyke19", "DA_Rakan19", "DA_Vladimir19")}
    names = {"DA_New19": ("Newcomer", 3)}
    fetched = parse_unlockables(UNLOCKABLE, names, UNLOCKABLE_FR)
    assert fetched["DA_Alistar19"].how == "A Chain Vest equipped to a Caster." and fetched["DA_Alistar19"].level == 7
    assert fetched["DA_Alistar19"].local == "Une Cotte de mailles équipée sur un Lanceur."
    merged, changes = merge_unlocks(hand, fetched)
    # Same numbers and level: the hand wording stays, with the client's text beside it.
    assert merged["DA_Alistar19"].how == hand["DA_Alistar19"].how and merged["DA_Alistar19"].local
    assert merged["DA_Rakan19"] == hand["DA_Rakan19"]  # the level written in the quest counts
    # A patch changed Pyke's gold: Riot's text wins and the change is listed.
    assert merged["DA_Pyke19"].how == "Have 95 or more gold at the end of combat."
    assert merged["DA_New19"].name == "Newcomer" and merged["DA_New19"].cost == 3
    assert "DA_Vladimir19" not in merged
    assert any(c.startswith("Pyke:") for c in changes) and any("Newcomer: new" in c for c in changes)
    assert "Vladimir: no longer locked" in changes and not any(c.startswith(("Alistar", "Rakan")) for c in changes)


def test_quests_saved_and_used_by_the_pages(tmp_path, monkeypatch, gamedata):
    import httpx

    from autotft import cli
    from autotft.config import Settings
    from autotft.gamedata import unlocks

    monkeypatch.setattr(unlocks, "_FETCHED", {})
    settings = Settings(data_dir=tmp_path)
    data = replace(gamedata, source="ddragon:16.24.1")

    def handler(request):
        if request.url.path.endswith("/en_US/tft-unlockable.json"):
            return httpx.Response(200, json=UNLOCKABLE)
        if request.url.path.endswith("/fr_FR/tft-unlockable.json"):
            return httpx.Response(200, json=UNLOCKABLE_FR)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        changes = cli.refresh_unlocks(settings, data, client)
    assert changes and settings.unlocks_path.is_file()
    assert unlock_info(19, "DA_Pyke19")["how"].startswith("Have 95") and unlock_info(19, "DA_Vladimir19") is None
    monkeypatch.setattr(unlocks, "_FETCHED", {})
    assert unlock_info(19, "DA_Vladimir19") is not None  # back to the hand table
    unlocks.load_unlocks(settings.unlocks_path)
    assert unlock_info(19, "DA_Alistar19")["local"].startswith("Une Cotte")

    monkeypatch.setattr(unlocks, "_FETCHED", {})
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(404))) as client:
        assert cli.refresh_unlocks(settings, data, client) is None  # no file for this version
    assert unlock_info(19, "DA_Vladimir19") is not None
