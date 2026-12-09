"""MetaTFT's augment tier list: read, saved for the Augments page, and shown there."""

import html
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.augment_tiers import augment_tier_list, load_augment_stats, save_augment_stats
from autotft.meta.augments import augment_guide, guide_entries
from autotft.meta.metatft import (
    LOOKUP_URL,
    TIER_LIST_URL,
    MetaTFTError,
    fetch_tier_list,
    parse_lookup,
    parse_tier_list,
    refresh_augment_tiers,
)
from autotft.meta.stats import build_stats, save_stats
from autotft.web.app import create_app
from conftest import synthetic_boards
from test_augments_guide import AUGMENTS, with_augments

CLIENT = httpx.Client  # some tests below replace httpx.Client

# Shaped like api-hc.metatft.com/tft-stat-api/augments_tiers (author left out).
TIER_LIST = {
    "tags": {},
    "content": {
        "content": {
            "tierList": [
                {"label": "S", "color": "#ff7e83", "content": [{"id": "DA_HedgeFund", "type": "augment"}]},
                {"label": "A", "content": [
                    {"id": "DA_19_KDACrown", "type": "augment"},
                    {"id": "DA_SilverSpoon", "type": "augment"},
                    {"id": "DA_19_KDACirclet", "type": "augment"},
                ]},
                {"label": "B", "content": [{"id": "DA_RollingForDays"}, {"id": "DA_HedgeFund"}]},  # listed twice
                {"label": "D", "content": [{"id": "DA_CheatCode"}, {"id": "DA_NotInTheGame"}]},
                {"label": "Notes", "content": [{"id": "DA_BoosterPack"}]},  # not a tier
            ],
            "tierListType": "Augments",
        },
        "created_at": "2026-11-24T21:26:40.995Z",
        "updated_at": "2026-12-09T01:32:13.205Z",
    },
    "tft_set": "TFTSet19",
    "tier_list_set": "TFTSet19",
    "queue_id": 1100,
}
# Shaped like data.metatft.com/lookups/TFTSet19_latest_en_us.json.
LOOKUP = {
    "augments": [
        {"apiName": "DA_HedgeFund", "name": "Hedge Fund", "en_name": "Hedge Fund", "rarity": "Silver",
         "manual_tags": ["econ"], "rounds": ["2-1"], "type": "regular",
         "desc": 'Gain <TFTCurveTable row="Gold"/> gold. Your team gains <TFTCurveTable row="Amp" format="percent"/> '
                 'Damage Amp, <TFTCurveTable row="Speed" format="percentMinusOne"/> <Keyword>Attack Speed</> and '
                 '<TFTCurveTable row="incoming" format="invertedPercent"/> Durability.'
                 '<br><rules>Then <TFTCurveTable row="Missing" style="rules"/> more.</>',
         "curveValues": {"Gold": [[1, 12.0]], "Amp": [[1, 0.08]], "Incoming": [[1, 0.97]]},
         "curveTable": {"Gold": [[1, 99]], "Speed": [[0, 1.15], [12, 1.3]]}},
        {"apiName": "DA_SilverSpoon", "name": "Silver Spoon", "rarity": "Gold", "manual_tags": ["econ", "scaling"],
         "rounds": ["2-1", "3-2"]},
        {"apiName": "DA_19_KDACrown", "name": "K/DA Crown", "rarity": "Prismatic", "manual_tags": ["trait"],
         "rounds": ["2-1"]},
        {"apiName": "DA_19_KDACirclet", "name": "K/DA Circlet", "rarity": "Prismatic", "manual_tags": ["trait"],
         "rounds": ["3-2", "4-2"]},
        {"apiName": "DA_RollingForDays", "name": "Rolling For Days", "rarity": "Silver", "manual_tags": [],
         "rounds": []},
        {"apiName": "DA_CheatCode", "name": "Cheat Code", "rarity": "Mythic", "manual_tags": ["misc", 3],
         "rounds": ["4-2", "5-1"]},
        "not an augment",
    ],
}
# The same file in the game's language: its names, and all details of an augment the English file lacks.
LOOKUP_FR = {
    "augments": [
        {"apiName": "DA_HedgeFund", "name": "Spéculation", "en_name": "Hedge Fund", "rarity": "Silver",
         "desc": 'Gagnez <TFTCurveTable row="Gold"/> PO.', "curveTable": {"Gold": [[1, 12]]}},
        {"apiName": "DA_NotInTheGame", "name": "Pas encore là", "en_name": "Not Yet There", "rarity": "Gold",
         "desc": 'Gagnez <TFTCurveTable row="Gold"/> PO. <rules>Une fois.</rules>', "curveTable": {"Gold": [[1, 3]]}},
    ],
}
HEDGE_TEXT = "Gain 12 gold. Your team gains 8% Damage Amp, 15% Attack Speed and 3% Durability. Then ? more."
NOW = datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)


