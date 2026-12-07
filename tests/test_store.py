from autotft.meta.boards import patch_from_version, patch_sort_key
from autotft.store.db import Store

from conftest import make_match, synthetic_matches


def test_patch_parsing():
    assert patch_from_version("Version 16.24.712.3453 (Dec 01 2026/12:00:00) [PUBLIC]") == "16.24"
    assert patch_from_version("") == "unknown"
    assert sorted(["16.9", "16.24", "15.3"], key=patch_sort_key) == ["15.3", "16.9", "16.24"]


def test_add_and_read_boards(tmp_path):
    matches = synthetic_matches(4)
    with Store(tmp_path / "db.sqlite") as store:
        for match in matches:
            assert store.add_match(match, "europe", set_number=19)
        assert store.patch_counts(19) == [("16.24", 4)]
        boards = list(store.iter_boards(19))
        assert len(boards) == 32
        board = boards[0]
        assert board.patch == "16.24" and len(board.augments) == 3
        assert board.units and board.traits
        assert sorted(b.placement for b in boards if b.match_id == board.match_id) == list(range(1, 9))
        assert list(store.iter_boards(19, patches=[])) == []
        assert list(store.iter_boards(19, patches=["15.1"])) == []


def test_other_queues_are_marked_but_not_kept():
    match = synthetic_matches(1)[0]
    double_up = make_match("EUW1_77", match["info"]["participants"], queue_id=1160)
    with Store(":memory:") as store:
        assert not store.add_match(double_up, "europe", set_number=19)
        assert store.has_match("EUW1_77")
        assert store.summary() == {"matches_seen": 1, "matches_kept": 0, "boards": 0, "players": 0}


def test_players_upsert():
    with Store(":memory:") as store:
        store.upsert_players("euw1", [{"puuid": "a", "tier": "MASTER", "leaguePoints": 10}, {"tier": "X"}])
        store.upsert_players("euw1", [{"puuid": "a", "tier": "GRANDMASTER", "leaguePoints": 400}])
        assert store.summary()["players"] == 1
