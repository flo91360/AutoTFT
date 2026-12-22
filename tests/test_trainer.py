"""The opening trainer: made-up openings with one clear answer, and mistakes that come back."""

import html
import json
import re
from collections import Counter
from dataclasses import replace
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from autotft import trainer
from autotft.config import Settings
from autotft.gamedata.models import Champion
from autotft.journal import load_journal, save_entry
from autotft.meta.stats import save_stats
from autotft.trainer import Opening, Trainer
from autotft.web.app import create_app

ITEMS = {  # by holder, from the test game data
    "TFT19_Karthus": ("TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff", "TFT_Item_JeweledGauntlet"),
    "TFT19_Kaisa": ("TFT_Item_InfinityEdge", "TFT_Item_GuinsoosRageblade", "TFT_Item_GiantSlayer"),
    "TFT19_Mordekaiser": ("TFT_Item_WarmogsArmor", "TFT_Item_BrambleVest", "TFT_Item_DragonsClaw"),
}
CHEAP = [f"TFT19_Cheap{i}" for i in range(12)]
TODAY = date(2026, 12, 22)


@pytest.fixture
def data(gamedata):
    more = {c: Champion(c, c.replace("TFT19_", ""), 1 if i < 8 else 2, ("TFT19_Sniper",)) for i, c in enumerate(CHEAP)}
    return replace(gamedata, champions={**gamedata.champions, **more})


def comp(i: int, carry: str, average: float, board: list[str], style: str = "standard", trait: str = "TFT19_Sniper") -> dict:
    def unit(api: str, items=()) -> dict:
        return {"id": api, "name": api.replace("TFT19_", ""), "cost": 4, "icon": None, "frequency": 0.9, "stars": 2,
                "items": [{"id": x, "name": x, "kind": "completed", "icon": None, "frequency": 0.6} for x in items]}

    main, tank = unit(carry, ITEMS[carry]), unit("TFT19_Mordekaiser", ITEMS["TFT19_Mordekaiser"])
    return {
        "id": f"comp-{i}", "name": f"Comp {i}", "tier": "B", "games": 200, "avg_placement": average, "margin": 0.1,
        "carry": main, "key_units": [main, tank], "units": [main, tank], "plan": {"style": style, "summary": style},
        "traits": [{"id": trait, "name": "Sniper", "frequency": 0.9}],
        "early_holder": {"self": False, "id": board[0], "name": board[0], "alternatives": []},
        "early_boards": {"levels": [{"level": 4, "units": [{"id": c} for c in board]}]},
    }


@pytest.fixture
def comps():
    carries = ("TFT19_Karthus", "TFT19_Kaisa")
    return [comp(i, carries[i % 2], 4.3 + i / 20, [CHEAP[(i + k * 3) % 12] for k in range(4)]) for i in range(10)]


def test_what_an_opening_is_worth_for_a_comp(data, comps):
    coach = Trainer(comps, data)
    rod, tear, vest, belt = (f"TFT_Item_{n}" for n in ("NeedlesslyLargeRod", "TearOfTheGoddess", "ChainVest", "GiantsBelt"))
    opening = Opening((CHEAP[0], CHEAP[3], CHEAP[7]), (rod, rod, tear, tear))
    best = coach.ranking(opening)[0]
    assert best.comp["id"] == "comp-0"
    assert [item for item, _ in best.items] == ["TFT_Item_RabadonsDeathcap", "TFT_Item_BlueBuff"]
    assert best.champions == ((CHEAP[0], "holder"), (CHEAP[3], None))  # the third is no part of it
    why = coach.explain(best)
    assert [p["id"] for p in why["items"][0]["parts"]] == [rod, rod] and why["items"][0]["unit"]["name"] == "Karthus"
    assert [c["label"] for c in why["champions"]] == ["holds the carry items early", "is on its level 4 board"]
    # A component is used once: one Rod does not make Rabadon's.
    one_rod = coach.fit(coach.needs[0], Opening((), (rod, tear, vest, belt)))
    assert "TFT_Item_RabadonsDeathcap" not in [i for i, _ in one_rod.items]


def test_every_opening_has_one_clear_answer(data, comps):
    coach = Trainer(comps, data)
    first, seen = Counter(), set()
    for number in range(60):
        question = coach.question(number)
        opening, choices = question["opening"], question["choices"]
        assert question == coach.question(number)  # the same number is the same opening
        assert len(set(opening.champions)) == trainer.CHAMPIONS and len(opening.components) == trainer.COMPONENTS
        assert all(data.champions[c].cost <= 2 for c in opening.champions)
        assert all(data.items[c].kind == "component" and "Spatula" not in c for c in opening.components)
        ranking = coach.ranking(opening)
        assert len(set(choices)) == trainer.CHOICES and coach.usable(opening, choices)
        assert [c for c in choices if trainer.is_right(ranking, c)] == [ranking[0].comp["id"]]
        first[ranking[0].comp["id"]] += 1
        seen.add(opening)
    assert len(seen) == 60 and len(first) >= 8  # the openings lead to most comps


