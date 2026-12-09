"""The augments guide: kinds read from Data Dragon texts, fitting comps, names in the game's language."""

import json
import re
from dataclasses import replace

import httpx
import pytest

from autotft.cli import add_missing_local_names
from autotft.config import Settings
from autotft.gamedata.ddragon import add_local_augment_texts, localize_augments, same_language
from autotft.gamedata.models import Augment, GameData
from autotft.meta.augments import augment_guide, comp_augments, fold, language_name

# api name: (English name, French name, English text). Shaped like Data Dragon's Set 19 file.
AUGMENTS = {
    "DA_19_KDACirclet": ("K/DA Circlet", "Diadème de K/DA", "Gain a K/DA Emblem, a Needlessly Large Rod, and a Kai'Sa."),
    "DA_19_KDACrown": ("K/DA Crown", "Couronne de K/DA", "Gain a K/DA Emblem, a B.F. Sword, and a Jhin."),
    "DA_19_PentakillPrismaticTourPlus": (
        "Pentakill Prismatic Tour+", "Pentakill Prismatic Tour+",
        "Gain the Pentakill Prismatic Quest, 3 Pentakill champions, 2 components, and 10 gold.",
    ),
    "DA_19_PentakillPrismaticTour": (
        "Pentakill Prismatic Tour", "Pentakill Prismatic Tour",
        "Gain the Pentakill Prismatic Quest, 3 Pentakill champions, a Lucky Item Chest, and 7 gold.",
    ),
    "DA_Pentakill19_GatheringStorm": (
        "Gathering Storm", "Tempête menaçante",
        "Your Pentakill champions gain 8 Health permanently. Gain an Olaf, a Yorick, and a Karthus.",
    ),
    "DA_Augment19_Sniper_LongShot": ("Long Shot", "Tir lointain", "Your Snipers gain 1 hex of range."),
    "TFT19_Olaf_HeroAugment": (
        "Axe Crescendo", "Crescendo des haches",
        "Gain an Olaf. Your strongest Olaf becomes a ranged Attack Marksman.",
    ),
    "DA_HedgeFund": ("Hedge Fund", "Spéculation", "Gain 22 gold. Your max interest is increased to 10."),
    "DA_AdvancedLoan": ("Advanced Loan", "Prêt anticipé", "Gain 24 Gold. Your next augment is one tier lower."),
    "DA_SilverSpoon": ("Silver Spoon", "Cuillère en argent", "Gain 10 XP."),
    "DA_RollingForDays": ("Rolling For Days", "Relances à volonté", "Gain 10 free Shop rerolls."),
    "DA_ChampDelivery": ("Champ Delivery", "Livraison de champion", "Gain 3 2-cost champions. After 6 rounds, gain 3 more."),
    "DA_BoosterPack": ("Booster Pack", "Booster", "Gain 12 gold of random champions. (At least one 3-cost guaranteed!)"),
    "DA_FutureFocused": (
        "Future Focused", "Vision d'avenir",
        "Your Tactician loses 20 Health, but after 5 player combats, gain 3 4-cost champions and 5 gold.",
    ),
    "DA_BeltOverflow": ("Belt Overflow", "Ceintures à gogo", "Gain 4 Giant's Belts. Your Giant's Belts grant +85 bonus Health."),
    "DA_SwordOverflow": ("Sword Overflow", "Épées à gogo", "Gain 4 BF Swords. Your BF Swords grant +4% Attack Speed."),
    "DA_BranchingOut": ("Branching Out", "Ramification", "Gain a random Emblem."),
    "DA_CyberneticImplants": (
        "Cybernetic Implants", "Implants cybernétiques",
        "Your champions holding an item gain 100 Health and 15% Attack Damage. Gain a B.F. Sword.",
    ),
    "DA_SilverDestiny": ("Silver Destiny", "Destinée d'argent", "Gain a random Silver Augment and 2 gold."),
    "DA_CheatCode": ("Cheat Code", "Code de triche", "Now and at the start of each stage, get a new cheat code."),
}

