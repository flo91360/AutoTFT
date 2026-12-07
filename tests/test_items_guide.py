"""Items guide: best carriers per item and comps per component, from comp stats (fake data)."""

import html

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.items import item_guide
from autotft.meta.stats import TIER_ORDER, build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards


def test_guide_orders_best_homes_first(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    guide = item_guide(stats, gamedata)
    assert guide["items"], "the synthetic comps carry completed items"
    for entry in guide["items"]:
        ranks = [(TIER_ORDER.index(r["comp"]["tier"]), r["avg_placement"]) for r in entry["best"]]
        assert ranks == sorted(ranks)
        assert all(r["games"] >= 15 and r["share"] >= 0.2 for r in entry["best"])
    built = {b["id"] for c in guide["components"] for b in c["builds"]}
    assert built <= {i["id"] for i in guide["items"]}


def test_guide_without_stats_or_gamedata():
    assert item_guide({"comps": []}, None) == {"items": [], "components": []}


def test_items_page(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    assert "autotft update" in html.unescape(client.get("/items").text)
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    gamedata.save(settings.gamedata_path)
    page = html.unescape(client.get("/items").text)
    assert "By component" in page and "Best carriers" in page