def metatft_client(
    calls: list[str], *, tiers: int = 200, lookup: int = 200, tier_list: dict = TIER_LIST
) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        assert request.headers["User-Agent"].startswith("AutoTFT/")
        if str(request.url) == TIER_LIST_URL:
            return httpx.Response(tiers, json=tier_list)
        if str(request.url) == LOOKUP_URL.format(set_key="TFTSet19", language="en_us"):
            return httpx.Response(lookup, json=LOOKUP)
        if str(request.url) == LOOKUP_URL.format(set_key="TFTSet19", language="fr_fr"):
            return httpx.Response(lookup, json=LOOKUP_FR)
        return httpx.Response(404)

    return CLIENT(transport=httpx.MockTransport(handler))


def test_parse_tier_list():
    set_key, updated_at, pairs = parse_tier_list(TIER_LIST)
    assert set_key == "TFTSet19" and updated_at == "2026-12-09T01:32:13.205Z"
    assert pairs == [
        ("DA_HedgeFund", "S"), ("DA_19_KDACrown", "A"), ("DA_SilverSpoon", "A"), ("DA_19_KDACirclet", "A"),
        ("DA_RollingForDays", "B"), ("DA_CheatCode", "D"), ("DA_NotInTheGame", "D"),
    ]
    plus = {"content": {"content": {"tierList": [{"label": "s+", "content": [{"id": "X"}]}]}}}
    assert parse_tier_list(plus)[2] == [("X", "S")]
    for broken in ({}, {"content": "none"}, {"content": {"content": {"tierList": []}}}, {"content": {"content": {}}}):
        with pytest.raises(MetaTFTError):
            parse_tier_list(broken)


def test_parse_lookup():
    found = parse_lookup(LOOKUP)
    assert found["DA_SilverSpoon"] == {"name": "Silver Spoon", "shown": "Silver Spoon", "description": None,
                                       "rarity": "Gold", "tags": ["econ", "scaling"], "rounds": ["2-1", "3-2"]}
    assert found["DA_CheatCode"] == {"name": "Cheat Code", "shown": "Cheat Code", "description": None,
                                     "rarity": None, "tags": ["misc"], "rounds": ["4-2"]}
    # The values in the text come from the augment's curve values, else its curve table; one
    # in neither shows as "?".
    assert found["DA_HedgeFund"]["description"] == HEDGE_TEXT
    french = parse_lookup(LOOKUP_FR)["DA_HedgeFund"]
    assert french["shown"] == "Spéculation" and french["name"] == "Hedge Fund"
    assert french["description"] == "Gagnez 12 PO."
    assert parse_lookup({"augments": "none"}) == {} and parse_lookup([]) == {}


