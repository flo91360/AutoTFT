import dataclasses

import pytest

from autotft.meta.boards import Board, TraitState, Unit
from autotft.meta.comps import (
    ClusterOptions,
    cluster_boards,
    find_carry,
    find_main_trait,
    profile_similarity,
    weighted_jaccard,
)
from autotft.meta.stats import (
    StatsOptions,
    build_stats,
    game_plan,
    load_stats,
    save_stats,
    select_patches,
    shrunk_mean,
    tier_for,
)
from autotft.planner import decode_team

from conftest import synthetic_boards


@pytest.fixture(scope="module")
def boards():
    return synthetic_boards(60)


def first_board_with(boards, carry):
    return next(b for b in boards if any(u.character_id == carry and len(u.items) >= 3 for u in b.units))


def test_carry_and_main_trait(gamedata, boards):
    pentakill = first_board_with(boards, "TFT19_Karthus")
    # Karthus and Mordekaiser both hold 3 items: the higher cost wins.
    assert find_carry(pentakill, gamedata) == "TFT19_Karthus"
    # The unique Maestro trait never names a comp.
    assert find_main_trait(pentakill, gamedata) == "TFT19_Pentakill"
    sniper = first_board_with(boards, "TFT19_Kaisa")
    assert find_carry(sniper, gamedata) == "TFT19_Kaisa"
    assert find_main_trait(sniper, gamedata) == "TFT19_Sniper"


def test_clustering_finds_the_three_archetypes(gamedata, boards):
    comps, unclassified = cluster_boards(boards, gamedata)
    assert sorted(c.name for c in comps) == ["K/DA Ahri", "Pentakill Karthus", "Sniper Kai'Sa"]
    assert unclassified == []
    assert sum(len(c.boards) for c in comps) == len(boards)
    assert len({c.id for c in comps}) == 3


def test_board_without_items_joins_the_closest_comp(gamedata, boards):
    pentakill = first_board_with(boards, "TFT19_Karthus")
    bare = dataclasses.replace(
        pentakill, match_id="BARE", units=tuple(Unit(u.character_id, u.stars) for u in pentakill.units)
    )
    comps, _ = cluster_boards([*boards, bare], gamedata)
    owner = next(c for c in comps if any(b.match_id == "BARE" for b in c.boards))
    assert owner.name == "Pentakill Karthus"


def test_clustering_without_game_data(boards):
    comps, _ = cluster_boards(boards, None)
    assert len(comps) == 3


def test_stats_rank_and_describe_comps(gamedata, boards):
    stats = build_stats(boards, gamedata, patches=["16.24"])
    assert [c["name"] for c in stats["comps"]] == ["Pentakill Karthus", "K/DA Ahri", "Sniper Kai'Sa"]
    assert stats["boards"] == 480 and stats["matches"] == 60 and stats["unclassified_boards"] == 0
    assert stats["set_number"] == 19 and stats["patches"] == ["16.24"]

    best, middle, worst = stats["comps"]
    assert best["avg_placement"] < middle["avg_placement"] < worst["avg_placement"]
    assert best["tier"] == "S" and worst["tier"] == "D"
    assert best["games"] == 160 and best["play_rate"] == pytest.approx(1 / 3, abs=1e-3)

    # Game plans follow the carry: Kai'Sa is a 2-cost that ends 3-star.
    assert worst["plan"]["style"] == "reroll" and worst["plan"]["summary"] == "Reroll at level 6"
    assert best["plan"]["style"] == "standard"

    # Carry, items and the components to slam first.
    assert best["carry"]["id"] == "TFT19_Karthus" and best["carry"]["three_star_rate"] == 0
    assert {i["name"] for i in best["carry"]["items"][:3]} == {
        "Rabadon's Deathcap",
        "Jeweled Gauntlet",
        "Blue Buff",
    }
    assert [h["id"] for h in best["item_holders"]] == ["TFT19_Mordekaiser"]
    assert best["key_components"][0]["name"] == "Needlessly Large Rod"

    # Key units: the carry, the other item holder, then the most played unit; stars and items.
    keys = best["key_units"]
    assert [k["id"] for k in keys[:2]] == ["TFT19_Karthus", "TFT19_Mordekaiser"] and len(keys) == 3
    assert keys[0]["stars"] == 2 and keys[0]["three_star_rate"] == 0
    assert {i["name"] for i in keys[0]["items"]} == {"Rabadon's Deathcap", "Jeweled Gauntlet", "Blue Buff"}
    assert len(keys[1]["items"]) == 3 and keys[2]["items"] == []
    kaisa = next(k for k in worst["key_units"] if k["id"] == "TFT19_Kaisa")
    assert kaisa["stars"] == 3 and kaisa["three_star_rate"] == 1
    assert all("stars" in u for u in best["units"])
    assert [h["id"] for h in worst["item_holders"]] == ["TFT19_Yorick"]

    # Units, final board and the Team Planner code.
    core = {u["id"] for u in best["units"] if u["role"] == "core"}
    assert {"TFT19_Karthus", "TFT19_Mordekaiser", "TFT19_Yorick", "TFT19_Olaf", "TFT19_Kayle"} <= core
    assert "TFT19_TrainingDummy" not in {u["id"] for u in best["units"]}
    assert len(best["final_board"]) == 8
    assert set(decode_team(best["planner_code"], gamedata)) == {u["id"] for u in best["units"]}
    assert best["main_trait"]["name"] == "Pentakill"
    assert any(t["name"] == "Pentakill" and t["units"] == 5 for t in best["traits"])


