"""One language for names: every page shows champions, traits, items and comps as the game client does."""

import re
from dataclasses import replace
from html.parser import HTMLParser

import pytest
from fastapi.testclient import TestClient

from autotft.config import DOUBLE_UP, SOLO, Settings
from autotft.me import save_cache
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app
from autotft.web.pages import MENU

from conftest import synthetic_boards
from test_augments_guide import with_augments
from test_me import my_matches


def local(name: str) -> str:
    """A made-up client's language: nothing of the English name is left in it."""
    return "ø" + name[::-1]


@pytest.fixture
def translated(gamedata):
    def names(group):
        return {api: replace(entry, local_name=local(entry.name)) for api, entry in group.items()}

    game = with_augments(gamedata)
    augments = {**gamedata.augments, **game.augments}
    texts = {api: replace(a, local_name=local(a.name), local_description="ø") for api, a in augments.items()}
    return replace(game, champions=names(game.champions), traits=names(game.traits), items=names(game.items), augments=texts)


class Visible(HTMLParser):
    """The words a player reads: no tooltip, no script, and not what is marked as English on purpose."""

    VOID = {"br", "img", "input", "meta", "link", "hr", "path", "circle", "line", "rect", "polyline"}

    def __init__(self, page: str) -> None:
        super().__init__()
        self.words: list[str] = []
        self.open: list[tuple[str, bool]] = []
        self.feed(page)

    def handle_starttag(self, tag, attrs):
        if tag not in self.VOID:
            self.open.append((tag, tag in ("script", "style") or (tag != "html" and dict(attrs).get("lang") == "en")))

    def handle_endtag(self, tag):
        while self.open and self.open.pop()[0] != tag:
            pass

    def handle_data(self, data):
        if data.strip() and not any(hidden for _, hidden in self.open):
            self.words.append(data.strip())


def test_no_page_shows_an_english_name(tmp_path, translated):
    settings = Settings(data_dir=tmp_path)
    translated.save(settings.gamedata_path)
    for mode in (SOLO, DOUBLE_UP):
        save_stats(build_stats(synthetic_boards(60), translated, patches=["19.2b"]), settings.for_mode(mode).stats_path)
    games = my_matches()
    save_cache(settings.my_matches_path, games)
    client = TestClient(create_app(settings))
    comps = [c["id"] for c in client.get("/api/stats?mode=solo").json()["comps"]]
    paths = [p.path for entry in MENU for p in entry.pages]
    paths += [f"/comp/{c}" for c in comps] + [f"/focus?comp={c}" for c in comps] + [f"/quiz?q=items:{c}&given=x" for c in comps]
    paths += [f"/quiz?q=early:{c}&given=x" for c in comps] + [f"/me/games/{m}" for m in games["matches"]]
    paths += [f"/compare?a={comps[0]}&b={comps[1]}", "/picks?u=TFT19_Olaf&u=TFT19_Akali"]

    entries = [*translated.champions.values(), *translated.traits.values(), *translated.items.values()]
    english = re.compile("|".join(rf"(?<!\w){re.escape(e.name)}(?!\w)" for e in entries))
    left, shown = {}, 0
    for path in paths:
        response = client.get(path + ("&" if "?" in path else "?") + "mode=solo")
        assert response.status_code == 200, path
        words = " | ".join(Visible(response.text).words)
        shown += words.count("ø")
        if found := sorted(set(english.findall(words))):
            left[path] = [(name, words[max(0, words.index(name) - 40) : words.index(name) + 40]) for name in found]
    assert not left, left
    assert shown > 500  # the names are there, in the client's language


def test_a_trait_and_an_item_with_the_same_english_name(gamedata):
    """"Ionic Spark" is a trait (the same in French) and an item ("Étincelle ionique")."""
    both = replace(
        gamedata,
        traits={**gamedata.traits, "TFT19_Sniper": replace(gamedata.traits["TFT19_Sniper"], local_name="Sniper")},
        items={**gamedata.items, "TFT_Item_BlueBuff": replace(gamedata.items["TFT_Item_BlueBuff"], name="Sniper", local_name="Fusil")},
    )
    assert "Sniper" not in both.local_names()  # "Sniper Kai'Sa" keeps the trait's name
    assert both.local_names(items_first=True)["Sniper"] == "Fusil"
