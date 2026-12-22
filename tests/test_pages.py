"""What every page shares: the menu, and links that keep the mode of their tab."""

import html
import re

import pytest
from fastapi.testclient import TestClient

from autotft.config import DOUBLE_UP, SOLO, Settings
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app
from autotft.web.pages import MENU, keep_mode, menu, with_mode

from conftest import synthetic_boards

BROWSER = {"accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def settings(tmp_path, gamedata):
    """Both modes have a tier list; the ranked one alone has a comp called "only-ranked"."""
    settings = Settings(data_dir=tmp_path)
    gamedata.save(settings.gamedata_path)
    for mode, games in ((SOLO, 60), (DOUBLE_UP, 30)):
        stats = build_stats(synthetic_boards(games), gamedata, patches=["19.2b"])
        if mode == SOLO:
            stats["comps"].append({**stats["comps"][0], "id": "only-ranked", "name": "Sniper Kai'Sa"})
        save_stats(stats, settings.for_mode(mode).stats_path)
    return settings


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def every_page(client) -> list[str]:
    comp = client.get("/api/stats?mode=solo").json()["comps"][0]["id"]
    menu_pages = [page.path for entry in MENU for page in entry.pages]
    return [*menu_pages, f"/comp/{comp}", f"/focus?comp={comp}", f"/compare?a={comp}&b=only-ranked", "/settings", "/data"]


def test_the_mode_in_an_address():
    assert with_mode("/", SOLO) == "/?mode=solo"
    assert with_mode("/comp/x#early", DOUBLE_UP) == "/comp/x?mode=doubleup#early"
    assert with_mode("/augments?q=a&stage=2-1", SOLO) == "/augments?q=a&stage=2-1&mode=solo"
    assert with_mode("/early?mode=doubleup&q=1", SOLO) == "/early?mode=doubleup&q=1"  # the switch itself
    page = '<a href="/me">x</a> <a href="https://x.example/y">y</a> <a href="#top">z</a> <link href="/static/a.css">'
    assert keep_mode(page, SOLO) == page.replace('"/me"', '"/me?mode=solo"')


def test_every_link_keeps_the_mode_of_its_tab(client):
    for mode in (SOLO, DOUBLE_UP):
        for path in every_page(client):
            response = client.get(path + ("&" if "?" in path else "?") + f"mode={mode}")
            assert response.status_code in (200, 404), path
            assert f'data-mode="{mode}"' in response.text
            links = [html.unescape(u) for u in re.findall(r'(?:href|action)="(/[^"]*)"', response.text)]
            other = [u for u in links if not re.search(rf"[?&]mode={mode}(?:[&#]|$)", u)]
            assert links and {u.split("?")[1] for u in other} <= {f"mode={m}" for m in (SOLO, DOUBLE_UP)}, path
            for form in re.findall(r'<form[^>]*method="get".*?</form>', response.text, re.S):
                assert f'name="mode" value="{mode}"' in form, path  # its fields replace the address's


def test_two_tabs_two_modes(client):
    ranked = client.get("/?mode=solo")
    assert client.get("/?mode=doubleup").cookies.get("mode") == DOUBLE_UP  # another tab
    sheet = re.search(r'href="(/comp/[^"#]*)', ranked.text)[1]
    assert 'data-mode="solo"' in client.get(html.unescape(sheet)).text
    assert 'data-mode="solo"' in client.get("/").text  # no mode in the address: the last page seen
    star = client.post("/favorites/only-ranked?mode=doubleup", data={"next": "/#only-ranked"}, follow_redirects=False)
    assert star.headers["location"] == "/?mode=doubleup#only-ranked"


def test_a_comp_of_the_other_mode(client):
    assert client.get("/comp/only-ranked?mode=solo").status_code == 200
    response = client.get("/comp/only-ranked?mode=doubleup", headers=BROWSER)
    page = html.unescape(response.text)
    assert response.status_code == 404 and "This comp is not in this tier list" in page
    assert 'href="/comp/only-ranked?mode=solo"' in page and "Sniper Kai'Sa" in page and "(Ranked)" in page


def test_a_page_that_does_not_exist(client):
    response = client.get("/me/games/EUW1_404", headers=BROWSER)
    assert response.status_code == 404 and "Game not found in My games." in response.text and "Back to the tier list" in response.text
    assert client.get("/nowhere", headers=BROWSER).status_code == 404
    assert client.get("/me/games/EUW1_404").json() == {"detail": "Game not found in My games"}  # a script gets JSON


def test_four_entries_with_every_page_in_them(client, settings):
    assert [entry.label for entry in MENU] == ["Comps", "Guides", "Train", "My games"]
    pages = {page.key: page for entry in MENU for page in entry.pages}
    assert {"focus", "quiz", "openings", "augments"} <= pages.keys()
    for entry in menu({"comps": []}, []):  # no player to learn from yet: no References
        for page in entry.pages:
            if page.key == "focus":
                continue  # one comp on the whole screen: its own bar
            text = client.get(page.path).text
            assert text.count('class="nav-top"') == 4, page.path
            assert f'aria-current="true">{entry.label}</a>' in text, page.path
            if len(entry.pages) > 1:
                assert re.search(rf'aria-current="page" title="[^"]*">{page.label}</a>', text), page.path
    assert "References" not in client.get("/me").text
    settings.reference_players = ["Pro#EUW"]
    assert "References" in client.get("/me").text
    assert "sheet" not in {page.key for entry in menu(None, []) for page in entry.pages}  # nothing to revise yet