def test_augment_overview(gamedata, boards):
    stats = build_stats(boards, gamedata)
    rows = {a["name"]: a for a in stats["augments"]}
    assert stats["augments"][0]["name"] == "Pentakill Quest"
    # Ascension is in every pool, so it averages exactly 4.5.
    assert rows["Ascension"]["avg_placement"] == pytest.approx(4.5)
    assert rows["Rich Get Richer"]["avg_placement"] > rows["Ascension"]["avg_placement"]
    assert set(rows["Ascension"]["by_stage"]) == {"2-1", "3-2", "4-2"}


def test_augment_delta_inside_a_comp(gamedata):
    units = (
        Unit("TFT19_Karthus", 2, ("TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff")),
        Unit("TFT19_Mordekaiser", 2),
        Unit("TFT19_Yorick", 2),
        Unit("TFT19_Olaf", 2),
    )
    traits = (TraitState("TFT19_Pentakill", 4, 1, 1, 3),)
    boards = [
        Board(
            match_id=f"M{i}",
            puuid=f"P{i}",
            placement=2 if i % 2 == 0 else 7,
            level=8,
            patch="16.24",
            augments=("TFT_Augment_Ascension",) if i % 2 == 0 else ("TFT_Augment_RichGetRicher",),
            units=units,
            traits=traits,
        )
        for i in range(40)
    ]
    stats = build_stats(boards, gamedata, options=StatsOptions(cluster=ClusterOptions(min_comp_boards=5)))
    (comp,) = stats["comps"]
    deltas = {a["name"]: a["delta"] for a in comp["augments"]}
    assert deltas["Ascension"] < 0 < deltas["Rich Get Richer"]
    assert comp["augments"][0]["name"] == "Ascension"


def test_no_boards():
    stats = build_stats([], None)
    assert stats["comps"] == [] and stats["augments"] == [] and stats["boards"] == 0


def test_save_and_load_stats(tmp_path, gamedata, boards):
    stats = build_stats(boards, gamedata)
    path = tmp_path / "out" / "stats.json"
    save_stats(stats, path)
    assert load_stats(path) == stats
    assert load_stats(tmp_path / "missing.json") is None


def test_helpers():
    assert [tier_for(x) for x in (3.9, 4.25, 4.4, 4.6, 5.2)] == ["S", "A", "B", "C", "D"]
    assert shrunk_mean(10.0, 5, 4.5, 20) == pytest.approx((10 + 90) / 25)
    assert select_patches([("16.24", 100), ("16.23", 400), ("16.22", 900)], 300) == ["16.24", "16.23"]
    assert select_patches([("16.24", 500)], 300) == ["16.24"]
    assert game_plan(1, 0.8, 7.5)["summary"] == "Reroll at level 5"
    assert game_plan(5, 0.0, 8.5)["style"] == "fast9"
    assert game_plan(4, 0.1, 8.1)["style"] == "standard"
    assert game_plan(3, 0.1, 8.0)["style"] == "standard"  # a 3-cost carry that rarely 3-stars
    assert weighted_jaccard(["a", "b"], {"a": 1.0, "b": 1.0}) == 1.0
    assert weighted_jaccard(["a"], {"a": 1.0, "b": 1.0}) == 0.5
    assert profile_similarity({"a": 1.0}, {"a": 1.0, "b": 1.0}) == 0.5
