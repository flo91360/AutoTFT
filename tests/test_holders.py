"""Who holds the main carry's items before the carry is found (fake data)."""

import html
from collections import Counter

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.boards import Board, Unit
from autotft.meta.early import early_guide
from autotft.meta.holders import ItemProfile, damage_kind, early_holder, item_profiles
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards

AP = ["TFT_Item_RabadonsDeathcap", "TFT_Item_JeweledGauntlet", "TFT_Item_BlueBuff"]


def by_name(stats):
    return {c["name"]: c for c in stats["comps"]}


def test_each_comp_gets_an_early_holder(gamedata):
    comps = by_name(build_stats(synthetic_boards(60), gamedata))
    karthus = comps["Pentakill Karthus"]["early_holder"]
    # Olaf shares Pentakill and stays on the board; Yorick shares it too but holds tank items.
    assert karthus["self"] is False and karthus["name"] == "Olaf" and karthus["cost"] <= 2
    assert karthus["carry"] == "Karthus" and karthus["kind"] == "magic damage"
    assert "Pentakill" in karthus["shared_traits"] and karthus["reasons"]
    assert "Yorick" not in {karthus["name"], *(a["name"] for a in karthus["alternatives"])}
    # Kai'Sa holds attack items in the games, so the magic carry's items go to Akali.
    ahri = comps["K/DA Ahri"]["early_holder"]
    assert ahri["name"] == "Akali"
    # A 2-cost carry is there from the start: it holds its own items.
    assert comps["Sniper Kai'Sa"]["early_holder"] == {"carry": "Kai'Sa", "kind": "attack damage", "self": True}


def test_item_profiles_read_every_board(gamedata):
    profiles = item_profiles(synthetic_boards(60), gamedata)
    assert damage_kind(profiles["TFT19_Yorick"].components) == "tank"
    assert damage_kind(profiles["TFT19_Kaisa"].components) == "attack"
    assert damage_kind(profiles["TFT19_Karthus"].components) == "magic"
    assert "TFT19_Olaf" not in profiles  # never holds items
    assert item_profiles([], None) == {}


def test_item_data_beats_a_unit_without_items(gamedata):
    comp = {
        "carry": {"id": "TFT19_Karthus", "name": "Karthus", "items": [{"id": i} for i in AP]},
        "units": [{"id": "TFT19_Olaf", "frequency": 0.6}, {"id": "TFT19_Jhin", "frequency": 0.6}],
        "traits": [],
    }
    magic = Counter({"TFT_Item_NeedlesslyLargeRod": 40, "TFT_Item_TearOfTheGoddess": 20})
    # Without data, Olaf wins on the shared Pentakill.
    assert early_holder(comp, {}, gamedata)["name"] == "Olaf"
    # Jhin seen with magic items in many games takes over, and says so.
    holder = early_holder(comp, {"TFT19_Jhin": ItemProfile(magic, 60)}, gamedata)
    assert holder["name"] == "Jhin" and holder["from_data"] and holder["item_fit"] > 0.9
    assert any("same kind of items" in r for r in holder["reasons"])
    assert holder["alternatives"][0]["name"] == "Olaf"


def test_a_locked_champion_does_not_hold_the_items_early(gamedata, monkeypatch):
    from autotft.gamedata.unlocks import Unlock
    from autotft.meta import holders

    comp = {
        "carry": {"id": "TFT19_Karthus", "name": "Karthus", "items": [{"id": i} for i in AP]},
        "units": [{"id": "TFT19_Olaf", "frequency": 0.6}, {"id": "TFT19_Jhin", "frequency": 0.6}],
        "traits": [],
    }
    magic = Counter({"TFT_Item_NeedlesslyLargeRod": 40, "TFT_Item_TearOfTheGoddess": 20})
    profiles = {"TFT19_Jhin": ItemProfile(magic, 60)}
    assert early_holder(comp, profiles, gamedata)["name"] == "Jhin"
    # Locked, Jhin is not in the shop when the first items come: Olaf holds them instead.
    monkeypatch.setattr(holders, "unlocks_for", lambda n: {"TFT19_Jhin": Unlock("Jhin", 2, "Do a quest.")})
    holder = early_holder(comp, profiles, gamedata)
    assert holder["name"] == "Olaf"
    assert "Jhin" not in [a["name"] for a in holder["alternatives"]][:1]


def test_no_holder_without_carry_or_game_data(gamedata):
    assert early_holder({"carry": None}, {}, gamedata) is None
    comp = {"carry": {"id": "TFT19_Karthus", "name": "Karthus", "items": []}}
    assert early_holder(comp, {}, None) is None
    assert early_holder({"carry": {"id": "Unknown", "name": "?", "items": []}}, {}, gamedata) is None


def test_three_costs_only_for_expensive_carries(gamedata):
    comp = {"carry": {"id": "TFT19_Karthus", "name": "Karthus", "items": []}, "units": [], "traits": []}
    boards = [
        Board("m", "p", 1, 8, "16.24", (), (Unit("TFT19_Mordekaiser", 2, tuple(AP)),), ()) for _ in range(5)
    ]
    holder = early_holder(comp, item_profiles(boards, gamedata), gamedata)
    assert holder["cost"] <= 3


def test_pages_show_the_early_holder(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path, api_key="RGAPI-test")
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    stats["early"] = early_guide(gamedata, stats["comps"])
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    karthus = by_name(stats)["Pentakill Karthus"]
    sheet = html.unescape(client.get(f"/comp/{karthus['id']}").text)
    assert "Until Karthus:" in sheet and "Why Olaf:" in sheet and "move them to Karthus" in sheet
    tier_list = html.unescape(client.get("/").text)
    assert "Until Karthus:" in tier_list and "straight on Kai'Sa" in tier_list
    leads = [c for s in stats["early"]["boards"] for k in ("cheap", "with_three") for b in s[k] for c in b["leads_to"]]
    assert any(c["holder"] for c in leads)
    early = html.unescape(client.get("/early").text)
    assert "'s items on " in early
