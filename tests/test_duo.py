"""Which comps do well together: only the pairs that hold, not the lucky ones."""

import random

import pytest

from autotft.meta import duo
from autotft.meta.boards import Board

COMPS = [{"id": f"comp-{i}", "name": f"Comp {i}", "tier": "B"} for i in range(20)]


@pytest.fixture(autouse=True)
def comp_in_the_player_id(monkeypatch):
    by_id = {c["id"]: c for c in COMPS}
    monkeypatch.setattr(duo, "match_comp", lambda board, comps, gamedata: by_id.get(board.puuid.split("/")[0]))


def games(n: int, strength=lambda a, b: 0.0, seed: int = 1) -> tuple[list[Board], dict]:
    """``n`` games of four teams on random comps, ranked by the strength of each team plus luck."""
    rng = random.Random(seed)
    boards, teams = [], {}
    for g in range(n):
        pairs = [(rng.choice(COMPS)["id"], rng.choice(COMPS)["id"]) for _ in range(4)]
        order = sorted(range(4), key=lambda t: rng.gauss(0, 1) - strength(*pairs[t]))
        for place, team in enumerate(order, 1):
            for player, comp_id in enumerate(pairs[team]):
                board = Board(f"M{g}", f"{comp_id}/{team}{player}", 2 * place - 1 + player, 8, "19.2b", (), (), ())
                boards.append(board)
                teams[(board.match_id, board.puuid)] = team
    return boards, teams


def listed(boards, teams) -> dict[str, list[str]]:
    stats = duo.duo_stats(boards, COMPS, None, teams)
    return {comp_id: [p["id"] for p in entry["partners"]] for comp_id, entry in stats["comps"].items() if entry["partners"]}


def test_a_lucky_pair_is_not_a_good_pair():
    boards, teams = games(700)
    plain = {}
    for (match_id, puuid), team in teams.items():
        plain.setdefault((match_id, team), []).append(puuid.split("/")[0])
    assert len(plain) == 2800
    assert listed(boards, teams) == {}  # every comp is worth the same: what stands out is luck


def test_a_strong_comp_makes_a_strong_team():
    boards, teams = games(700, lambda a, b: 1.2 * ((a == "comp-3") + (b == "comp-3")))
    found = listed(boards, teams)
    assert "comp-3" in found and set(found) - {"comp-3"} and all(p == ["comp-3"] for c, p in found.items() if c != "comp-3")
    entry = duo.duo_stats(boards, COMPS, None, teams)["comps"]["comp-3"]
    assert entry["team_avg"] < 2.1 and entry["top2_rate"] > 0.6
    for partner in entry["partners"]:
        assert partner["games"] >= duo.MIN_PAIR_GAMES and partner["team_avg"] + partner["margin"] < 2.6
        assert set(partner) == {"id", "name", "tier", "games", "team_avg", "margin"}


def test_two_comps_that_only_work_together():
    together = {"comp-1", "comp-2"}
    boards, teams = games(1500, lambda a, b: 2.5 if {a, b} == together else 0.0)
    found = listed(boards, teams)
    assert found.get("comp-1") == ["comp-2"] and found.get("comp-2") == ["comp-1"]


def test_teams_count_once_and_off_meta_boards_still_place():
    boards, teams = games(1)
    boards[0] = Board("M0", "none/00", boards[0].placement, 8, "19.2b", (), (), ())
    teams[("M0", "none/00")] = teams.pop(("M0", next(b for b in games(1)[0]).puuid))
    stats = duo.duo_stats(boards, COMPS, None, teams)
    assert stats["teams"] == 3  # the team with an off-meta board is no pair
    assert sum(entry["games"] for entry in stats["comps"].values()) == 7
