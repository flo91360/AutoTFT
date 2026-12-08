"""Early game guide: synergies of cheap champions, from the champions' traits (fake data)."""

import html
from dataclasses import replace

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.early import SIZES, early_guide
from autotft.meta.infer import carry_inferred, enrich_gamedata, infer_champion_traits
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards


def names(board):
    return {u["name"] for u in board["units"]}


def traits_of(board):
    return {(t["name"], t["count"]) for t in board["traits"]}


def test_best_boards_activate_the_most_synergies(gamedata):
    guide = early_guide(gamedata)
    four = guide["boards"][0]
    assert four["size"] == 4 and four["stage"] == "2-1"
    # Cheap champions only: Bruiser and Sniper with Pentakill and K/DA one unit away.
    assert names(four["cheap"][0]) == {"Akali", "Kai'Sa", "Olaf", "Yorick"}
    assert traits_of(four["cheap"][0]) == {("Bruiser", 2), ("Sniper", 2)}
    # A boxed Evelynn completes K/DA on top of both.
    best = four["with_three"][0]
    assert names(best) == {"Akali", "Kai'Sa", "Evelynn", "Yorick"}
    assert traits_of(best) == {("K/DA", 3), ("Sniper", 2), ("Bruiser", 2)}
    yorick = next(u for u in best["units"] if u["name"] == "Yorick")
    assert {"id": "TFT19_Olaf", "name": "Olaf", "cost": 2} in yorick["or"]  # ids mark the locked ones


def test_board_rules(gamedata):
    guide = early_guide(gamedata)
    costs = {c.name: c.cost for c in gamedata.champions.values()}
    for size in guide["boards"]:
        for kind in ("cheap", "with_three"):
            for board in size[kind]:
                assert len(board["units"]) == size["size"]
                threes = sum(1 for u in board["units"] if costs[u["name"]] == 3)
                assert threes <= SIZES[size["size"]]
                assert (threes == 0) == (kind == "cheap")
                assert all(costs[u["name"]] <= 3 for u in board["units"])
                # Single-champion traits are not synergies.
                assert all(t["name"] != "Maestro" for t in board["traits"])


def test_synergy_map_and_traits(gamedata):
    guide = early_guide(gamedata)
    akali = next(c for c in guide["champions"] if c["name"] == "Akali")
    assert akali["partners"][0] == {"id": "TFT19_Kaisa", "name": "Kai'Sa", "cost": 2, "shared": ["K/DA", "Sniper"]}
    bruiser = next(t for t in guide["traits"] if t["name"] == "Bruiser")
    assert bruiser["carriers"] == {"1": ["Yorick"], "2": ["Olaf"], "3": ["Evelynn", "Mordekaiser"]}
    assert guide["hubs"] and all(0 < h["share"] <= 1 for h in guide["hubs"])


def test_boards_lead_to_meta_comps(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    guide = early_guide(gamedata, stats["comps"])
    leads = [c for size in guide["boards"] for kind in ("cheap", "with_three") for b in size[kind] for c in b["leads_to"]]
    assert leads and all(c["tier"] in "SABC" for c in leads)


def test_no_guide_without_traits(gamedata):
    assert early_guide(None)["boards"] == []
    bare = replace(gamedata, champions={k: replace(c, traits=()) for k, c in gamedata.champions.items()})
    assert early_guide(bare) == {"boards": [], "hubs": [], "champions": [], "traits": []}


def test_inferred_traits_are_kept_and_refreshed(gamedata):
    bare = replace(
        gamedata,
        champions={k: replace(c, traits=()) for k, c in gamedata.champions.items()},
        traits={k: replace(t, breakpoints=()) for k, t in gamedata.traits.items()},
    )
    kept = carry_inferred(bare, gamedata)
    assert kept.champions["TFT19_Yorick"].traits == gamedata.champions["TFT19_Yorick"].traits
    assert kept.traits["TFT19_Bruiser"].breakpoints == (2, 4, 6)
    other_set = replace(bare, set_number=bare.set_number + 1)
    assert carry_inferred(other_set, gamedata) is other_set

    # Forced, the traits are read from the games again even where some are set.
    wrong = replace(
        gamedata, champions={**gamedata.champions, "TFT19_Yorick": replace(gamedata.champions["TFT19_Yorick"], traits=("TFT19_Sniper",))}
    )
    boards = synthetic_boards(60)
    fixed, report = enrich_gamedata(wrong, boards, force=True)
    assert fixed.champions["TFT19_Yorick"].traits == infer_champion_traits(boards)["TFT19_Yorick"]
    assert fixed.champions["TFT19_Yorick"].traits != ("TFT19_Sniper",)
    assert report["champions"] >= 1
    untouched, _ = enrich_gamedata(wrong, synthetic_boards(60))
    assert untouched.champions["TFT19_Yorick"].traits == ("TFT19_Sniper",)


def test_early_page(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path, api_key="RGAPI-test")
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    assert "built with the next update" in html.unescape(client.get("/early").text)
    stats["early"] = early_guide(gamedata, stats["comps"])
    save_stats(stats, settings.stats_path)
    page = html.unescape(client.get("/early").text)
    assert "Synergy map" in page and "With a 3-cost" in page and "Evelynn" in page
