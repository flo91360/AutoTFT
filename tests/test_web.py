import html

import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.elo import band_index, elo_bands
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
    assert "paste your Riot API key" in text(client.get("/"))  # first run: no key yet
    settings.api_key = "RGAPI-test"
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
    assert page.count("data-key-unit") == 9  # three per comp, marked on the board
    comps = client.get("/api/stats").json()["comps"]
    holding = sum(1 for c in comps for k in c["key_units"] if k["items"])
    assert page.count('class="unit-items"') == holding == 7  # items under the key units that hold some
    assert 'title="Rabadon\'s Deathcap"' in page
    # Margins of error, the meaning of each tier, and the comps to learn first.
    assert "Learn these first" in page and "± 0." in page
    assert "proven better than average" in page
    assert 'href="/augments"' in page  # the synthetic games carry augments


def test_final_carries_and_hidden_augments(settings, gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    lead, other, *_ = stats["comps"]
    # Pretend some of the lead comp's games end on the other's carry, and that Riot sends no augments.
    late = {**lead["final_carries"][0], **{k: other["carry"][k] for k in ("id", "name", "cost", "icon")}, "share": 0.25}
    lead["final_carries"].append(late)
    stats["augments"] = []
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))

    page = text(client.get("/"))
    assert page.count("Ends on:") == 1 and page.count('class="comp-name"') == len(stats["comps"])
    assert 'href="/augments"' not in page
    sheet = text(client.get(f"/comp/{lead['id']}"))
    assert "How its games end" in sheet and "25%" in sheet
    assert "How its games end" not in text(client.get(f"/comp/{other['id']}"))  # one carry: nothing to split