COMPS = [
    {
        "id": "kda-ahri", "name": "K/DA Ahri", "tier": "A", "avg_placement": 4.1,
        "main_trait": {"id": "TFT19_KDA", "name": "K/DA"},
        "traits": [{"id": "TFT19_KDA", "units": 5, "frequency": 0.9}, {"id": "TFT19_Mystic", "units": 2, "frequency": 0.7}],
        "units": [{"id": "TFT19_Ahri", "frequency": 1.0}], "plan": {"style": "standard"},
    },
    {
        "id": "pentakill-karthus", "name": "Pentakill Karthus", "tier": "S", "avg_placement": 3.6,
        "traits": [{"id": "TFT19_Pentakill", "units": 5, "frequency": 0.95}, {"id": "TFT19_KDA", "units": 2, "frequency": 0.4}],
        "units": [{"id": "TFT19_Karthus", "frequency": 1.0}], "plan": {"style": "fast9"},
    },
    {
        "id": "sniper-kai-sa", "name": "Sniper Kai'Sa", "tier": "B", "avg_placement": 4.4,
        "traits": [{"id": "TFT19_Sniper", "units": 4, "frequency": 0.8}, {"id": "TFT19_KDA", "units": 2, "frequency": 0.6}],
        "units": [{"id": "TFT19_Kaisa", "frequency": 1.0}], "plan": {"style": "reroll"},
    },
]


def with_augments(gamedata: GameData, *, local: bool = True) -> GameData:
    augments = {
        api: Augment(api, name, f"https://example.test/{api}.png", description=text,
                     local_name=fr if local else None, local_description=f"FR: {text}" if local else None)
        for api, (name, fr, text) in AUGMENTS.items()
    }
    augments["TFT9_Augment_OldMystic"] = Augment(
        "TFT9_Augment_OldMystic", "Mystic Crest", None, associated_traits=("TFT19_Mystic",), description="Gain a Mystic Emblem."
    )
    return replace(gamedata, augments=augments)


@pytest.fixture
def guide(gamedata):
    return augment_guide(with_augments(gamedata), COMPS)


def entry(guide: dict, api: str) -> dict:
    for group in [*guide["traits"], *guide["categories"]]:
        for found in group["augments"]:
            if found["id"] == api:
                return found
    return next(h for h in guide["heroes"] if h["id"] == api)


def kind_of(guide: dict, api: str) -> str:
    return entry(guide, api)["kind"]


def test_kinds_from_the_texts(guide):
    expected = {
        "DA_HedgeFund": "economy",
        "DA_AdvancedLoan": "economy",  # 24 gold comes before "your next augment"
        "DA_SilverSpoon": "levels",
        "DA_RollingForDays": "rolls",
        "DA_ChampDelivery": "champions",
        "DA_BoosterPack": "champions",  # gold of champions is champions
        "DA_FutureFocused": "champions",  # the Tactician's health is not a combat stat
        "DA_BeltOverflow": "items",
        "DA_SwordOverflow": "items",
        "DA_BranchingOut": "emblems",
        "DA_CyberneticImplants": "combat",  # what it does first; the sword comes after
        "DA_SilverDestiny": "augments",
        "DA_CheatCode": "other",
        "TFT19_Olaf_HeroAugment": "hero",
        "DA_19_KDACirclet": "trait",
        "DA_Pentakill19_GatheringStorm": "trait",
        "DA_Augment19_Sniper_LongShot": "trait",
        "TFT9_Augment_OldMystic": "trait",  # from CommunityDragon's associated traits
    }
    assert {api: kind_of(guide, api) for api in expected} == expected
    assert guide["count"] == len(AUGMENTS) + 1 and guide["localized"]


