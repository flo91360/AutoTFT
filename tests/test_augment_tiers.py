"""The augment tier list: tiers from average places, matched to the game data's augments, and its page."""

import html
import re

import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.augment_tiers import (
    augment_tier_list,
    load_augment_stats,
    measured_source,
    save_augment_stats,
    tier_of,
)
from autotft.meta.augments import augment_guide, guide_entries
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app
from conftest import synthetic_boards
from test_augments_guide import AUGMENTS, with_augments

# Shaped like the saved file; the names are matched to the game data's augments.
SOURCE = {
    "source": "TestStats",
    "url": "https://stats.example/augments",
    "fetched_at": "2026-12-09T14:00:00+00:00",
    "rank": "Emerald+",
    "patch": "16.24",
    "games": 40000,
    "augments": [
        {
            "id": "DA_HedgeFund", "name": "Hedge Fund", "avg_placement": 4.05, "games": 4000,
            "top4_rate": 0.6, "win_rate": 0.16,
            "by_stage": {"2-1": {"avg_placement": 3.9, "games": 3000}, "3-2": {"avg_placement": 4.5, "games": 1000}},
        },
        {"id": "TFT19_Augment_SilverSpoon", "name": "Silver Spoon", "avg_placement": 4.4, "games": 4000},  # another id
        {"name": "Diadème de K/DA", "avg_placement": 4.25, "games": 2000},  # its name in French
        {"name": "rolling for days", "avg_placement": 4.55, "games": 3000},  # any case
        {"id": "DA_BoosterPack", "avg_placement": 4.75, "games": 3000},
        {"id": "DA_CheatCode", "avg_placement": 5.2, "games": 4000},
        {"id": "DA_BranchingOut", "avg_placement": 3.1, "games": 12},  # too few games
        {"name": "Mystery Box", "avg_placement": 4.5, "games": 2000},  # unknown to the game data
        {"id": "DA_SwordOverflow", "avg_placement": "4.2"},  # not a number: left out
        {"id": "DA_HedgeFund", "avg_placement": 6.0, "games": 10},  # listed twice: the first one counts
        "not a row",
    ],
}


@pytest.fixture
def entries(gamedata):
    return guide_entries(augment_guide(with_augments(gamedata)))


def names(group: list[dict]) -> list[str]:
    return [a["name"] for a in group]


def test_tier_cuts():
    assert [tier_of(d) for d in (-0.5, -0.30, -0.2, -0.1, 0.0, 0.1, 0.2, 0.3, 0.31)] == [
        "S", "S", "A", "A", "B", "B", "C", "C", "D",
    ]


def test_tiers_from_the_average_augment(entries):
    table = augment_tier_list(SOURCE, entries)
    # The bar is the average augment, weighted by games: 4.54 here.
    assert table["baseline"] == pytest.approx(100037.2 / 22012)
    tiers = table["tiers"]
    assert names(tiers["S"]) == ["Hedge Fund"]
    assert names(tiers["A"]) == ["K/DA Circlet", "Silver Spoon"]  # best first
    assert names(tiers["B"]) == ["Mystery Box", "Rolling For Days"]
    assert names(tiers["C"]) == ["Booster Pack"] and names(tiers["D"]) == ["Cheat Code"]
    assert names(table["few"]) == ["Branching Out"] and table["few"][0]["tier"] is None
    assert table["rated"] == 7 and table["measured"] == 8
    # The game data's augments without numbers, by name: Sword Overflow's average is not a number.
    assert len(table["unseen"]) == len(AUGMENTS) + 1 - 7 and "Sword Overflow" in names(table["unseen"])
    hedge = tiers["S"][0]
    assert hedge["local_name"] == "Spéculation" and hedge["games"] == 4000  # the first Hedge Fund row
    assert hedge["top4_rate"] == 0.6 and hedge["win_rate"] == 0.16
    assert hedge["delta"] == pytest.approx((4.05 * 4000 + table["baseline"] * 50) / 4050 - table["baseline"])
    mystery = tiers["B"][0]
    assert mystery["local_name"] is None and mystery["search"] == "mystery box"
    assert table["stages"] == ["2-1", "3-2"] and table["stage"] is None and table["localized"]


def test_tiers_at_one_stage(entries):
    table = augment_tier_list(SOURCE, entries, stage="2-1")
    assert table["stage"] == "2-1" and table["baseline"] == pytest.approx(3.9)
    assert names(table["tiers"]["B"]) == ["Hedge Fund"] and table["rated"] == 1
    assert augment_tier_list(SOURCE, entries, stage="9-9")["stage"] is None  # unknown stage: every pick


def test_small_samples_lean_toward_the_average():
    rows = [{"name": "Lucky", "avg_placement": 3.5, "games": 40}, {"name": "Common", "avg_placement": 4.5, "games": 100000}]
    lucky = augment_tier_list({"augments": rows}, [])["tiers"]
    found = next(a for group in lucky.values() for a in group if a["name"] == "Lucky")
    assert -1.0 < found["delta"] < -0.4 and found["avg_placement"] == 3.5
    # Without game counts (a table of averages), the plain average of the augments is the bar.
    plain = augment_tier_list({"augments": [{"name": "A", "avg_placement": 4.0}, {"name": "B", "avg_placement": 5.0}]}, [])
    assert plain["baseline"] == 4.5 and names(plain["tiers"]["S"]) == ["A"] and names(plain["tiers"]["D"]) == ["B"]