def test_fetch_tier_list():
    calls: list[str] = []
    with metatft_client(calls) as client:
        data = fetch_tier_list(client, now=NOW, language="fr_fr")
    assert calls == [
        TIER_LIST_URL,
        "https://data.metatft.com/lookups/TFTSet19_latest_en_us.json",
        "https://data.metatft.com/lookups/TFTSet19_latest_fr_fr.json",
    ]
    assert data["source"] == "MetaTFT" and data["kind"] == "tier list" and data["set"] == "TFTSet19"
    assert data["url"] == "https://www.metatft.com/augments" and data["by"] == "MetaTFT's esports team"
    assert data["fetched_at"] == "2026-12-09T15:00:00+00:00" and data["updated_at"].startswith("2026-12-09T01:32")
    rows = {row["id"]: row for row in data["augments"]}
    assert rows["DA_HedgeFund"] == {
        "id": "DA_HedgeFund", "tier": "S", "name": "Hedge Fund", "rarity": "Silver", "tags": ["econ"],
        "rounds": ["2-1"], "description": HEDGE_TEXT, "local_name": "Spéculation",
        "local_description": "Gagnez 12 PO.",
    }
    assert rows["DA_RollingForDays"] == {"id": "DA_RollingForDays", "tier": "B", "name": "Rolling For Days",
                                         "rarity": "Silver"}
    # Not in the English lookup: all from the French one, but its text stays French.
    assert rows["DA_NotInTheGame"] == {"id": "DA_NotInTheGame", "tier": "D", "name": "Not Yet There",
                                       "rarity": "Gold", "local_name": "Pas encore là",
                                       "local_description": "Gagnez 3 PO. Une fois."}
    # The lookups only add details: without them, the tiers still come; in English, no second lookup.
    calls.clear()
    with metatft_client(calls, lookup=503) as client:
        bare = fetch_tier_list(client, now=NOW, language="en_us")
    assert [row["tier"] for row in bare["augments"]] == [row["tier"] for row in data["augments"]]
    assert "rarity" not in bare["augments"][0] and len(calls) == 2
    with metatft_client(calls, tiers=500) as client, pytest.raises(httpx.HTTPStatusError):
        fetch_tier_list(client)


