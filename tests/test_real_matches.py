"""Three real ranked Set 19 games (TFT Unreal), anonymised: no puuid, Riot ID, companion or
match id of a real player. Synthetic matches follow the format AutoTFT expects; these follow
the one Riot sends, so a change in how AutoTFT reads it shows up here, in CI."""

import json
from pathlib import Path

import pytest

from autotft.gamesheet import game_sheet
from autotft.meta.boards import patch_from_version
from autotft.meta.stats import build_stats
from autotft.store import Store

DATA = Path(__file__).parent / "data" / "set19_matches.json"


@pytest.fixture(scope="module")
def matches() -> list[dict]:
    return json.loads(DATA.read_text(encoding="utf-8"))


def test_the_sample_is_anonymised(matches):
    text = DATA.read_text(encoding="utf-8")
    for match in matches:
        assert match["metadata"]["match_id"].startswith("EUW1_10000000")
        for player in match["info"]["participants"]:
            assert player["puuid"].startswith("anon-puuid-") and player["riotIdTagline"] == "ANON"
            assert player["companion"]["item_ID"] == 0
    assert "RGAPI" not in text


def test_riot_payload_shape(matches):
    for match in matches:
        info = match["info"]
        assert info["tft_set_number"] == 19 and info["queue_id"] == 1100 and info["tft_set_core_name"] == "TFTSet19"
        assert info["game_version"].startswith("TFT Unreal Version")  # no patch number in it any more
        assert patch_from_version(info["game_version"]) == "unknown"
        assert sorted(p["placement"] for p in info["participants"]) == list(range(1, 9))
        for player in info["participants"]:
            for unit in player["units"]:
                assert unit["character_id"].startswith(("DA_", "TFT")) and unit["tier"] in (1, 2, 3, 4)
                assert isinstance(unit["itemNames"], list)
            for trait in player["traits"]:
                assert {"name", "num_units", "style", "tier_current", "tier_total"} <= trait.keys()


def test_real_games_go_through_the_whole_pipeline(matches, tmp_path):
    with Store(tmp_path / "autotft.sqlite") as store:
        assert all(store.add_match(m, "europe", set_number=19) for m in matches)
        assert store.summary()["boards"] == 24
        boards = list(store.iter_boards(19))
    assert {b.placement for b in boards} == set(range(1, 9))
    assert all(b.units and b.level >= 1 for b in boards)
    winner = min(boards, key=lambda b: (b.placement, b.match_id))
    assert any(u.items for u in winner.units) and any(t.tier_current for t in winner.traits)
    assert all(not b.augments for b in boards)  # Set 19 match data lists no augments

    stats = build_stats(boards, None, patches=sorted({b.patch for b in boards}))
    assert stats["matches"] == 3 and stats["boards"] == 24

    match = matches[0]
    me = match["metadata"]["participants"][0]
    sheet = game_sheet(match, me, stats, None)
    assert sheet["match_id"] == match["metadata"]["match_id"]
    assert len(sheet["lobby"]) == 8 and 1 <= sheet["placement"] <= 8
    assert sheet["damage"] in (0, None) or isinstance(sheet["damage"], int)
