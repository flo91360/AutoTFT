"""From early picks to final comps (fake data)."""

import html

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.openers import comps_for_picks, pickable, roles_in
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards


def by_name(stats):
    return {c["name"]: c for c in stats["comps"]}


def test_roles_and_ranking(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata)
    comps = by_name(stats)
    assert roles_in(comps["Pentakill Karthus"], "TFT19_Olaf") == "holder"
    assert roles_in(comps["Pentakill Karthus"], "TFT19_Jhin") == "alternative"
    assert roles_in(comps["Sniper Kai'Sa"], "TFT19_Kaisa") == "carry"
    assert roles_in(comps["K/DA Ahri"], "TFT19_Yorick") is None

    rows = comps_for_picks(stats["comps"], ["TFT19_Olaf"])
    # Olaf holds Karthus's items: that comp comes first; it only sits on the other boards.
    assert rows[0]["comp"]["name"] == "Pentakill Karthus"
    assert rows[0]["matches"] == [
        {"id": "TFT19_Olaf", "name": "Olaf", "role": "holder", "label": "holds the carry items early"}
    ]
    assert all(r["comp"]["tier"] for r in rows) and len(rows) >= 2
    assert comps_for_picks(stats["comps"], ["TFT19_Unknown"]) == []

    both = comps_for_picks(stats["comps"], ["TFT19_Akali", "TFT19_Kaisa"])
    assert {r["comp"]["name"] for r in both[:2]} == {"K/DA Ahri", "Sniper Kai'Sa"}


def test_pickable_champions(gamedata):
    stats = build_stats(synthetic_boards(60), gamedata)
    choices = pickable(stats["comps"], gamedata)
    assert [c["name"] for c in choices[1]] == ["Akali", "Jhin", "Yorick"]
    assert {c["name"] for c in choices[3]} == {"Evelynn", "Mordekaiser"}
    fallback = pickable(stats["comps"])
    assert {c["name"] for c in fallback[2]} == {"Kai'Sa", "Olaf"}


def test_picks_page(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path, api_key="RGAPI-test")
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    gamedata.save(settings.gamedata_path)
    client = TestClient(create_app(settings))
    page = html.unescape(client.get("/picks").text)
    assert "Early picks: where they lead" in page and "3-cost (box, orb)" in page and "Mordekaiser" in page
    assert "from your picks" not in page
    page = html.unescape(client.get("/picks?u=TFT19_Olaf&u=bogus").text)
    assert "comps from your picks" in page and "Olaf holds the carry items early" in page.replace("</strong>", "").replace("<strong>", "")
    assert page.index("Pentakill Karthus") < page.index("K/DA Ahri")