def test_refresh_keeps_the_last_good_copy(tmp_path):
    path = tmp_path / "augment_stats.json"
    calls: list[str] = []
    with metatft_client(calls, tiers=500) as client:
        assert not refresh_augment_tiers(path, client)  # a failure, nothing saved yet: no file, no error
    assert not path.exists()
    with metatft_client(calls) as client:
        assert refresh_augment_tiers(path, client)
    saved = load_augment_stats(path)
    assert len(saved["augments"]) == 7
    with metatft_client(calls, tier_list={"content": {}}) as client:
        assert not refresh_augment_tiers(path, client)  # MetaTFT changed its answer: keep the saved list
    assert load_augment_stats(path) == saved
    calls.clear()
    with metatft_client(calls) as client:  # read a moment ago: not read again at start
        assert not refresh_augment_tiers(path, client, max_age=timedelta(hours=12))
    assert calls == []
    saved["fetched_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    save_augment_stats(path, saved)
    with metatft_client(calls) as client:
        assert refresh_augment_tiers(path, client, max_age=timedelta(hours=12))
    assert calls[0] == TIER_LIST_URL


def test_tiers_from_the_tier_list(gamedata):
    with metatft_client([]) as client:
        source = fetch_tier_list(client, now=NOW, language="fr_fr")
    entries = guide_entries(augment_guide(with_augments(gamedata)))
    table = augment_tier_list(source, entries)
    names = {t: [a["name"] for a in group] for t, group in table["tiers"].items()}
    # In a tier: silver, gold, prismatic, then by name.
    assert names == {"S": ["Hedge Fund"], "A": ["Silver Spoon", "K/DA Circlet", "K/DA Crown"],
                     "B": ["Rolling For Days"], "C": [], "D": ["Not Yet There", "Cheat Code"]}
    assert table["kind"] == "tier list" and table["few"] == [] and table["rated"] == 7
    hedge = table["tiers"]["S"][0]
    assert hedge["rarity"] == "Silver" and hedge["tags"] == ["econ"] and hedge["avg_placement"] is None
    assert hedge["local_name"] == "Spéculation" and hedge["search"].endswith(" econ")
    assert len(table["unseen"]) == len(AUGMENTS) + 1 - 6  # the game data's augments MetaTFT does not rate
    newcomer = table["tiers"]["D"][0]  # not in Data Dragon yet: its French name comes from MetaTFT
    assert newcomer["local_name"] == "Pas encore là" and "pas encore la" in newcomer["search"]
    assert newcomer["local_description"] == "Gagnez 3 PO. Une fois." and newcomer["description"] is None
    # MetaTFT's details name all augments but one: its name then comes from its id.
    nameless = augment_tier_list({"augments": [{"id": "DA_19_HundredPercentChanceOfSlay", "tier": "B"}]}, entries)
    assert nameless["tiers"]["B"][0]["name"] == "Hundred Percent Chance Of Slay"
    assert table["stages"] == ["2-1", "3-2", "4-2"]
    # At 3-2: only what the game offers then; an augment without stages stays everywhere.
    at_32 = augment_tier_list(source, entries, stage="3-2")
    kept = [a["name"] for group in at_32["tiers"].values() for a in group]
    assert kept == ["Silver Spoon", "K/DA Circlet", "Rolling For Days", "Not Yet There"]
    assert len(at_32["unseen"]) == len(table["unseen"])  # offered at another stage is not "unrated"


def text(response) -> str:
    assert response.status_code == 200, response.text
    return html.unescape(response.text)


def section(page: str, anchor: str) -> str:
    start = page.index(f'id="{anchor}"')
    return page[start: page.index("</section>", start)]


def test_page_with_metatft(gamedata, tmp_path):
    settings = Settings(data_dir=tmp_path)
    stats = build_stats(synthetic_boards(60), gamedata, patches=["16.24"])
    stats["augments"] = []
    save_stats(stats, settings.stats_path)
    with_augments(gamedata).save(settings.gamedata_path)
    with metatft_client([]) as client:
        assert refresh_augment_tiers(settings.augment_stats_path, client, language="fr_fr")
    client = TestClient(create_app(settings))
    page = text(client.get("/augments"))
    words = " ".join(page.split())
    assert "in MetaTFT's augment tier list" in words and "Tier list kept by <b>MetaTFT's esports team</b>" in words
    assert "Where the tiers come from" in page and "Tier list on MetaTFT" in page
    best = section(page, "tier-S")
    assert "The best augments" in best and "<b>Spéculation</b><small>Hedge Fund</small>" in best
    assert 'class="aug-icon rar-silver"' in best and "Offered at 2-1" in best and "Econ" in best
    assert "aug-tile-place" not in best  # a tier list gives no average place
    assert "Not in MetaTFT's tier list" in section(page, "no-numbers")
    at_42 = text(client.get("/augments", params={"stage": "4-2"}))
    assert "Cheat Code" in section(at_42, "tier-D") and 'id="tier-S"' not in at_42
    sheet = text(client.get("/comp/k-da-ahri"))
    chip = sheet[sheet.index('href="/augments#aug-DA_19_KDACrown"'):]
    assert 'class="tier-badge tier-A"' in chip[: chip.index("</a>")]

    # A tier list read for another set is not this set's: the page waits for the next one.
    saved = json.loads(settings.augment_stats_path.read_text(encoding="utf-8"))
    saved["set"] = "TFTSet20"
    settings.augment_stats_path.write_text(json.dumps(saved), encoding="utf-8")
    page = text(client.get("/augments"))
    assert 'id="tier-S"' not in page and "AutoTFT could not read it yet" in page


def test_read_at_start(gamedata, tmp_path, monkeypatch):
    from autotft.cli import refresh_augments_at_start

    settings = Settings(data_dir=tmp_path, game_locale="en_us")
    with_augments(gamedata).save(settings.gamedata_path)
    calls: list[str] = []
    monkeypatch.setattr("autotft.meta.metatft.httpx.Client", lambda **_: metatft_client(calls))
    refresh_augments_at_start(settings)
    assert load_augment_stats(settings.augment_stats_path)["source"] == "MetaTFT"
    calls.clear()
    refresh_augments_at_start(settings)  # read a moment ago
    assert calls == []
