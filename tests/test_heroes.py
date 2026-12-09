import html

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.gamedata.models import Augment
from autotft.meta.boards import Board, TraitState, Unit
from autotft.meta.heroes import carries_hero, damage_share, hero_augments
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards

OLAF_TEXT = (
    "Gain an Olaf. Your strongest Olaf becomes a ranged Attack Marksman with a single target Ability "
    "that gets stronger with each cast."
)
CARRY_ITEMS = ("TFT_Item_InfinityEdge", "TFT_Item_GuinsoosRageblade", "TFT_Item_GiantSlayer")
TANK_ITEMS = ("TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest")


def with_heroes(gamedata):
    gamedata.augments["TFT19_Olaf_HeroAugment"] = Augment("TFT19_Olaf_HeroAugment", "Axe Crescendo", None, (), OLAF_TEXT)
    gamedata.augments["TFT19_Jhin_HeroAugment"] = Augment(
        "TFT19_Jhin_HeroAugment", "Four Shots", None, (), "Gain a Jhin. Your strongest Jhin becomes a Magic Caster."
    )
    return gamedata


def board(i: int, olaf_items: tuple[str, ...], placement: int) -> Board:
    return Board(
        match_id=f"M{i}",
        puuid=f"p{i}",
        placement=placement,
        level=8,
        patch="16.24",
        augments=(),
        units=(
            Unit("TFT19_Olaf", 3, olaf_items),
            Unit("TFT19_Yorick", 2, ("TFT_Item_WarmogsArmor",)),
            Unit("TFT19_Mordekaiser", 2, ()),
            Unit("TFT19_Karthus", 1 + i % 2, ()),
        ),
        traits=(TraitState("TFT19_Pentakill", 4, 1, 1, 3), TraitState("TFT19_Bruiser", 2, 1, 1, 3)),
    )


def test_damage_items_mark_the_hero(gamedata):
    assert damage_share("TFT_Item_InfinityEdge", gamedata) == 1.0
    assert damage_share("TFT_Item_WarmogsArmor", gamedata) == 0.0
    assert damage_share("TFT_Item_BFSword", gamedata) is None  # a component
    assert damage_share("TFT19_Item_PentakillEmblemItem", gamedata) is None  # an emblem
    olaf = lambda *items: Unit("TFT19_Olaf", 2, items)  # noqa: E731
    assert carries_hero(olaf("TFT_Item_InfinityEdge", "TFT_Item_GuinsoosRageblade"), gamedata)
    assert not carries_hero(olaf("TFT_Item_InfinityEdge"), gamedata)  # one item is not a carry
    assert not carries_hero(olaf("TFT_Item_InfinityEdge", "TFT_Item_WarmogsArmor"), gamedata)  # half a carry
    assert not carries_hero(olaf(*TANK_ITEMS), gamedata)
    # Thief's Gloves come with random items.
    assert not carries_hero(olaf("TFT_Item_ThiefsGloves", "TFT_Item_InfinityEdge", "TFT_Item_GiantSlayer"), gamedata)


def test_hero_augments_from_the_boards_where_the_hero_carries(gamedata):
    gamedata = with_heroes(gamedata)
    boards = [board(i, CARRY_ITEMS[: 2 + i % 2], 1 + i % 4) for i in range(12)]  # carry Olaf: places 1 to 4
    boards += [board(100 + i, TANK_ITEMS, 6) for i in range(20)]  # tank Olaf: not the augment
    comp = {
        "id": "pentakill-olaf",
        "name": "Pentakill Olaf",
        "tier": "B",
        "carry": {"id": "TFT19_Olaf"},
        "units": [{"id": u, "frequency": 1.0} for u in ("TFT19_Olaf", "TFT19_Yorick", "TFT19_Mordekaiser", "TFT19_Karthus")],
    }
    olaf, jhin = hero_augments(boards, gamedata, [comp])

    assert (olaf["id"], olaf["name"], olaf["role"]) == ("TFT19_Olaf_HeroAugment", "Axe Crescendo", "Ranged Attack Marksman")
    assert olaf["description"] == OLAF_TEXT
    assert olaf["champion"]["name"] == "Olaf" and olaf["champion"]["cost"] == 2
    assert olaf["games"] == 12 and olaf["enough"] and olaf["tier"] in ("S", "A", "B")
    assert olaf["avg_placement_raw"] == 2.5 and olaf["top4_rate"] == 1.0 and olaf["win_rate"] == 0.25
    assert olaf["stars"] == 3 and olaf["three_star_rate"] == 1.0
    assert [(i["name"], i["share"]) for i in olaf["items"]] == [
        ("Guinsoo's Rageblade", 1.0), ("Infinity Edge", 1.0), ("Giant Slayer", 0.5)
    ]
    assert {u["name"] for u in olaf["units"]} == {"Yorick", "Mordekaiser", "Karthus"}
    assert [(t["name"], t["count"]) for t in olaf["traits"]] == [("Pentakill", 4), ("Bruiser", 2)]
    assert olaf["comps"] == [{"id": "pentakill-olaf", "name": "Pentakill Olaf", "tier": "B", "share": 1.0}]

    # A hero never seen carrying comes last, without a verdict.
    assert jhin["games"] == 0 and not jhin["enough"] and jhin["tier"] is None and jhin["role"] == "Magic Caster"
    assert hero_augments(boards, None) == [] and hero_augments([], gamedata)[0]["games"] == 0


def test_hero_augments_page_and_comp_sheet(tmp_path, gamedata):
    gamedata = with_heroes(gamedata)
    settings = Settings(data_dir=tmp_path)
    boards = synthetic_boards(60)
    stats = build_stats(boards, gamedata, patches=["16.24"], sources={"platforms": ["euw1"], "min_tier": "DIAMOND"})
    comp = stats["comps"][0]
    carried = [board(i, CARRY_ITEMS, 1 + i % 4) for i in range(12)]
    hero = hero_augments(carried, gamedata, stats["comps"])[0]
    hero["comps"] = [{"id": comp["id"], "name": comp["name"], "tier": comp["tier"], "share": 0.5}]
    stats["heroes"] = [hero]
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))

    page = " ".join(html.unescape(client.get("/augments").text).split())
    assert ">Augments</a>" in page and "Hero augments" in page
    assert "Axe Crescendo" in page and "becomes a <b>Ranged Attack Marksman</b>" in page and OLAF_TEXT in page
    assert "Items on Olaf" in page and "Infinity Edge" in page and f'href="/comp/{comp["id"]}"' in page
    assert "No augment data" not in page

    sheet = " ".join(html.unescape(client.get(f"/comp/{comp['id']}").text).split())
    assert "Hero augment: Axe Crescendo." in sheet and "carries this comp in 6 of its 12 games" in sheet
    assert 'href="/augments#TFT19_Olaf_HeroAugment"' in sheet
    other = stats["comps"][1]["id"]
    assert "Hero augment:" not in client.get(f"/comp/{other}").text
