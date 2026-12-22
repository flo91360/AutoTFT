import dataclasses

import pytest

from autotft.meta.boards import Board, TraitState, Unit
from autotft.gamedata.models import Champion
from autotft.meta.comps import (
    ClusterOptions,
    cluster_boards,
    find_carry,
    find_main_trait,
    match_comp,
    profile_similarity,
    weighted_jaccard,
)
from autotft.meta.stats import (
    StatsOptions,
    _Names,
    build_stats,
    game_plan,
    level_baseline,
    load_stats,
    margin95,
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
    # S and A need the whole margin of error on the good side; B and C are the unsure middle.
    assert tier_for(4.2, 0.3) == "S" and tier_for(4.35, 0.2) == "A"
    assert tier_for(4.2, 0.6) == "B"  # better than 4.5 most likely, but not proven
    assert tier_for(4.55, 0.1) == "B" and tier_for(4.7, 0.1) == "C"
    assert tier_for(5.0, 0.3) == "D"
    assert tier_for(5.0, 0.9) == "C"  # it could still be average
    assert [tier_for(x) for x in (4.25, 4.4, 4.6, 4.8, 4.81)] == ["S", "A", "B", "C", "D"]  # the cuts
    assert margin95([1, 8] * 50) == pytest.approx(1.96 * 3.5 / 10)
    assert margin95([3]) == 3.5
    assert shrunk_mean(10.0, 5, 4.5, 20) == pytest.approx((10 + 90) / 25)
    assert select_patches([("16.24", 100), ("16.23", 400), ("16.22", 900)], 300) == ["16.24", "16.23"]
    assert select_patches([("16.24", 500)], 300) == ["16.24"]
    # The last argument is how many levels the comp's boards end above the boards at the same place.
    assert game_plan(1, 0.8, -0.6)["summary"] == "Reroll at level 5"
    assert game_plan(5, 0.0, 0.0)["style"] == "fast9"
    assert game_plan(5, 0.0, -0.6)["style"] == "standard"  # 5-cost carry, but its players stay level 8
    assert game_plan(4, 0.1, 0.0)["style"] == "standard"
    assert game_plan(4, 0.1, 0.4)["style"] == "fast9"
    assert game_plan(3, 0.1, 0.0)["style"] == "standard"  # a 3-cost carry that rarely 3-stars
    assert "0.4 level above" in game_plan(4, 0.1, 0.4)["detail"]
    assert weighted_jaccard(["a", "b"], {"a": 1.0, "b": 1.0}) == 1.0
    assert weighted_jaccard(["a"], {"a": 1.0, "b": 1.0}) == 0.5
    assert profile_similarity({"a": 1.0}, {"a": 1.0, "b": 1.0}) == 0.5


def pentakill_board(i: int, *, placement: int, level: int, extra: tuple[Unit, ...] = ()) -> Board:
    units = (
        Unit("TFT19_Karthus", 2, ("TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff")),
        Unit("TFT19_Mordekaiser", 2, ("TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest")),
        Unit("TFT19_Yorick", 2),
        Unit("TFT19_Olaf", 2),
    ) + extra
    return Board(
        match_id=f"M{i}",
        puuid=f"P{i}",
        placement=placement,
        level=level,
        patch="16.24",
        augments=(),
        units=units,
        traits=(TraitState("TFT19_Pentakill", 4, 1, 1, 3),),
    )


def test_seven_costs_never_carry(gamedata):
    # Sona (7-cost) holds the most items, but late-game capstones never define a comp.
    sona = Unit("TFT19_Sona", 1, ("TFT_Item_JeweledGauntlet", "TFT_Item_GuinsoosRageblade", "TFT_Item_InfinityEdge"))
    board = pentakill_board(0, placement=1, level=10, extra=(sona,))
    assert find_carry(board, gamedata) == "TFT19_Karthus"

    boards = [pentakill_board(i, placement=1 + i % 8, level=8, extra=(sona,) if i % 2 else ()) for i in range(40)]
    stats = build_stats(boards, gamedata, options=StatsOptions(cluster=ClusterOptions(min_comp_boards=5)))
    (comp,) = stats["comps"]
    assert comp["carry"]["id"] == "TFT19_Karthus"
    assert [u["name"] for u in comp["late_game"]] == ["Sona"]
    assert "TFT19_Sona" not in [k["id"] for k in comp["key_units"]]
    assert "TFT19_Sona" not in [h["id"] for h in comp["item_holders"]]


def test_plan_compares_levels_at_the_same_place(gamedata):
    # Winners end higher simply because they live longer: a comp that wins at level 9
    # while the other winners are at level 9 too does not "go fast 9".
    other = [pentakill_board(i, placement=p, level=9 if p <= 2 else 7) for i, p in enumerate([1, 2, 7, 8] * 10)]
    baseline = level_baseline(other)
    assert baseline[1] == 9 and baseline[8] == 7

    karthus = Unit("TFT19_Karthus", 2)
    ahri = (
        Unit("TFT19_Ahri", 2, ("TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff")),
        Unit("TFT19_Evelynn", 2),
        Unit("TFT19_Kaisa", 2),
    )
    kda = [
        Board(f"K{i}", f"Q{i}", p, 9 if p <= 2 else 7, "16.24", (), ahri + (karthus,), (TraitState("TFT19_KDA", 3, 1, 1, 3),))
        for i, p in enumerate([1, 2, 7, 8] * 10)
    ]
    stats = build_stats(other + kda, gamedata, options=StatsOptions(cluster=ClusterOptions(min_comp_boards=5)))
    by_name = {c["name"]: c for c in stats["comps"]}
    kda_comp = next(c for name, c in by_name.items() if "Ahri" in name)
    assert kda_comp["avg_level"] == pytest.approx(8.0)
    assert kda_comp["level_delta"] == pytest.approx(0.0)
    assert kda_comp["plan"]["style"] == "standard"  # Ahri is a 4-cost carry here


def test_margin_drives_the_tier_and_the_order(gamedata):
    # Same average place (2.5), but 10 games are not 200: the small sample stays near 4.5 and unproven.
    small = [pentakill_board(i, placement=1 + 3 * (i % 2), level=8) for i in range(10)]
    stats = build_stats(small, gamedata, options=StatsOptions(cluster=ClusterOptions(min_comp_boards=5)))
    (comp,) = stats["comps"]
    assert comp["avg_placement"] > 4.2 and comp["margin"] > 0.4 and comp["tier"] == "B" and comp["low_sample"]

    big = [pentakill_board(i, placement=1 + 3 * (i % 2), level=8) for i in range(200)]
    stats = build_stats(big, gamedata, options=StatsOptions(cluster=ClusterOptions(min_comp_boards=5)))
    (comp,) = stats["comps"]
    assert comp["margin"] < 0.25 and comp["tier"] == "S" and not comp["low_sample"]
    assert stats["learn_first"] == [comp["id"]]


def one_team(i: int, carry: str, placement: int, level: int) -> Board:
    """The same eight champions each time; only the one holding the items changes."""
    team = ("TFT19_Karthus", "TFT19_Mordekaiser", "TFT19_Yorick", "TFT19_Olaf", "TFT19_Kayle", "TFT19_Ahri")
    items = ("TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff", "TFT_Item_JeweledGauntlet")
    units = tuple(Unit(u, 2, items if u == carry else ()) for u in team)
    return Board(f"M{i}", f"P{i}", placement, level, "16.24", (), units, (TraitState("TFT19_Pentakill", 5, 1, 1, 3),))


def test_one_team_is_one_comp_whoever_ends_with_the_items(gamedata):
    # The games that go long end on Kayle and finish high, the others end on Karthus and finish low.
    long = [one_team(i, "TFT19_Kayle", 1 + i % 3, 9) for i in range(40)]
    short = [one_team(100 + i, "TFT19_Karthus", 5 + i % 4, 7) for i in range(60)]
    (comp,) = build_stats(long + short, gamedata)["comps"]
    assert comp["name"] == "Pentakill Karthus" and comp["games"] == 100
    assert comp["avg_placement_raw"] == pytest.approx(4.68, abs=0.02)  # every game counts, not the good half
    late, usual = comp["final_carries"][1], comp["final_carries"][0]
    assert (usual["name"], usual["share"], usual["level"], usual["top4_share"]) == ("Karthus", 0.6, 7.0, 0.0)
    assert (late["name"], late["share"], late["level"], late["top4_share"]) == ("Kayle", 0.4, 9.0, 1.0)
    assert late["avg_placement"] < comp["avg_placement_raw"] < usual["avg_placement"]
    # A board of that team belongs to the comp with either carry.
    assert match_comp(one_team(1, "TFT19_Kayle", 1, 9), [comp], gamedata) is comp


def test_a_small_group_joins_the_team_it_resembles(gamedata):
    # Half the champions are other ones: far enough for a comp of its own with many games, not with a few.
    def other_team(i: int) -> Board:
        team = ("TFT19_Karthus", "TFT19_Mordekaiser", "TFT19_Yorick", "TFT19_Olaf", "TFT19_Kaisa", "TFT19_Akali", "TFT19_Jhin")
        items = ("TFT_Item_InfinityEdge", "TFT_Item_GiantSlayer", "TFT_Item_GuinsoosRageblade")
        units = tuple(Unit(u, 2, items if u == "TFT19_Kaisa" else ()) for u in team)
        return Board(f"T{i}", f"R{i}", 1 + i % 3, 9, "16.24", (), units, (TraitState("TFT19_Sniper", 4, 2, 2, 2),))

    many = [one_team(i, "TFT19_Karthus", 1 + i % 8, 8) for i in range(2500)]
    comps, _ = cluster_boards([*many, *(other_team(i) for i in range(25))], gamedata)
    assert [len(c.boards) for c in comps] == [2525]
    comps, _ = cluster_boards([*many[:400], *(other_team(i) for i in range(100))], gamedata)
    assert sorted(len(c.boards) for c in comps) == [100, 400]


def test_the_carry_holds_the_damage_items(gamedata):
    tank = Unit("TFT19_Seraphine", 2, ("TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest", "TFT_Item_DragonsClaw"))
    carry = Unit("TFT19_Kaisa", 2, ("TFT_Item_GuinsoosRageblade", "TFT_Item_GiantSlayer"))
    board = Board("M", "P", 1, 8, "16.24", (), (tank, carry), ())
    assert find_carry(board, gamedata) == "TFT19_Kaisa"  # though the tank costs more and holds more
    assert find_carry(dataclasses.replace(board, units=(tank,)), gamedata) == "TFT19_Seraphine"


def test_two_teams_sharing_a_carry_stay_apart(gamedata, boards):
    items = ("TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff", "TFT_Item_JeweledGauntlet")
    other = tuple(Unit(u, 2, items if u == "TFT19_Karthus" else ()) for u in ("TFT19_Karthus", "TFT19_Kaisa", "TFT19_Evelynn"))
    solo = [
        Board(f"S{i}", f"Q{i}", 1 + i % 8, 8, "16.24", (), other, (TraitState("TFT19_Sniper", 2, 1, 1, 3),)) for i in range(40)
    ]
    comps, _ = cluster_boards([*boards, *solo], gamedata)
    with_karthus = [c for c in comps if c.carry == "TFT19_Karthus"]
    assert sorted(len(c.boards) for c in with_karthus) == [40, 160]


def test_champions_sharing_a_name_get_their_trait(gamedata):
    twin = Champion("TFT19_AkaliTrueDamage", "Akali", 5, ("TFT19_Sniper", "TFT19_Maestro"))
    gd = dataclasses.replace(gamedata, champions={**gamedata.champions, twin.api_name: twin})
    names = _Names(gd)
    assert names.champion("TFT19_Akali")["name"] == "Akali (K/DA)"
    assert names.champion("TFT19_AkaliTrueDamage")["name"] == "Akali (Sniper)"  # Maestro is unique
    assert names.champion("TFT19_Karthus")["name"] == "Karthus"


def test_recent_games_weigh_more_and_risk_profile():
    from autotft.meta.stats import placement_summary, recency_weigh, risk_profile

    day = 86_400_000
    old = [Board(f"o{i}", "p", 8, 8, "16.24", (), (), (), played_at=0 * day + 1) for i in range(20)]
    new = [Board(f"n{i}", "p", 1, 8, "16.24", (), (), (), played_at=10 * day) for i in range(20)]
    boards = old + new
    flat = placement_summary(boards, 40, prior_n=0)
    weigh = recency_weigh(boards, half_life_days=2.5)
    recent = placement_summary(boards, 40, prior_n=0, weigh=weigh)
    assert flat["avg_placement"] == 4.5
    assert recent["avg_placement"] < 1.5 and recent["win_rate"] > 0.9  # the old games count 1/16
    assert recent["margin"] >= flat["margin"]  # fewer effective games: a wider margin
    assert recency_weigh(boards, 0) is None
    assert recency_weigh([Board("x", "p", 1, 8, "16.24", (), (), ())], 2.5) is None  # no dates

    steady = risk_profile([2, 3, 4, 5, 3, 4, 5, 6, 2, 3] * 4)
    assert steady["style"] == "steady" and steady["bottom2_rate"] == 0
    assert risk_profile([1, 8, 1, 7, 2, 8, 1, 6, 8, 3] * 4)["style"] == "all-in"
    assert risk_profile([1, 8])["style"] is None  # too few games to say
    assert sum(steady["placements"]) == 1.0


def test_full_builds_of_three_items(gamedata):
    from autotft.meta.stats import _Names, build_table

    completed = [i for i, item in gamedata.items.items() if gamedata.item_kind(i) == "completed"][:5]
    a, b, c, d, e = completed
    component = next(i for i in gamedata.items if gamedata.item_kind(i) == "component")
    carry = "TFT19_Carry"

    def board(n, place, items):
        return Board(f"m{n}", "p", place, 8, "16.24", (), (Unit(carry, 2, tuple(items)),), ())

    boards = (
        [board(i, 2, [a, b, c]) for i in range(6)]
        + [board(10 + i, 6, [c, b, a]) for i in range(2)]  # same build, other order
        + [board(20 + i, 5, [a, d, e]) for i in range(6)]
        + [board(30 + i, 1, [a, b, component]) for i in range(9)]  # not a full build
        + [board(40, 1, [d, e, c])]  # too rare to list
    )
    rows = build_table(boards, carry, 4.0, 0, _Names(gamedata))
    assert [r["games"] for r in rows] == [8, 6]
    assert rows[0]["avg_placement"] == 3.0 and {i["id"] for i in rows[0]["items"]} == {a, b, c}
    assert rows[0]["frequency"] == round(8 / 15, 4) and rows[0]["margin"] > 0


def test_winning_boards(gamedata):
    from autotft.meta.stats import _Names, winning_boards

    champs = sorted(gamedata.champions)[:3]
    boards = [
        Board(f"w{i}", "secret-puuid", 1 if i % 2 == 0 else 5, 8, "16.24", (),
              tuple(Unit(c, 2, ()) for c in champs), (), played_at=1000 * i)
        for i in range(10)
    ]
    rows = winning_boards(boards, gamedata, _Names(gamedata))
    assert len(rows) == 3 and [r["played_at"] for r in rows] == [8000, 6000, 4000]
    assert "secret-puuid" not in str(rows)  # the board only, no player
    assert rows[0]["units"][0]["stars"] == 2


def test_item_impact_star_value_and_trait_tiers(gamedata):
    from autotft.meta.boards import Board, TraitState, Unit
    from autotft.meta.stats import place_versus, star_value, trait_tiers

    row = place_versus([1, 1, 2, 2, 1, 2, 1, 2, 1, 2] * 3, 4.5, 0)
    assert row["delta"] == -3.0 and row["sure"]
    assert not place_versus([3, 6], 4.5, 0)["sure"]

    def board(i, stars, n_units, placement):
        units = (Unit("TFT19_Karthus", stars), Unit("TFT19_Mordekaiser", 1))
        trait = TraitState("TFT19_Pentakill", n_units, 1, 1, 3)
        return Board(f"M{i}", "p", placement, 8, "x", (), units, (trait,))

    boards = [board(i, 3, 2, 1 + i % 2) for i in range(10)] + [board(i, 2, 3, 5 + i % 3) for i in range(10, 20)]
    stars = star_value(boards, "TFT19_Karthus", 3.6, 0)
    assert [r["stars"] for r in stars] == [2, 3] and stars[1]["delta"] < 0 < stars[0]["delta"]
    assert star_value(boards[:15], "TFT19_Karthus", 3.6, 0)[0]["stars"] == 3  # 5 two-stars: no line

    split = trait_tiers(boards, "TFT19_Pentakill", 3.6, 0, gamedata)
    assert [t["units"] for t in split["tiers"]] == [2, 3]
    # Both champions are Pentakill in the test data: 3 counted on a 2-unit board, with no
    # emblem held, is an augment boost (a Heart).
    assert gamedata.champion_traits("TFT19_Karthus") and split["emblem"] is None
    assert split["boost"]["games"] == 10 and split["boost"]["delta"] > 0


def test_fitted_prior_contest_special_items_and_trend(gamedata):
    from autotft.meta.boards import Board, Unit
    from autotft.meta.stats import _Names, contest_table, fitted_prior, recent_trend, special_items

    # Comps that truly differ: a light pull. Comps that are all alike: the strongest pull.
    apart = [[1, 2] * 20, [7, 8] * 20, [3, 4] * 20, [5, 6] * 20, [2, 3] * 20]
    alike = [[1, 8] * 20, [8, 1] * 20, [2, 7] * 20, [7, 2] * 20, [3, 6] * 20]
    assert fitted_prior(apart, 20) == 5.0 and fitted_prior(alike, 20) == 80.0
    assert fitted_prior(apart[:3], 20) == 20  # too few comps: the default

    def board(match, placement, items=(), at=0):
        return Board(match, f"p{placement}", placement, 8, "x", (), (Unit("TFT19_Karthus", 2, tuple(items)),), (), at)

    boards = [board(f"A{i}", 2) for i in range(10)] + [b for i in range(10) for b in (board(f"B{i}", 5), board(f"B{i}", 6))]
    rows = contest_table(boards, 4.3, 0)
    assert [r["players"] for r in rows] == [1, 2] and rows[0]["delta"] < 0 < rows[1]["delta"]

    names = _Names(gamedata)
    artifact = next(i.api_name for i in gamedata.items.values() if i.kind in ("artifact", "radiant", "emblem"))
    with_item = [board(f"C{i}", 1, [artifact]) for i in range(8)]
    assert special_items(with_item + boards, 4.0, 0, names)[0]["id"] == artifact

    day = 24 * 3600 * 1000
    old = [board(f"O{i}", 6, at=1) for i in range(10)]
    new = [board(f"N{i}", 2, at=5 * day) for i in range(30)]
    played = [1] * 100 + [5 * day] * 100
    trend = recent_trend(old + new, 200, played)
    assert trend["direction"] == "rising" and trend["place_change"] == -4.0 and trend["place_sure"]


def test_trends_against_previous_patch_and_korea(gamedata):
    from conftest import synthetic_boards

    from autotft.meta.trends import attach_trends

    stats = build_stats(synthetic_boards(60), gamedata)
    attach_trends(stats["comps"], gamedata, previous=synthetic_boards(160, seed=11))
    comp = stats["comps"][0]
    assert comp["trend"]["patch"]["avg_placement"] is not None and "korea" not in comp["trend"]
    fresh = build_stats(synthetic_boards(60), gamedata)
    attach_trends(fresh["comps"], gamedata, previous=synthetic_boards(20, seed=11))  # too few games
    assert "patch" not in (fresh["comps"][0].get("trend") or {})


def test_elo_split_compares_master_lobbies_with_lower_ones(gamedata):
    from autotft.meta.stats import elo_split

    boards = synthetic_boards(120)
    matches = sorted({b.match_id for b in boards})
    lobby_of = {m: ("MASTER" if i % 2 else "GOLD") for i, m in enumerate(matches)}
    stats = build_stats(boards, gamedata, patches=["16.24"], lobby_of=lobby_of)
    split = next(c["elo_split"] for c in stats["comps"] if c.get("elo_split"))
    assert split["high"]["games"] >= 8 and split["low"]["games"] >= 8
    assert split["verdict"] in ("better high up", "leans on weaker lobbies", "the same")
    assert "elo_split" not in build_stats(boards, gamedata, patches=["16.24"])["comps"][0]

    good_high = [dataclasses.replace(b, placement=1 if lobby_of[b.match_id] == "MASTER" else 8) for b in boards[:40]]
    rigged = elo_split(good_high, lobby_of, 4.5, 5)
    assert rigged["sure"] and rigged["verdict"] == "better high up"
    assert elo_split(boards[:5], lobby_of, 4.5, 5) is None


def test_trait_boosts_tell_emblems_from_augments_and_set_rules():
    from autotft.gamedata.models import Champion, GameData, Item, Trait
    from autotft.meta.boards import Board, TraitState, Unit
    from autotft.meta.boosts import emblem_traits, mechanic_traits, trait_boost
    from autotft.meta.stats import build_stats

    gd = GameData(
        set_number=19,
        set_name="Test",
        set_mutator="TFTSet19",
        champions={
            "A": Champion("A", "A", 1, ("Slayer", "Collab")),
            "B": Champion("B", "B", 1, ("Slayer",)),
            "C": Champion("C", "C", 1, ("Guard",)),
        },
        traits={"Slayer": Trait("Slayer", "Slayer"), "Collab": Trait("Collab", "Collab"), "Guard": Trait("Guard", "Guard")},
        items={"Slayer_Emblem": Item("Slayer_Emblem", "Slayer Emblem", kind="emblem"), "X_Emblem": Item("X_Emblem", "Guard Emblem", kind="emblem")},
    )
    assert emblem_traits(gd) == {"Slayer_Emblem": "Slayer", "X_Emblem": "Guard"}

    def board(i, slayer, collab, items=(), placement=4):
        units = (Unit("A", 2), Unit("A", 1), Unit("B", 2), Unit("C", 2, tuple(items)))
        traits = (TraitState("Slayer", slayer, 1, 1, 2), TraitState("Collab", collab, 1, 1, 1), TraitState("Guard", 1, 0, 0, 1))
        return Board(f"M{i}", "p", placement, 8, "x", (), units, traits)

    emblems = emblem_traits(gd)
    plain = board(0, 2, 2)  # two copies of A count once
    assert trait_boost(plain, plain.traits[0], gd, emblems) is None
    held = board(1, 3, 2, ("Slayer_Emblem",))
    assert trait_boost(held, held.traits[0], gd, emblems) == "emblem"
    heart = board(2, 3, 2)
    assert trait_boost(heart, heart.traits[0], gd, emblems) == "extra"

    # Collab counts one more than its champions on every board: a set rule, not an augment.
    boards = [board(i, 3 if i % 3 == 0 else 2, 2, placement=1 + i % 2 if i % 3 == 0 else 5 + i % 3) for i in range(60)]
    assert mechanic_traits(boards, gd) == frozenset({"Collab"})
    stats = build_stats(boards, gd)
    assert stats["trait_mechanics"] == ["Collab"]
    rows = {(r["trait"], r["kind"]): r for r in stats["trait_boosts"]}
    assert ("Collab", "extra") not in rows
    slayer = rows[("Slayer", "extra")]
    assert slayer["games"] == 20 and slayer["delta"] < 0


def test_bootstrap_margins_count_the_comps_own_uncertainty():
    from autotft.meta.stats import comp_average, place_versus

    comp = [1, 8, 2, 7, 3, 6, 4, 5] * 3
    subset = [1, 2, 1, 3, 2, 1, 2, 3]
    simple = place_versus(subset, sum(comp) / len(comp), 0)
    boot = place_versus(subset, comp_average(comp), 0)
    assert boot["delta"] == simple["delta"]
    assert boot["margin"] >= simple["margin"]
    assert place_versus(subset, comp_average(comp), 0) == boot  # same games, same margin
    # A comp read from very few games: its average is unsure, so the gap is too.
    few = place_versus(subset, comp_average([1, 8, 2, 7]), 0)
    assert few["margin"] > simple["margin"]