def test_trait_groups_list_the_comps_that_play_the_trait(guide):
    groups = {t["name"]: t for t in guide["traits"]}
    assert set(groups) == {"K/DA", "Pentakill", "Sniper", "Mystic"}
    kda = groups["K/DA"]
    # Kai'Sa's comp plays 2 K/DA on 60% of its boards; Karthus's only on 40%: left out.
    assert [(c["id"], c.get("extra")) for c in kda["comps"]] == [("kda-ahri", "5 K/DA"), ("sniper-kai-sa", "2 K/DA")]
    assert kda["label"] == "Comps that play K/DA"
    # Best comp first: Mystic is K/DA Ahri's second trait, Sniper's best comp is B tier.
    assert [g["name"] for g in guide["traits"]] == ["Pentakill", "K/DA", "Mystic", "Sniper"]
    # Circlet, Crown, Prismatic Tour, Prismatic Tour+, then the others.
    assert [a["id"] for a in groups["Pentakill"]["augments"]] == [
        "DA_19_PentakillPrismaticTour", "DA_19_PentakillPrismaticTourPlus", "DA_Pentakill19_GatheringStorm",
    ]
    assert [c["name"] for c in entry(guide, "DA_19_KDACirclet")["champions"]] == ["Kai'Sa"]
    assert [c["name"] for c in entry(guide, "DA_19_KDACrown")["champions"]] == ["Jhin"]  # past "B.F. Sword"
    assert [c["name"] for c in entry(guide, "DA_Pentakill19_GatheringStorm")["champions"]] == ["Olaf", "Yorick", "Karthus"]


def test_traits_nobody_plays(gamedata):
    guide = augment_guide(with_augments(gamedata), [c for c in COMPS if c["id"] != "kda-ahri"])
    mystic = next(t for t in guide["traits"] if t["name"] == "Mystic")
    assert mystic["comps"] == [] and mystic["label"] == "No tier list comp plays Mystic"


def test_categories_name_the_comps_whose_plan_uses_them(guide):
    categories = {c["key"]: c for c in guide["categories"]}
    assert [c["id"] for c in categories["economy"]["comps"]] == ["pentakill-karthus", "kda-ahri"]
    assert [c["id"] for c in categories["levels"]["comps"]] == ["pentakill-karthus"]
    assert [c["id"] for c in categories["rolls"]["comps"]] == ["sniper-kai-sa"]
    assert categories["items"]["comps"] == []
    assert [a["name"] for a in categories["economy"]["augments"]] == ["Advanced Loan", "Hedge Fund"]


def test_names_in_the_game_language_are_searchable(guide):
    circlet = entry(guide, "DA_19_KDACirclet")
    assert circlet["local_name"] == "Diadème de K/DA"
    assert "diademe de k/da" in circlet["search"] and "k/da circlet" in circlet["search"]
    assert "kai'sa" in circlet["search"]  # the champion it gives
    assert entry(guide, "DA_19_PentakillPrismaticTour")["local_name"] is None  # same name in both
    assert fold("Tempête’s") == "tempete's"


def test_comp_sheet_augments(guide):
    fits = comp_augments(guide, COMPS[2])
    assert [t["name"] for t in fits["traits"]] == ["Sniper", "K/DA"]
    assert fits["traits"][0]["units"] == 4
    assert [c["key"] for c in fits["categories"]] == ["rolls", "champions"]
    kda = comp_augments(guide, COMPS[0])
    assert [t["name"] for t in kda["traits"]] == ["K/DA", "Mystic"]  # the main trait first
    assert [c["key"] for c in kda["categories"]] == ["economy"]


def test_language_names():
    assert language_name("fr_fr") == "French" and language_name("de_DE") == "German"
    assert language_name("en_us") is None and language_name(None) is None
    assert same_language("fr_fr", "fr_FR") and not same_language("fr_fr", "en_us")


# -- names in the game's language, from Data Dragon ------------------------------
CLIENT = httpx.Client  # the test below replaces httpx.Client
FR_AUGMENTS = {
    "type": "tft-augment",
    "data": {
        "DA_19_KDACirclet": {"id": "DA_19_KDACirclet", "name": "Diadème de K/DA", "description": "Obtenez un <b>emblème</b>."},
        "DA_HedgeFund": {"id": "DA_HedgeFund", "name": "Spéculation", "description": "Obtenez 22 PO."},
    },
}


def ddragon_client(calls: list[str], status: int = 200) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if str(request.url).endswith("/api/versions.json"):
            return httpx.Response(200, json=["16.24.1"])
        if str(request.url).endswith("/fr_FR/tft-augments.json"):
            return httpx.Response(status, json=FR_AUGMENTS)
        return httpx.Response(404)

    return CLIENT(transport=httpx.MockTransport(handler))


