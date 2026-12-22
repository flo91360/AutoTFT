"""The two comps to move to when one does not come together."""

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.fallbacks import fallbacks, kept
from autotft.meta.stats import save_stats
from autotft.web.app import create_app

from conftest import text
from test_me import stats  # noqa: F401 (fixture)


def unit(name: str, cost: int = 3, items: str = "") -> dict:
    return {"id": name, "name": name.title(), "cost": cost, "items": [{"id": i, "name": i.upper(), "frequency": 0.5} for i in items]}


def comp(name: str, avg: float, units: list[dict], early: tuple[str, ...] = ()) -> dict:
    """A comp whose first unit is the carry; the units with items are its key units."""
    return {
        "id": name, "name": name.title(), "tier": "A", "avg_placement": avg, "carry": units[0],
        "key_units": [u for u in units if u["items"]], "units": units, "final_board": [u["id"] for u in units],
        "early_boards": {"levels": [{"level": 4, "units": [unit(n, 1) for n in early]}]},
    }


MINE = comp("mine", 4.2, [unit("ann", 4, "abc"), unit("bob", 3, "xyz"), unit("cat"), unit("dan")], early=("eve", "fay"))
SAME_ITEMS = comp("same-items", 4.0, [unit("gus", 4, "abd"), unit("hal", 3, "xyz"), unit("ivy")])
SAME_CHAMPIONS = comp("same-champions", 4.1, [unit("jan", 5, "pqr"), unit("cat"), unit("dan"), unit("eve"), unit("fay")])
UNRELATED = comp("unrelated", 3.5, [unit("kim", 4, "stu"), unit("lou")])


def test_what_a_move_keeps():
    row = kept(MINE, SAME_ITEMS)
    assert [(i["item"]["id"], i["from_carry"]) for i in row["items"]] == [(i, True) for i in "ab"] + [(i, False) for i in "xyz"]
    assert [(h["unit"]["id"], [i["id"] for i in h["items"]]) for h in row["holders"]] == [("gus", ["a", "b"]), ("hal", ["x", "y", "z"])]
    assert row["champions"] == []
    row = kept(MINE, SAME_CHAMPIONS)  # the champions of the early boards count too
    assert [u["id"] for u in row["champions"]] == ["cat", "dan", "eve", "fay"] and row["holders"] == []


def test_one_for_the_items_one_for_the_champions():
    rows = fallbacks(MINE, [MINE, UNRELATED, SAME_CHAMPIONS, SAME_ITEMS])
    assert [(r["comp"]["id"], r["keeps"]) for r in rows] == [("same-items", "items"), ("same-champions", "champions")]
    assert [r["keeps"] for r in fallbacks(MINE, [SAME_CHAMPIONS, UNRELATED])] == ["champions"]
    assert fallbacks(MINE, [MINE, UNRELATED]) == []  # nothing worth keeping: no advice
    weaker = {**SAME_ITEMS, "id": "weaker", "avg_placement": 4.9}
    assert fallbacks(MINE, [weaker, SAME_ITEMS])[0]["comp"]["id"] == "same-items"  # as much kept: the better place


def test_the_second_screen_and_the_comp_sheet_show_them(tmp_path, stats):  # noqa: F811
    settings = Settings(data_dir=tmp_path)
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))
    page = text(client.get("/focus?comp=pentakill-karthus"))
    assert "If it does not come together" in page and 'href="/focus?comp=k-da-ahri"' in page
    assert "Keeps your items" in page  # Ahri wants the three items of Karthus
    for level in (4, 5, 6, 7):
        assert f"<b>Level {level}</b>" in page
    assert 'id="plan-b"' in text(client.get("/comp/pentakill-karthus"))