def test_augments_of_one_rarity_offered_at_2_1(data, comps, gamedata):
    rows = [{"id": a, "rarity": "Gold", "rounds": ["2-1"]} for a in gamedata.augments]
    rows.append({"id": rows[0]["id"] + "Late", "rarity": "Gold", "rounds": ["4-2"]})
    coach = Trainer(comps, data, {"augments": rows})
    if len(gamedata.augments) >= trainer.AUGMENTS:
        opening = coach.question(0)["opening"]
        assert len(set(opening.augments)) == trainer.AUGMENTS and set(opening.augments) <= set(gamedata.augments)
        assert {a["rarity"] for a in coach.describe(opening)["augments"]} == {"Gold"}


def test_too_few_comps_ask_nothing(data, comps):
    assert Trainer(comps[:3], data).question(0) is None
    assert Trainer([], data).question(0) is None


def test_a_missed_opening_comes_back_until_it_is_known(data, comps, tmp_path):
    path, coach = tmp_path / "openings.json", Trainer(comps, data)
    asked = trainer.current_question(path, coach, TODAY)
    assert trainer.current_question(path, coach, TODAY) == asked  # still on the page
    right = trainer.Trainer.ranking(coach, trainer.opening_of(asked["opening"]))[0].comp["id"]
    assert trainer.answer(path, coach, "comp-404", TODAY) is None  # not one of the choices
    missed = trainer.answer(path, coach, next(c for c in asked["choices"] if c != right), TODAY)
    assert not missed["right"] and trainer.answer(path, coach, right, TODAY) is None  # answered once

    fresh = trainer.current_question(path, coach, TODAY)
    assert fresh["opening"] != asked["opening"] and not fresh["again"]
    best = coach.ranking(trainer.opening_of(fresh["opening"]))[0].comp["id"]
    assert trainer.answer(path, coach, best, TODAY)["right"]

    day = TODAY
    for wait in (1, 3, 7):
        assert not trainer.due_again(trainer.load_answers(path), day + timedelta(days=wait - 1))
        day += timedelta(days=wait)
        again = trainer.current_question(path, coach, day)
        assert again["again"] and again["opening"] == asked["opening"]
        assert trainer.answer(path, coach, right, day)["right"]
    answers = trainer.load_answers(path)
    assert answers["again"] == [] and (answers["asked"], answers["right"]) == (5, 4)


def test_a_new_tier_list_drops_what_it_makes_unclear(data, comps, tmp_path):
    path = tmp_path / "openings.json"
    asked = trainer.current_question(path, Trainer(comps, data), TODAY)
    gone = [c for c in comps if c["id"] not in asked["choices"]]
    changed = trainer.current_question(path, Trainer(gone, data), TODAY)
    assert changed is None or not set(changed["choices"]) & set(asked["choices"])


def test_the_trainer_page(data, comps, tmp_path):
    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    assert client.get("/openings").status_code == 200  # no data at all
    data.save(settings.gamedata_path)
    save_stats({"comps": comps, "set_number": 19, "boards": 100, "matches": 20, "patches": ["19.2b"], "sources": {}}, settings.stats_path)
    page = client.get("/openings").text
    choices = re.findall(r'name="given" value="([^"]+)"', page)
    assert "Which comp do you head for?" in page and len(choices) == 4
    assert client.post("/openings", data={"given": choices[0]}, headers={"origin": "https://evil.example"}).status_code == 403
    result = html.unescape(client.post("/openings", data={"given": choices[0]}).text)
    assert "The three comps that fit best" in result and "your pick" in result and "Next opening" in result
    assert json.loads(settings.openings_path.read_text(encoding="utf-8"))["asked"] == 1
    assert client.get("/openings?done=1").status_code == 200


def test_the_opening_of_a_finished_game_is_kept_with_its_notes(data, tmp_path):
    path = tmp_path / "journal.json"
    save_entry(path, "EUW1_1", {}, data, {"champions": [CHEAP[0], CHEAP[0], "Nobody"], "components": ["TFT_Item_ChainVest"] * 2 + ["x"]})
    assert load_journal(path)["EUW1_1"]["opening"] == {"champions": [CHEAP[0]], "components": ["TFT_Item_ChainVest"] * 2}
    save_entry(path, "EUW1_2", {}, data, {"champions": [], "components": ["TFT_Item_ChainVest"]})
    assert "opening" not in load_journal(path)["EUW1_2"]
