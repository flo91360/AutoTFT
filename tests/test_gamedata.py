from dataclasses import replace
from pathlib import Path

import pytest

from autotft.gamedata.cdragon import asset_url, parse_gamedata, parse_planner_codes, pick_set
from autotft.gamedata.models import GameData, Item, prettify_api_name

from conftest import cdragon_json, planner_json


def test_picks_newest_standard_set():
    number, mutator, entry = pick_set(cdragon_json())
    assert (number, mutator, entry["name"]) == (19, "TFTSet19", "Prismatic Tour")


def test_pick_specific_set_and_missing_set():
    assert pick_set(cdragon_json(), 18)[1] == "TFTSet18"
    with pytest.raises(ValueError):
        pick_set(cdragon_json(), 42)


def test_champions_are_filtered_and_linked_to_traits(gamedata):
    assert gamedata.set_number == 19 and gamedata.set_mutator == "TFTSet19"
    assert len(gamedata.champions) == 12
    assert "TFT19_TrainingDummy" not in gamedata.champions
    assert "TFT19_Summon_Wisp" not in gamedata.champions
    karthus = gamedata.champions["TFT19_Karthus"]
    assert karthus.cost == 4
    assert karthus.traits == ("TFT19_Pentakill", "TFT19_Mystic")
    assert gamedata.champions["TFT19_Sona"].cost == 7


def test_planner_codes_from_file_or_alphabetical_fallback(gamedata):
    assert gamedata.champions["TFT19_Ahri"].planner_code == 1  # first alphabetically
    with_codes = parse_planner_codes(planner_json(with_codes=True), "TFTSet19")
    without_codes = parse_planner_codes(planner_json(with_codes=False), "TFTSet19")
    assert with_codes == without_codes
    assert parse_planner_codes(None, "TFTSet19") == {}


def test_item_kinds_and_augments(gamedata):
    kinds = {api: item.kind for api, item in gamedata.items.items()}
    assert kinds["TFT_Item_BFSword"] == "component"
    assert kinds["TFT_Item_InfinityEdge"] == "completed"
    assert kinds["TFT19_Item_PentakillEmblemItem"] == "emblem"
    assert kinds["TFT5_Item_InfinityEdgeRadiant"] == "radiant"
    assert kinds["TFT_Item_Artifact_Deathblade"] == "artifact"
    assert gamedata.components_of("TFT_Item_InfinityEdge") == ("TFT_Item_BFSword", "TFT_Item_SparringGloves")
    assert "TFT19_Augment_PentakillQuest" in gamedata.augments
    assert "TFT19_Augment_PentakillQuest" not in gamedata.items
    assert gamedata.trait_name("TFT19_KDA") == "K/DA"
    assert gamedata.traits["TFT19_Maestro"].is_unique


def test_tank_items_from_the_recipes(gamedata):
    radiant = Item("DA_WarmogsArmorRadiant", "Radiant Warmog's Armor", "radiant")
    gd = replace(gamedata, items={**gamedata.items, radiant.api_name: radiant})
    assert gd.tank_items == {
        "TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest", "TFT_Item_DragonsClaw", "DA_WarmogsArmorRadiant"
    }
    assert not gd.is_tank_item("TFT_Item_InfinityEdge") and not gd.is_tank_item("TFT_Item_ChainVest")


def test_asset_url():
    assert asset_url("ASSETS/Maps/TFT/Icons/Items/TFT_Item_BFSword.TFT_Set13.tex") == (
        "https://raw.communitydragon.org/latest/game/assets/maps/tft/icons/items/tft_item_bfsword.tft_set13.png"
    )
    assert asset_url(None) is None


def test_roundtrip_save_load(tmp_path: Path, gamedata):
    path = tmp_path / "gamedata.json"
    gamedata.save(path)
    loaded = GameData.load(path)
    assert loaded == gamedata


def test_prettify_fallback_names(gamedata):
    assert prettify_api_name("TFT_Item_InfinityEdge") == "Infinity Edge"
    assert prettify_api_name("TFT19_Augment_PentakillQuest") == "Pentakill Quest"
    assert gamedata.champion_name("TFT19_Unknown") == "Unknown"


def test_tolerates_missing_fields():
    data = {"setData": [{"mutator": "TFTSet19", "number": 19, "champions": [{"apiName": "TFT19_X", "cost": 2,
             "traits": ["Weird"]}], "traits": [{"apiName": "TFT19_T"}]}], "items": [{"apiName": "TFT_Item_Foo"}]}
    gamedata = parse_gamedata(data)
    assert gamedata.champions["TFT19_X"].traits == ("Weird",)
    assert gamedata.items["TFT_Item_Foo"].kind == "other"
