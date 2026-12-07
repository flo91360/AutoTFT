import html

import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app

from conftest import synthetic_boards


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path)


@pytest.fixture
def client(settings, gamedata):
    stats = build_stats(
        synthetic_boards(60),
        gamedata,
        patches=["16.24"],
        sources={"platforms": ["euw1", "kr"], "min_tier": "DIAMOND", "queue_id": 1100},
    )
    save_stats(stats, settings.stats_path)
    return TestClient(create_app(settings))


def text(response) -> str:
    assert response.status_code == 200, response.text
    return html.unescape(response.text)


def test_empty_state(settings):
    client = TestClient(create_app(settings))
    assert "autotft update" in text(client.get("/"))
    assert "No data yet" in text(client.get("/augments"))
    assert client.get("/api/stats").status_code == 404
    assert client.get("/comp/anything").status_code == 404


def test_tier_list(client):
    page = text(client.get("/"))
    assert "Pentakill Karthus" in page and "K/DA Ahri" in page and "Sniper Kai'Sa" in page
    assert page.index("Pentakill Karthus") < page.index("Sniper Kai'Sa")
    assert 'data-code="02' in page and "TFTSet19" in page
    assert "Prismatic Tour (Set 19)" in page and "patch 16.24" in page
    assert "Diamond and above, EUW1, KR" in page
    # Stars on every unit, and the key units with their items.
    assert 'class="stars s2"' in page and 'class="stars s3"' in page  # Kai'Sa ends 3-star
    assert page.count('class="key-unit"') == 9  # three per comp
    # Margins of error, the meaning of each tier, and the comps to learn first.
    assert "Learn these first" in page and "± 0." in page
    assert "surely better than" in page or "probably" in page
    assert 'href="/augments"' in page  # the synthetic games carry augments


def test_variants_and_hidden_augments(settings, gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    lead, other, *_ = stats["comps"]
    # Pretend the second comp shares the first one's carry, and that Riot sends no augments.
    lead["variants"] = [{k: other[k] for k in ("id", "name", "tier", "avg_placement", "margin", "games")}]
    other["variant_of"] = {"id": lead["id"], "name": lead["name"]}
    stats["augments"] = []
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))

    page = text(client.get("/"))
    assert "Variants:" in page
    assert page.count('class="comp-name"') == len(stats["comps"]) - 1  # the variant has no card of its own
    assert 'href="/augments"' not in page
    sheet = text(client.get(f"/comp/{other['id']}"))
    assert "A variant of" in sheet and f'<a href="/comp/{lead["id"]}">{lead["name"]}</a>' in sheet


def test_comp_sheet(client):
    page = text(client.get("/comp/pentakill-karthus"))
    for expected in ("Rabadon's Deathcap", "Mordekaiser", "Needlessly Large Rod", "Level 8 roll down", "Key units"):
        assert expected in page
    assert "no usual items" in page  # the third key unit holds nothing in this comp
    reroll = text(client.get("/comp/sniper-kai-sa"))
    assert "Reroll at level 6" in reroll
    assert client.get("/comp/unknown").status_code == 404


def test_augments_page(client):
    page = text(client.get("/augments"))
    assert "Pentakill Quest" in page and "Rich Get Richer" in page
    assert page.index("Pentakill Quest") < page.index("Rich Get Richer")


def test_api_and_static(client):
    data = client.get("/api/stats").json()
    assert [c["id"] for c in data["comps"]] == ["pentakill-karthus", "k-da-ahri", "sniper-kai-sa"]
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200