def test_local_names_come_from_data_dragon(gamedata):
    english = replace(with_augments(gamedata, local=False), source="ddragon:16.24.1")
    english.fingerprint = english.compute_fingerprint()
    calls: list[str] = []
    with ddragon_client(calls) as client:
        french = add_local_augment_texts(english, client, "fr_fr")
    assert calls == ["https://ddragon.leagueoflegends.com/cdn/16.24.1/data/fr_FR/tft-augments.json"]
    circlet = french.augments["DA_19_KDACirclet"]
    assert circlet.name == "K/DA Circlet" and circlet.local_name == "Diadème de K/DA"
    assert circlet.local_description == "Obtenez un emblème."
    assert french.augments["DA_SilverSpoon"].local_name is None  # not in the French file
    assert french.compute_fingerprint() == english.fingerprint  # not a new patch

    calls.clear()
    with ddragon_client(calls) as client:
        assert add_local_augment_texts(english, client, "en_us") is english  # same language: no request
    assert calls == []
    with ddragon_client(calls, status=503) as client:
        assert add_local_augment_texts(english, client, "fr_fr") is english  # a failure changes nothing

    saved = GameData.from_dict(json.loads(json.dumps(french.to_dict())))
    assert saved.augments["DA_19_KDACirclet"].local_name == "Diadème de K/DA"
    assert localize_augments(english, {}).augments == english.augments


def test_names_added_at_start_when_missing(gamedata, tmp_path, monkeypatch):
    settings = Settings(data_dir=tmp_path)
    replace(with_augments(gamedata, local=False), source="ddragon:16.24.1").save(settings.gamedata_path)
    calls: list[str] = []
    monkeypatch.setattr("autotft.cli.httpx.Client", lambda **_: ddragon_client(calls))
    assert add_missing_local_names(settings)
    assert GameData.load(settings.gamedata_path).augments["DA_HedgeFund"].local_name == "Spéculation"
    assert not add_missing_local_names(settings)  # already there: nothing fetched again
    assert len(calls) == 1
    settings.game_locale = "en_us"
    assert not add_missing_local_names(settings)
    assert not list(tmp_path.glob("*.tmp"))


def test_augments_page_and_comp_sheet(gamedata, tmp_path):
    import html

    from fastapi.testclient import TestClient

    from autotft.meta.stats import build_stats, save_stats
    from autotft.web.app import create_app
    from conftest import synthetic_boards

    def text(response) -> str:
        assert response.status_code == 200, response.text
        return html.unescape(response.text)

    settings = Settings(data_dir=tmp_path)
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    stats["augments"] = []  # Riot's games list no augments since Set 13
    for comp in stats["comps"]:
        comp["augments"] = []
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    assert 'href="/augments"' not in text(client.get("/"))  # nothing to show without game data
    with_augments(gamedata).save(settings.gamedata_path)
    assert 'href="/augments"' in text(client.get("/"))

    page = text(client.get("/augments"))
    assert f"All {len(AUGMENTS) + 1} augments of the set" in page
    assert "K/DA Circlet" in page and "Diadème de K/DA" in page and "diademe de k/da" in page
    assert "Texts in French" in page and 'data-lang="local" hidden>FR: Gain a K/DA Emblem' in page
    assert 'href="https://www.metatft.com/augments"' in page
    kda = page[page.index('id="trait-TFT19_KDA"'):]
    assert 'href="/comp/k-da-ahri"' in kda[: kda.index("</header>")]  # the comp that plays K/DA
    for section in ('id="economy"', 'id="levels"', 'id="rolls"', 'id="items"', 'id="combat"', 'data-filter-empty="aug"'):
        assert section in page
    assert "Augments by average placement" not in page

    sheet = text(client.get("/comp/k-da-ahri"))
    assert "Augments that fit" in sheet and 'href="/augments#aug-DA_19_KDACirclet"' in sheet
    reroll = text(client.get("/comp/sniper-kai-sa"))
    words = " ".join(re.sub(r"<[^>]+>", "", reroll).split())
    assert "Reroll at level 6: the Rerolls and Champions augments help this plan most." in words
    assert 'href="/augments#rolls"' in reroll
