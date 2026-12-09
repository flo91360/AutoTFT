"""Openers: early boards that lead to each comp, and who holds its items early (fake data)."""

import html

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.openers import LEVELS, STAGES, comp_openers, item_profiles
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards


def comps_by_id(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    return stats, {c["id"]: c for c in stats["comps"]}


def test_every_comp_gets_one_board_per_level(gamedata):
    stats, _ = comps_by_id(gamedata)
    costs = {c.api_name: c.cost for c in gamedata.champions.values()}
    for comp in stats["comps"]:
        levels = comp["openers"]["levels"]
        assert [lv["level"] for lv in levels] == sorted(LEVELS)
        final = {u["id"] for u in comp["units"]}
        for lv in levels:
            ids = [u["id"] for u in lv["units"]]
            assert len(ids) == len(set(ids)) == lv["level"]
            assert lv["stage"] == STAGES[lv["level"]]
            most_threes, most_fours = LEVELS[lv["level"]]
            assert sum(1 for i in ids if costs[i] == 3) <= most_threes
            assert sum(1 for i in ids if costs[i] == 4) <= most_fours
            assert all(costs[i] <= 4 for i in ids)
            # A 4-cost only shows up when the comp plays it.
            assert all(i in final for i in ids if costs[i] == 4)
            assert any(u["keep"] for u in lv["units"])
            # Only reached synergies are listed: Sniper (2, 4) with 3 units still counts.
            assert all(t["count"] >= 2 for t in lv["traits"])
        # Each level keeps most of the board before: a plan, not unrelated boards.
        for before, after in zip(levels, levels[1:]):
            kept = {u["id"] for u in before["units"]} & {u["id"] for u in after["units"]}
            assert len(kept) >= before["level"] - 1


def test_the_items_go_on_cheap_champions_that_use_them(gamedata):
    _, comps = comps_by_id(gamedata)
    sniper = comps["sniper-kai-sa"]["openers"]
    # Kai'Sa is a 2-cost carry: her items go straight on her, and she holds them from level 4.
    assert sniper["items"][0]["unit"]["name"] == "Kai'Sa"
    assert sniper["items"][0]["early"][0]["name"] == "Kai'Sa"
    level4 = {u["name"]: u for u in sniper["levels"][0]["units"]}
    assert level4["Kai'Sa"]["holds"] == "carry"
    assert level4["Yorick"]["holds"] == "second"

    penta = comps["pentakill-karthus"]["openers"]
    karthus, mordekaiser = penta["items"]
    # No cheap champion holds ability power items in these games: hold the components.
    assert karthus["unit"]["name"] == "Karthus" and karthus["early"] == []
    # Yorick (1-cost) wears Mordekaiser's tank items in other comps.
    assert mordekaiser["early"][0]["name"] == "Yorick"
    for lv in penta["levels"]:
        names = {u["name"]: u for u in lv["units"]}
        if "Mordekaiser" in names:
            assert names["Mordekaiser"]["holds"] == "second"


def test_item_profiles_weigh_items_by_role(gamedata):
    profiles = item_profiles(synthetic_boards(60), gamedata)
    tank = {"TFT_Item_WarmogsArmor": 1.0, "TFT_Item_BrambleVest": 0.8}
    assert profiles.fit("TFT19_Yorick", tank) > 0.5
    assert profiles.fit("TFT19_Kaisa", tank) < 0.1
    assert profiles.fit("TFT19_Nobody", tank) == 0.0
    assert profiles.fit("TFT19_Yorick", {}) == 0.0


def test_no_openers_without_game_data(gamedata):
    _, comps = comps_by_id(gamedata)
    comp = comps["sniper-kai-sa"]
    profiles = item_profiles(synthetic_boards(10), gamedata)
    assert comp_openers(comp, None, profiles) is None


def test_openers_on_the_pages(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path, api_key="RGAPI-test")
    stats, _ = comps_by_id(gamedata)
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    sheet = html.unescape(client.get("/comp/sniper-kai-sa").text)
    assert "Early game" in sheet and "Level 4" in sheet and "Level 7" in sheet
    assert "Who holds the items early" in sheet and "straight on Kai'Sa" in sheet
    early = html.unescape(client.get("/early").text)
    # The early page lists the opener of each good comp, even before the synergy guide exists.
    assert "Opener of each comp" in early and "Pentakill Karthus" in early