def test_no_source_lists_every_augment(entries):
    table = augment_tier_list(None, entries)
    assert table["measured"] == 0 and len(table["unseen"]) == len(AUGMENTS) + 1
    assert table["stages"] == [] and table["baseline"] == 4.5


def test_saved_stats(tmp_path):
    path = tmp_path / "data" / "augment_stats.json"
    assert load_augment_stats(path) is None
    save_augment_stats(path, SOURCE)
    assert load_augment_stats(path) == SOURCE and not list(path.parent.glob("*.tmp"))
    path.write_text("{broken", encoding="utf-8")
    assert load_augment_stats(path) is None
    path.write_text('{"augments": "none"}', encoding="utf-8")
    assert load_augment_stats(path) is None


def test_measured_source():
    assert measured_source(None) is None and measured_source({"augments": []}) is None
    stats = {"augments": [{"id": "X", "name": "X", "avg_placement": 4.0, "games": 50}], "boards": 400,
             "generated_at": "2026-12-09T10:00:00+00:00", "elo": {"label": "Diamond+"}}
    source = measured_source(stats)
    assert source["source"] == "AutoTFT" and source["augments"] == stats["augments"]
    assert source["games"] == 400 and source["rank"] == "Diamond+"


# -- the page ---------------------------------------------------------------------
def text(response) -> str:
    assert response.status_code == 200, response.text
    return html.unescape(response.text)


def section(page: str, anchor: str) -> str:
    start = page.index(f'id="{anchor}"')
    return page[start: page.index("</section>", start)]


@pytest.fixture
def settings(gamedata, tmp_path):
    settings = Settings(data_dir=tmp_path)
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    stats["augments"] = []  # Riot's games list no augments since Set 13
    for comp in stats["comps"]:
        comp["augments"] = []
    save_stats(stats, settings.stats_path)
    return settings


def test_page_without_numbers(settings, gamedata):
    client = TestClient(create_app(settings))
    assert 'href="/augments"' not in text(client.get("/"))  # nothing to show without game data
    with_augments(gamedata).save(settings.gamedata_path)
    assert 'href="/augments"' in text(client.get("/"))
    page = text(client.get("/augments"))
    assert "AutoTFT could not read it yet. Until then, here are all the augments of the set" in " ".join(page.split())
    every = section(page, "no-numbers")
    assert "All augments" in every and every.count('<li class="aug-tile') == len(AUGMENTS) + 1
    assert 'id="tier-S"' not in page and "How the tiers work" not in page
    assert 'href="https://www.metatft.com/augments"' in page


def test_page_with_numbers(settings, gamedata):
    with_augments(gamedata).save(settings.gamedata_path)
    save_augment_stats(settings.augment_stats_path, SOURCE)
    client = TestClient(create_app(settings))
    page = text(client.get("/augments"))
    words = " ".join(re.sub(r"<[^>]+>", " ", page).split())
    assert "Numbers from TestStats , Emerald+, patch 16.24: 40,000 games, updated" in words
    assert 'href="https://stats.example/augments"' in page and "Augment stats on TestStats" in page
    assert [t for t in "SABCD" if f'id="tier-{t}"' in page] == list("SABCD")
    assert page.index('id="tier-S"') < page.index('id="tier-A"') < page.index('id="tier-D"')
    best = section(page, "tier-S")
    # The name seen in game first, then the English one; the text in both languages on hover.
    assert "<b>Spéculation</b><small>Hedge Fund</small>" in best and ">4.05<" in best
    assert 'data-lang="local" hidden>FR: Gain 22 gold' in best and "Top 4 <b>60%</b>" in best
    assert "0.49 better than the average augment" in best
    assert "Mystery Box" in section(page, "tier-B")
    assert "Branching Out" in section(page, "few-games") and "Sword Overflow" in section(page, "no-numbers")
    assert 'href="/augments?stage=2-1"' in page and 'aria-current="page">All picks' in page
    assert "Texts in French" in page and 'data-filter-empty="aug"' in page

    # One stage, with the search typed before: the box is filled again.
    stage = text(client.get("/augments", params={"stage": "2-1", "q": "hedge, spoon"}))
    assert 'aria-current="page">At 2-1' in stage and 'value="hedge, spoon"' in stage
    assert "Hedge Fund" in section(stage, "tier-B") and 'id="tier-S"' not in stage

    # Comp sheets give their trait augments' tiers, and link each kind to the tier list.
    sheet = text(client.get("/comp/k-da-ahri"))
    assert "with their tier in the augment tier list" in sheet
    chip = sheet[sheet.index('href="/augments#aug-DA_19_KDACirclet"'):]
    assert 'class="tier-badge tier-A"' in chip[: chip.index("</a>")]
    reroll = text(client.get("/comp/sniper-kai-sa"))
    words = " ".join(re.sub(r"<[^>]+>", "", reroll).split())
    assert "Reroll at level 6: the Rerolls and Champions augments help this plan most." in words
    assert 'href="/augments?q=Rerolls"' in reroll
