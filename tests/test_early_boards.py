"""Early boards of a comp: one board per level that leads to it, and who holds its items early (fake data)."""

import html

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.gamedata.unlocks import Unlock
from autotft.meta import early_boards as eb
from autotft.meta.early import early_guide
from autotft.meta.holders import item_profiles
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
        levels = comp["early_boards"]["levels"]
        assert [lv["level"] for lv in levels] == sorted(eb.LEVELS)
        final = {u["id"] for u in comp["units"]}
        for lv in levels:
            ids = [u["id"] for u in lv["units"]]
            assert len(ids) == len(set(ids)) == lv["level"]
            assert lv["stage"] == eb.STAGES[lv["level"]]
            most_threes, most_fours = eb.LEVELS[lv["level"]]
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


def test_the_items_go_on_the_early_holders(gamedata):
    _, comps = comps_by_id(gamedata)
    sniper = comps["sniper-kai-sa"]["early_boards"]
    # Kai'Sa is a 2-cost carry: her items go straight on her, and she holds them from level 4.
    carry_items, tank_items = sniper["items"]
    assert carry_items["unit"]["name"] == "Kai'Sa" and carry_items["self"]
    level4 = {u["name"]: u for u in sniper["levels"][0]["units"]}
    assert level4["Kai'Sa"]["holds"] == "carry"
    assert [i["name"] for i in level4["Kai'Sa"]["items"]] == [i["name"] for i in carry_items["items"]]
    # Yorick, the tank holder, is cheap: his own items stay on him.
    assert tank_items["unit"]["name"] == "Yorick" and tank_items["self"]
    assert level4["Yorick"]["holds"] == "second"

    penta = comps["pentakill-karthus"]
    karthus, mordekaiser = penta["early_boards"]["items"]
    # The carry's items follow the comp's early holder, the one the game plan names.
    holder = penta["early_holder"]
    assert karthus["unit"]["name"] == "Karthus" and not karthus["self"]
    assert karthus["early"][0]["id"] == holder["id"]
    assert [e["id"] for e in karthus["early"][1:]] == [a["id"] for a in holder["alternatives"]]
    first = {u["id"]: u for u in penta["early_boards"]["levels"][0]["units"]}
    assert first[holder["id"]]["holds"] == "carry"
    # Yorick (1-cost) wears Mordekaiser's tank items in other comps.
    assert mordekaiser["early"][0]["name"] == "Yorick"
    for lv in penta["early_boards"]["levels"]:
        names = {u["name"]: u for u in lv["units"]}
        if "Mordekaiser" in names:
            assert names["Mordekaiser"]["holds"] == "second"


def test_locked_champions_wait(gamedata, monkeypatch):
    locked = {"TFT19_Kaisa": Unlock("Kai'Sa", 2, "Do a quest."), "TFT19_Akali": Unlock("Akali", 1, "Do a quest.")}
    monkeypatch.setattr(eb, "unlocks_for", lambda set_number: locked)
    _, comps = comps_by_id(gamedata)
    for comp in comps.values():
        for lv in comp["early_boards"]["levels"]:
            n = sum(1 for u in lv["units"] if u["id"] in locked)
            # None around 2-1, then one more per level at most.
            assert n <= eb.LOCKED[lv["level"]]


def test_no_boards_without_game_data(gamedata):
    _, comps = comps_by_id(gamedata)
    assert eb.early_boards(comps["sniper-kai-sa"], None, item_profiles(synthetic_boards(10), gamedata)) is None


def test_early_boards_on_the_pages(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path, api_key="RGAPI-test")
    stats, _ = comps_by_id(gamedata)
    stats["early"] = early_guide(gamedata, stats["comps"])
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    sheet = html.unescape(client.get("/comp/sniper-kai-sa").text)
    assert "Early game, level by level" in sheet and "Level 4" in sheet and "Level 7" in sheet
    assert "<b>Kai'Sa</b>'s items:" in sheet and "straight on Kai'Sa, who stays in the comp" in sheet
    early = html.unescape(client.get("/early").text)
    # The Early game page opens with the level-4 board of each good comp.
    assert 'href="#by-comp"' in early and "Pentakill Karthus" in early and "levels 5 to 7" in early
