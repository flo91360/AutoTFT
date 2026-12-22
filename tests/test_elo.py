import json

import pytest

from autotft.cli import main
from autotft.meta.elo import at_or_above, band_label, default_band, elo_bands, in_band, lobby_tiers
from autotft.store.db import Store

from conftest import synthetic_matches


def test_lobby_tier_is_the_middle_known_rank():
    rows = [
        ("m1", "MASTER"), ("m1", "DIAMOND"), ("m1", "DIAMOND"),
        ("m2", "MASTER"), ("m2", "DIAMOND"),  # two in the middle: the lower rank
        ("m3", "gold"),
        ("m4", None), ("m4", "UNRANKED"),  # nothing known
    ]
    assert lobby_tiers(rows) == {"m1": "DIAMOND", "m2": "DIAMOND", "m3": "GOLD"}


def test_band_membership():
    assert band_label("CHALLENGER") == "Challenger" and band_label("master") == "Master+"
    assert at_or_above("MASTER", "DIAMOND") and not at_or_above("GOLD", "DIAMOND") and not at_or_above(None, "GOLD")
    assert in_band(None, "GOLD", widest="GOLD")  # the widest band keeps every game
    assert not in_band(None, "DIAMOND", widest="GOLD")


def test_bands_from_challenger_down():
    lobbies = {f"d{i}": "DIAMOND" for i in range(5)} | {f"m{i}": "MASTER" for i in range(3)} | {f"g{i}": "GOLD" for i in range(4)}
    bands = elo_bands(lobbies, set(lobbies) | {"unknown"}, "GOLD", min_matches=4)
    by_tier = {b["tier"]: b for b in bands}
    assert list(by_tier) == ["CHALLENGER", "GRANDMASTER", "MASTER", "DIAMOND", "EMERALD", "PLATINUM", "GOLD"]
    assert by_tier["CHALLENGER"] == {
        "tier": "CHALLENGER", "label": "Challenger", "matches": 0, "available": False, "note": "no games yet"
    }
    assert by_tier["MASTER"]["matches"] == 3 and by_tier["MASTER"]["note"] == "too few games"
    assert by_tier["DIAMOND"]["matches"] == 8 and by_tier["DIAMOND"]["available"]
    # No Emerald or Platinum game: those bands would repeat Diamond+.
    assert by_tier["EMERALD"]["note"] == by_tier["PLATINUM"]["note"] == "same games as Diamond+"
    assert not by_tier["PLATINUM"]["available"]
    assert by_tier["GOLD"]["matches"] == 13 and by_tier["GOLD"]["available"]  # every game, the unknown one too
    assert default_band(bands) == "DIAMOND"


def test_default_band_falls_back():
    # Diamond+ has the same games as Master+: show Master+.
    lobbies = {f"m{i}": "MASTER" for i in range(5)} | {f"g{i}": "GOLD" for i in range(5)}
    assert default_band(elo_bands(lobbies, set(lobbies), "GOLD", min_matches=4)) == "MASTER"
    # Diamond+ has too few games: the widest band.
    lobbies = {f"d{i}": "DIAMOND" for i in range(2)} | {f"p{i}": "PLATINUM" for i in range(5)}
    bands = elo_bands(lobbies, set(lobbies), "GOLD", min_matches=4)
    assert [b["tier"] for b in bands if b["available"]] == ["PLATINUM"]
    assert default_band(bands) == "PLATINUM"
    # Too few games everywhere: still show them all.
    bands = elo_bands({"d": "DIAMOND", "g": "GOLD"}, {"d", "g"}, "GOLD", min_matches=5)
    assert [b["tier"] for b in bands if b["available"]] == ["GOLD"] and default_band(bands) == "GOLD"
    assert default_band(elo_bands({}, set(), "GOLD")) is None


def test_player_tiers_of_kept_games():
    matches = synthetic_matches(3)
    with Store(":memory:") as store:
        for match in matches:
            store.add_match(match, "europe", set_number=19)
        store.upsert_players("euw1", [{"puuid": "puuid-0-0", "tier": "MASTER"}, {"puuid": "puuid-1-3", "tier": "GOLD"}])
        rows = sorted(store.player_tiers(19))
        assert rows == [("EUW1_1000", "MASTER"), ("EUW1_1001", "GOLD")]
        assert list(store.player_tiers(19, patches=[])) == []


@pytest.fixture
def data_dir(tmp_path, monkeypatch, gamedata):
    monkeypatch.chdir(tmp_path)
    for name in ("RIOT_API_KEY", "AUTOTFT_DATA_DIR", "AUTOTFT_PLATFORMS", "AUTOTFT_MIN_TIER"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr("autotft.meta.elo.MIN_BAND_MATCHES", 30)
    monkeypatch.setattr("autotft.cli.MIN_COACH_GAMES", 60)
    data = tmp_path / "data"
    gamedata.save(data / "gamedata.json")
    return data


def test_stats_for_each_elo_band(data_dir):
    high = synthetic_matches(60)
    low = synthetic_matches(60, seed=8, prefix="EUW1_G")
    for match in low:  # other players
        for participant in match["info"]["participants"]:
            participant["puuid"] = "g-" + participant["puuid"]
        match["metadata"]["participants"] = [p["puuid"] for p in match["info"]["participants"]]
    with Store(data_dir / "autotft.sqlite") as store:
        for match in high + low:
            store.add_match(match, "europe", set_number=19)
        # The player each game was collected from: Diamond for the first 60, Gold for the others.
        for games, tier in ((high, "DIAMOND"), (low, "GOLD")):
            store.upsert_players("euw1", [{"puuid": m["info"]["participants"][0]["puuid"], "tier": tier} for m in games])
    (data_dir / "stats-emerald.json").write_text("{}", encoding="utf-8")  # a band of an older update

    assert main(["--data-dir", str(data_dir), "stats"]) == 0
    default = json.loads((data_dir / "stats.json").read_text(encoding="utf-8"))
    gold = json.loads((data_dir / "stats-gold.json").read_text(encoding="utf-8"))
    assert sorted(p.name for p in data_dir.glob("stats*.json")) == ["stats-gold.json", "stats.json"]

    assert default["elo"]["tier"] == default["elo"]["default"] == "DIAMOND" and default["elo"]["label"] == "Diamond+"
    assert default["matches"] == 60 and default["sources"]["min_tier"] == "DIAMOND"
    assert gold["elo"]["tier"] == "GOLD" and gold["matches"] == 120 and gold["sources"]["min_tier"] == "GOLD"
    assert gold["elo"]["bands"] == default["elo"]["bands"]
    assert default["heroes"] == gold["heroes"] == []  # no hero augment in the test set
    assert [b["tier"] for b in default["elo"]["bands"] if b["available"]] == ["DIAMOND", "GOLD"]
    # The coach always compares with the Diamond+ games.
    assert default["coach_baseline"]["1"]["boards"] == gold["coach_baseline"]["1"]["boards"] == 60
    assert default["coach_ref"] == gold["coach_ref"] == "Diamond+"
    # The same early boards, each band's comps behind them.
    assert [b["size"] for b in gold["early"]["boards"]] == [b["size"] for b in default["early"]["boards"]]
    shown = {c["id"] for c in gold["comps"]}
    leads = [c["id"] for g in gold["early"]["boards"] for b in g["cheap"] + g["with_three"] for c in b["leads_to"]]
    assert all(c in shown for c in leads)