def test_an_old_comp_id_leads_to_the_comp_that_took_it_over(settings, gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    comp = stats["comps"][0]
    comp["also_known_as"] = ["old-name"]
    save_stats(stats, settings.stats_path)
    settings.favorites_path.write_text('["old-name"]', encoding="utf-8")
    client = TestClient(create_app(settings))

    moved = client.get("/comp/old-name", follow_redirects=False)
    assert moved.status_code == 303 and moved.headers["location"] == f"/comp/{comp['id']}"
    assert "Your favourites" in text(client.get("/"))
    assert comp["name"] in text(client.get("/focus?comp=old-name"))
    # Taking the star off the comp removes the star given under its old name.
    client.post(f"/favorites/{comp['id']}", headers={"origin": "http://testserver"})
    assert settings.favorites_path.read_text(encoding="utf-8") == "[]"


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


def test_settings_page_saves_and_checks_the_key(tmp_path):
    env_file = tmp_path / "settings.env"
    env_file.write_text("# mine\nAUTOTFT_LOCALE=fr_fr\n", encoding="utf-8")
    settings = Settings(data_dir=tmp_path / "data", env_file=env_file)
    checked = []

    async def fake_check(key, platform):
        checked.append((key, platform))
        return "ok"

    client = TestClient(create_app(settings, key_checker=fake_check))
    assert "RGAPI-" in text(client.get("/settings"))
    response = client.post(
        "/settings",
        data={"api_key": "RGAPI-new", "riot_id": "Someone#EUW", "my_platform": "euw1"},
        follow_redirects=False,
    )
    assert response.status_code == 303 and "key=ok" in response.headers["location"]
    assert checked == [("RGAPI-new", "euw1")]
    saved = env_file.read_text(encoding="utf-8")
    assert "RIOT_API_KEY=RGAPI-new" in saved and "AUTOTFT_RIOT_ID=Someone#EUW" in saved
    assert "AUTOTFT_LOCALE=fr_fr" in saved and "# mine" in saved
    assert settings.api_key == "RGAPI-new"
    assert "RGAPI-new" not in text(client.get("/settings"))  # never shown back

    # An empty key field keeps the saved key; a bad Riot ID is refused.
    client.post("/settings", data={"api_key": "", "riot_id": "", "my_platform": "kr"})
    assert Settings.from_env(env_file).api_key == "RGAPI-new"
    assert Settings.from_env(env_file).riot_id is None
    assert Settings.from_env(env_file).coach_tier == "DIAMOND"
    client.post("/settings", data={"my_platform": "kr", "coach_tier": "master"})
    assert Settings.from_env(env_file).coach_tier == "MASTER"
    assert 'value="MASTER" selected' in client.get("/settings").text
    client.post("/settings", data={"my_platform": "kr", "stats_region": "all"})
    assert Settings.from_env(env_file).stats_region == "all"
    bad = client.post("/settings", data={"riot_id": "NoTag", "my_platform": "euw1"})
    assert bad.status_code == 400 and "Name#TAG" in html.unescape(bad.text)
    other_site = client.post("/settings", data={"api_key": "x"}, headers={"origin": "https://evil.example"})
    assert other_site.status_code == 403


def test_hide_five_cost_carries(settings, gamedata):
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    five, *others = [c for c in stats["comps"] if c.get("carry")]
    five["carry"]["cost"] = 5  # pretend the best comp's carry is a 5-cost unit
    save_stats(stats, settings.stats_path)
    client = TestClient(create_app(settings))

    page = text(client.get("/"))
    assert "Hide comps with a 5-cost carry" in page and "1 comp built on a 5-cost carry" in page
    assert f'href="/comp/{five["id"]}"' in page  # off by default

    page = text(client.get("/?hide_5cost=1"))
    assert "Hiding comps with a 5-cost carry" in page and "1 comp hidden" in page
    assert f'href="/comp/{five["id"]}"' not in page  # gone from the tiers and from "learn first"
    assert f'href="#{five["id"]}"' not in page
    assert all(f'href="/comp/{c["id"]}"' in page for c in others)
    assert "Learn these first" in page

    # The choice is remembered, on every page that lists comps.
    assert client.cookies.get("hide_5cost") == "1"
    assert f'href="/comp/{five["id"]}"' not in text(client.get("/"))
    assert f'/comp/{five["id"]}"' not in text(client.get("/items"))
    assert "Hiding comps with a 5-cost carry" in text(client.get("/early"))
    assert client.get(f"/comp/{five['id']}").status_code == 200  # its sheet stays reachable

    page = text(client.get("/?hide_5cost=0"))
    assert f'href="/comp/{five["id"]}"' in page
    assert client.cookies.get("hide_5cost") == "0"


def test_elo_menu(settings, gamedata):
    # Diamond+ in stats.json (the default band), Gold+ in its own file with one comp only.
    bands = elo_bands({"a": "DIAMOND", "b": "GOLD"}, {"a", "b"}, "GOLD", min_matches=1)
    for tier, boards in (("DIAMOND", 60), ("GOLD", 40)):
        stats = build_stats(
            synthetic_boards(boards),
            gamedata,
            patches=["16.24"],
            sources={"platforms": ["euw1"], "min_tier": tier, "queue_id": 1100},
        )
        stats["elo"] = band_index(bands, tier, "DIAMOND")
        if tier == "GOLD":
            stats["comps"] = stats["comps"][:1]
        save_stats(stats, settings.stats_path if tier == "DIAMOND" else settings.band_stats_path(tier))
    client = TestClient(create_app(settings))

    page = text(client.get("/"))
    assert 'name="elo"' in page and '<option value="diamond" title="1 games" selected>Diamond+</option>' in page
    assert ">Challenger (no games yet)</option>" in page
    assert '<option value="emerald" title="1 games" disabled>Emerald+ (same games as Diamond+)</option>' in page
    assert "from 60 Diamond+ games" in page and "Diamond and above" in page

    response = client.get("/?elo=gold")
    assert "from 40 Gold+ games" in text(response) and "Gold and above" in response.text
    assert response.cookies.get("elo") == "gold"
    assert "from 40 Gold+ games" in text(client.get("/"))  # remembered
    assert client.get("/api/stats").json()["elo"]["tier"] == "GOLD"
    assert "final boards of Gold+ games" in text(client.get("/items"))
    # The menu keeps the page's other choices.
    assert '<input type="hidden" name="u" value="TFT19_Ahri">' in text(client.get("/picks?u=TFT19_Ahri"))

    # A comp nobody plays in the band just picked: that band's tier list.
    gold_comp = client.get("/api/stats").json()["comps"][0]["id"]
    default_comps = client.get("/api/stats?elo=diamond").json()["comps"]  # back to Diamond+
    missing = next(c["id"] for c in default_comps if c["id"] != gold_comp)
    assert client.get(f"/comp/{missing}").status_code == 200
    response = client.get(f"/comp/{missing}?elo=gold", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/"
    assert client.get(f"/comp/{missing}").status_code == 404  # Gold+ is remembered now

    # An unknown choice changes nothing; a band without its file shows the default band.
    assert "from 40 Gold+ games" in text(client.get("/?elo=bronze-ish"))
    assert "from 60 Diamond+ games" in text(client.get("/?elo=platinum"))


def test_pages_show_riot_legal_notice(tmp_path):
    from autotft.web.app import create_app
    from fastapi.testclient import TestClient

    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    assert "isn't endorsed by Riot Games" in client.get("/settings").text


def test_names_as_the_game_client_shows_them(client, settings, gamedata):
    from dataclasses import replace

    french = replace(
        gamedata,
        traits={**gamedata.traits, "TFT19_Pentakill": replace(gamedata.traits["TFT19_Pentakill"], local_name="Pentakill")},
        champions={**gamedata.champions, "TFT19_Karthus": replace(gamedata.champions["TFT19_Karthus"], local_name="Karthus le Liche")},
        items={
            **gamedata.items,
            "TFT_Item_RabadonsDeathcap": replace(gamedata.items["TFT_Item_RabadonsDeathcap"], local_name="Coiffe de Rabadon"),
        },
    )
    page = text(client.get("/"))
    assert "Karthus le Liche" not in page  # no client names saved yet: English everywhere
    french.save(settings.gamedata_path)
    page = text(client.get("/"))
    assert "Pentakill Karthus le Liche" in page  # comp names use the client's words
    assert 'title="Coiffe de Rabadon · Rabadon\'s Deathcap"' in page  # the English name stays in the tooltip
    search = page.split('id="pentakill-karthus"')[1].split('data-search="')[1].split('"')[0]
    assert search.startswith("pentakill karthus ") and "pentakill karthus le liche" in search  # both names find it
    assert client.get("/comp/pentakill-karthus").status_code == 200  # comp ids keep the English names


def test_focus_view_keeps_the_comp_picked(client):
    page = text(client.get("/focus"))
    assert "Pick your comp" in page and "Pentakill Karthus" in page  # the picker lists the comps
    response = client.get("/focus?comp=pentakill-karthus")
    page = text(response)
    assert "<h1>" in page and "Levels" in page and "Carry build" in page
    assert response.cookies.get("focus_comp") == "pentakill-karthus"
    again = text(client.get("/focus"))  # the cookie brings it back
    assert "Pick your comp" not in again and 'value="pentakill-karthus" selected' in again
    assert "never reads a game in progress" in again
    assert 'href="/focus?comp=pentakill-karthus"' in text(client.get("/comp/pentakill-karthus"))


def test_style_filter_and_favourites_first(client, settings):
    page = text(client.get("/"))
    assert "All styles" in page and "Fast 9" in page and "Your favourites" not in page
    styles = {c["id"]: c["plan"]["style"] for c in client.get("/api/stats").json()["comps"]}
    assert "reroll" in styles.values() and set(styles.values()) != {"reroll"}  # the filter has work to do
    page = text(client.get("/?style=reroll"))
    for comp_id, style in styles.items():
        assert (f'id="{comp_id}"' in page) == (style == "reroll")
    assert text(client.get("/?style=bogus")).count('data-filter-item="comps"') == text(client.get("/")).count('data-filter-item="comps"')

    origin = {"origin": "http://testserver"}
    response = client.post("/favorites/sniper-kai-sa", data={"next": "/#sniper-kai-sa"}, headers=origin, follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/#sniper-kai-sa"
    page = text(client.get("/"))
    assert "Your favourites" in page and page.index("Your favourites") < page.index("Learn these first")
    assert 'aria-pressed="true"' in page
    assert 'aria-pressed="true"' in text(client.get("/comp/sniper-kai-sa"))
    client.post("/favorites/sniper-kai-sa", data={"next": "//evil.example"}, headers=origin)
    assert "Your favourites" not in text(client.get("/"))  # starred twice: unstarred
    response = client.post("/favorites/x", data={"next": "//evil.example"}, headers=origin, follow_redirects=False)
    assert response.headers["location"] == "/"
    assert client.post("/favorites/x", headers={"origin": "http://evil.example"}).status_code == 403


def test_compare_two_comps(client):
    page = text(client.get("/compare"))
    assert "Pick a comp" in page and "Shared units" not in page
    page = text(client.get("/compare?a=pentakill-karthus&b=k-da-ahri"))
    assert "Average place" in page and "Carry build" in page and "Shared units" in page
    assert page.count('class="compare-table"') == 1 and "Pentakill Karthus" in page and "K/DA Ahri" in page
    assert "Pick a second comp" in text(client.get("/compare?a=pentakill-karthus"))
    assert 'href="/compare?a=pentakill-karthus"' in text(client.get("/comp/pentakill-karthus"))


def test_basics_page(client):
    from autotft.fundamentals import levels_by_stage, stage_of

    page = text(client.get("/"))
    assert 'href="/basics"' in page
    page = text(client.get("/basics"))
    assert "Interest" in page and "+5" in page and "Level plans" in page and "Fast 9" in page
    assert [stage_of(r) for r in (1, 4, 5, 11, 12, 19)] == [1, 1, 2, 2, 3, 4]
    rows = levels_by_stage({"12": {"boards": 4, "level": 6.0, "value": 30}, "13": {"boards": 6, "level": 7.0, "value": 40},
                            "30": {"boards": 2, "level": 8.0, "value": 70}})
    assert rows == [{"stage": 3, "boards": 10, "level": 6.6, "value": 36}]  # stage 5 has too few players


class FakeRefresh:
    def __init__(self, problem=None):
        self.problem, self.started = problem, 0
        self.state = {"state": "idle", "started_at": None, "finished_at": None, "error": None, "games": None}

    def start(self):
        if self.problem:
            return self.problem
        self.started += 1
        self.state = {**self.state, "state": "running"}
        return None

    def status(self):
        return dict(self.state)


def test_my_games_refresh_button(settings, gamedata):
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    settings.riot_id = "Tester#EUW"
    refresh = FakeRefresh()
    client = TestClient(create_app(settings, my_games_refresh=refresh))
    page = text(client.get("/me"))
    assert "Refresh my games" in page and 'action="/me/refresh"' in page

    response = client.post("/me/refresh", headers={"Accept": "application/json"})
    assert response.status_code == 200 and response.json()["state"] == "running"
    assert refresh.started == 1
    assert client.get("/api/me/refresh").json()["state"] == "running"
    assert "Reading your games…" in text(client.get("/me"))  # opened while it runs: the button waits

    response = client.post("/me/refresh", follow_redirects=False)  # without scripts: back to the page
    assert response.status_code == 303 and response.headers["location"] == "/me"
    refused = client.post("/me/refresh", headers={"Origin": "http://evil.example"})
    assert refused.status_code == 403


def test_my_games_refresh_button_explains_a_refusal(settings, gamedata):
    save_stats(build_stats(synthetic_boards(60), gamedata, patches=["16.24"]), settings.stats_path)
    settings.riot_id = "Tester#EUW"
    client = TestClient(create_app(settings, my_games_refresh=FakeRefresh("Add your Riot API key on the Settings page first")))
    response = client.post("/me/refresh", headers={"Accept": "application/json"})
    assert response.status_code == 409 and "API key" in response.json()["error"]
    response = client.post("/me/refresh")  # follows the redirect
    assert "Add your Riot API key on the Settings page first" in text(response)
