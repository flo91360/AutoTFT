from autotft.gamedata.ddragon import parse_ddragon, set_number_from_ids
from autotft.gamedata.models import Champion, GameData, Trait
from autotft.meta.infer import enrich_gamedata, infer_breakpoints, infer_champion_traits
from autotft.planner import PlannerCodeError, encode_team
from autotft.store.db import Store

import pytest

from conftest import CHAMPIONS, TRAITS, synthetic_boards, synthetic_matches

DDRAGON = {
    "tft-champion": {"data": {
        "DA_Mel19": {"id": "DA_Mel19", "name": "Mel", "tier": 4, "cost": 4, "image": {"icon": "DA_Mel19.png"}},
        "DA_19_Ahri": {"id": "DA_19_Ahri", "name": "Ahri", "tier": 4, "cost": 4, "image": {"icon": "DA_19_Ahri.png"}},
        "DA_AkaliKDA19": {"id": "DA_AkaliKDA19", "name": "Akali", "tier": 5, "cost": 5, "image": {}},
    }},
    "tft-trait": {"data": {"DA_KDA19": {"id": "DA_KDA19", "name": "K/DA", "image": {"full": "DA_KDA19.png"}}}},
    "tft-item": {"data": {
        "DA_SpearOfShojin": {"id": "DA_SpearOfShojin", "name": "Spear of Shojin", "image": {"full": "x.png"}},
        "DA_Component_BFSword": {"id": "DA_Component_BFSword", "name": "B.F. Sword", "image": {}},
        "DA_KDA19_Emblem": {"id": "DA_KDA19_Emblem", "name": "K/DA Emblem", "image": {}},
        "DA_Consumable_ItemRemover": {"id": "DA_Consumable_ItemRemover", "name": "Magnetic Remover", "image": {}},
    }},
    "tft-augments": {"data": {
        "DA_19_AimHigh": {"id": "DA_19_AimHigh", "name": "Aim High", "image": {"full": "a.png"}},
        "DA_Mel19_HeroAugment": {
            "id": "DA_Mel19_HeroAugment",
            "name": "Mel Time",
            "description": "Gain a <b>Mel</b>.<br>Your strongest Mel becomes a Magic Caster.",
            "image": {"full": "m.png"},
        },
    }},
}
CDRAGON_ITEMS = [
    {"apiName": "DA_SpearOfShojin", "composition": ["DA_Component_TearOfTheGoddess", "DA_Component_BFSword"]},
]


def test_set_number_from_ids():
    assert set_number_from_ids(["DA_Mel19", "DA_19_Ahri", "DA_Seraphine19_Indie", "TFT19_Ahri"]) == 19
    assert set_number_from_ids(["nothing"]) is None


def test_parse_ddragon_builds_a_set_without_traits():
    gd = parse_ddragon(DDRAGON, version="16.23.1", cdragon_items=CDRAGON_ITEMS)
    assert (gd.set_number, gd.set_mutator, gd.source) == (19, "TFTSet19", "ddragon:16.23.1")
    assert gd.champions["DA_Mel19"].cost == 4 and gd.champions["DA_Mel19"].traits == ()
    assert gd.champions["DA_Mel19"].icon.endswith("/cdn/16.23.1/img/tft-champion/DA_Mel19.png")
    assert gd.items["DA_SpearOfShojin"].kind == "completed"
    assert gd.components_of("DA_SpearOfShojin") == ("DA_Component_TearOfTheGoddess", "DA_Component_BFSword")
    assert gd.item_kind("DA_Component_BFSword") == "component"
    assert gd.item_kind("DA_Component_TearOfTheGoddess") == "component"  # added from the recipe
    assert gd.item_kind("DA_KDA19_Emblem") == "emblem"
    assert gd.item_kind("DA_Consumable_ItemRemover") == "other"
    assert gd.augment_name("DA_19_AimHigh") == "Aim High"
    assert gd.augments["DA_19_AimHigh"].description is None
    assert gd.augments["DA_Mel19_HeroAugment"].description == "Gain a Mel. Your strongest Mel becomes a Magic Caster."
    # Descriptions survive a save and load.
    assert GameData.from_dict(gd.to_dict()).augments["DA_Mel19_HeroAugment"].description.startswith("Gain a Mel.")


def random_boards(n: int = 1500, seed: int = 3):
    """Boards of 8 units drawn from 40 champions, each with one to three of 12 traits."""
    import random
    from collections import Counter

    from autotft.meta.boards import parse_participant

    rng = random.Random(seed)
    traits = [f"T{i}" for i in range(12)]
    champions = {f"C{i}": tuple(sorted(rng.sample(traits, rng.randint(1, 3)))) for i in range(40)}
    boards = []
    for i in range(n):
        # Players build around one trait, so champions sharing it show up together.
        core = rng.choice(traits)
        pool = [c for c, t in champions.items() if core in t]
        units = set(rng.sample(pool, min(len(pool), rng.randint(2, 5))))
        while len(units) < 8:
            units.add(rng.choice(sorted(champions)))
        counts = Counter(t for u in units for t in champions[u])
        raw = {
            "puuid": f"p{i}",
            "placement": 1 + i % 8,
            "units": [{"character_id": u, "itemNames": [], "tier": 2} for u in sorted(units)],
            "traits": [
                {"name": t, "num_units": k, "style": 1, "tier_current": 1 if k >= 2 else 0, "tier_total": 3}
                for t, k in counts.items()
            ],
        }
        boards.append(parse_participant(raw, match_id=f"M{i}", patch="Set 19"))
    return champions, boards


def test_infers_champion_traits_and_breakpoints():
    champions, boards = random_boards()
    inferred = infer_champion_traits(boards)
    assert inferred == champions
    breakpoints = infer_breakpoints(synthetic_boards(40))
    for api, value in breakpoints.items():
        assert set(value) <= set(TRAITS[api][1])


def test_enrich_only_fills_missing_data():
    boards = synthetic_boards(40)
    champion = next(iter(CHAMPIONS))
    gd = GameData(19, "TFTSet19", "Set 19", champions={champion: Champion(champion, "X", 1)},
                  traits={api: Trait(api, name) for api, (name, _) in TRAITS.items()})
    enriched, report = enrich_gamedata(gd, boards)
    assert enriched.champions[champion].traits and report["champions"] == 1
    assert report["traits"] > 0


def test_patch_falls_back_to_set_when_version_is_unreadable(tmp_path):
    match = synthetic_matches(1)[0]
    match["info"]["game_version"] = "TFT Unreal Version ?.?.?.?"
    with Store(tmp_path / "db.sqlite") as store:
        assert store.add_match(match, "europe", set_number=19)
        assert store.patch_counts(19) == [("Set 19", 1)]


def test_no_planner_code_without_indexes():
    gd = GameData(19, "TFTSet19", "Set 19", champions={"DA_Mel19": Champion("DA_Mel19", "Mel", 4)})
    with pytest.raises(PlannerCodeError):
        encode_team(["DA_Mel19"], gd)
