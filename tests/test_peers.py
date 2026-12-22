"""The coach checked on real Diamond+ players: a tip most of them would get is no tip.

``data/diamond_players.json`` holds the final boards of 105 players, as numbers only.
"""

import json
from pathlib import Path

import pytest

from autotft import peers
from autotft.coach import HABITS, TIP_ORDER, coach_strengths, coach_tips, read_habit
from autotft.meta.boards import Board
from autotft.peers import MIN_PEERS, PEER_GAMES, RARE, peer_profile, regular_players, tip_shares


@pytest.fixture(scope="module")
def recorded():
    data = json.loads((Path(__file__).parent / "data" / "diamond_players.json").read_text(encoding="utf-8"))
    names = data["fields"][2:]

    def row(values):
        place, comp, *numbers = values
        return {"placement": place, "place": place, "comp": data["comps"][comp] if comp >= 0 else None, "metrics": dict(zip(names, numbers))}

    return [[row(values) for values in games] for games in data["players"]], data["base"], data["comps"]


def test_no_tip_is_common_among_real_diamond_players(recorded):
    players, base, comps = recorded
    assert len(players) == 105 and min(map(len, players)) >= PEER_GAMES
    profile = peer_profile(players, base, comps)
    assert profile["too_common"] == []
    measured = tip_shares(players, {**base, "players": profile}, comps)
    built_in = tip_shares(players, base, comps)  # the cuts of the code, before enough players are known
    assert set(measured) | set(built_in) <= set(TIP_ORDER)
    assert measured and max(measured.values()) < RARE and max(built_in.values()) < RARE
    # Players without any of the bad habits are the rule.
    clean = sum(not coach_tips(games, {**base, "players": profile}) for games in players)
    assert clean / len(players) > 0.6


def test_a_player_far_from_the_others_gets_the_tip(recorded):
    players, base, comps = recorded
    base = {**base, "players": peer_profile(players, base, comps)}
    games = [
        {**g, "metrics": {**g["metrics"], "items": g["metrics"]["items"] - 3, "gold_left": g["metrics"]["gold_left"] + 25}}
        for g in players[0]
    ]
    before = {t["key"] for t in coach_tips(players[0], base)}
    tips = coach_tips(games, base)
    assert before.isdisjoint({"items", "gold_left"}) and {"items", "gold_left"} <= {t["key"] for t in tips}
    # The habit most linked with the place comes first, and a strength is never a tip.
    assert tips[0]["key"] == "gold_left"
    strengths = coach_strengths(games, base)
    assert strengths and "You spend your gold before going out." not in strengths


def test_a_tip_most_players_would_get_is_silenced(recorded, monkeypatch):
    players, base, comps = recorded
    # A rule gone wrong: any number a hair worse than the average earns a tip, sure or not.
    monkeypatch.setattr(peers, "_cut", lambda values, worse: 0.0)
    monkeypatch.setattr("autotft.coach._margin", lambda values: 0.0)
    profile = peer_profile(players, base, comps)
    assert {"items", "level", "big_twostars"} <= set(profile["too_common"])
    shares = tip_shares(players, {**base, "players": profile}, comps)
    assert all(share < RARE for share in shares.values())


def test_cuts_leave_fewer_than_one_player_in_ten(recorded):
    players, base, comps = recorded
    cuts = peer_profile(players, base, comps)["cuts"]
    for habit in HABITS:
        gaps = [r.gap for games in players if (r := read_habit(games, base, habit)) is not None]
        beyond = sum(gap * habit.worse > cuts[habit.key] * habit.worse + 1e-6 for gap in gaps)
        assert beyond / len(gaps) < RARE, habit.key


def test_too_few_players_leave_the_built_in_cuts(recorded):
    players, base, comps = recorded
    assert peer_profile(players[: MIN_PEERS - 1], base, comps) == {}
    assert peer_profile([games[: PEER_GAMES - 1] for games in players], base, comps) == {}


def test_regular_players_have_enough_games():
    def boards(puuid, n):
        return [Board(match_id=f"m{i}", patch="", placement=1, level=8, units=(), traits=(), augments=(), puuid=puuid) for i in range(n)]

    seen = boards("often", PEER_GAMES) + boards("once", 1) + boards("", PEER_GAMES)
    assert regular_players(seen) == {"often"}
    assert regular_players(seen, {"m0", "m1"}) == set()
