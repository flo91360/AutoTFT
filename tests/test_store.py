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


def test_finishes_and_field_survey():
    matches = synthetic_matches(3)
    with Store(":memory:") as store:
        for match in matches:
            store.add_match(match, "europe")
        rows = store.conn.execute("SELECT placement, last_round, gold_left, level, game_length FROM finishes").fetchall()
        assert len(rows) == 24 and all(r[1] is not None and r[2] is not None and r[3] for r in rows)
        # Games stored before the table existed are filled from their raw payloads.
        store.conn.execute("DELETE FROM finishes WHERE match_id = ?", (matches[0]["metadata"]["match_id"],))
        assert store.backfill_finishes() == 1 and store.backfill_finishes() == 0
        survey = store.field_survey()
        assert survey["participant"]["placement"] == 3 and survey["info"]["participants"] == 3
        assert "character_id" in survey["unit"]


def test_prune_raw_keeps_recent_patches_and_my_games():
    matches = synthetic_matches(4)
    with Store(":memory:") as store:
        for match in matches:
            store.add_match(match, "europe")
        ids = [m["metadata"]["match_id"] for m in matches]
        store.conn.execute("UPDATE matches SET patch = '16.22' WHERE match_id IN (?, ?)", ids[:2])
        store.conn.execute("DELETE FROM finishes WHERE match_id = ?", (ids[0],))
        boards = store.summary()["boards"]
        set_number = matches[0]["info"]["tft_set_number"]
        current = {p for p, _ in store.patch_counts(set_number)} - {"16.22"}
        assert store.prune_raw(set_number, current, keep_ids={ids[1]}) == 1
        left = {r[0] for r in store.conn.execute("SELECT match_id FROM raw_matches")}
        assert left == set(ids[1:])
        assert store.summary()["boards"] == boards  # the boards stay
        assert store.conn.execute("SELECT COUNT(*) FROM finishes WHERE match_id = ?", (ids[0],)).fetchone()[0] == 8


def test_dated_ranks_and_region_filter(monkeypatch):
    from autotft.store import db

    matches = synthetic_matches(2)
    set_number = matches[0]["info"]["tft_set_number"]
    with Store(":memory:") as store:
        for match in matches:
            store.add_match(match, "europe")
        puuid = matches[0]["info"]["participants"][0]["puuid"]
        played = matches[0]["info"]["game_datetime"] // 1000
        monkeypatch.setattr(db.time, "time", lambda: played - 3600)  # read an hour before the game
        store.upsert_players("euw1", [{"puuid": puuid, "tier": "GOLD"}])
        monkeypatch.setattr(db.time, "time", lambda: played + 86400 * 20)  # promoted weeks later
        store.upsert_players("euw1", [{"puuid": puuid, "tier": "DIAMOND"}])
        store.upsert_players("euw1", [{"puuid": puuid, "tier": "DIAMOND"}])  # unchanged: no new snapshot
        assert store.conn.execute("SELECT COUNT(*) FROM player_ranks").fetchone()[0] == 2
        tiers = dict(t for t in store.player_tiers(set_number) if t[0] == matches[0]["metadata"]["match_id"])
        assert tiers[matches[0]["metadata"]["match_id"]] == "GOLD"  # the rank when the game was played
        assert store.match_regions([matches[1]["metadata"]["match_id"]]) == {matches[1]["metadata"]["match_id"]: "europe"}


def test_abnormal_boards():
    from autotft.meta.boards import Board, Unit, is_abnormal

    afk = Board("m", "p", 8, 3, "16.24", (), (Unit("A", 1, ()),), ())
    real = Board("m", "q", 8, 6, "16.24", (), (Unit("A", 1, ()), Unit("B", 1, ()), Unit("C", 1, ())), ())
    assert is_abnormal(afk) and not is_abnormal(real)


def test_stats_read_the_players_region_once_it_has_enough(gamedata, monkeypatch):
    from autotft import cli
    from autotft.config import Settings

    europe = synthetic_matches(4, prefix="EUW1_")
    asia = synthetic_matches(4, seed=9, prefix="KR_")
    with Store(":memory:") as store:
        for m in europe:
            store.add_match(m, "europe")
        for m in asia:
            store.add_match(m, "asia")
        boards = list(store.iter_boards(europe[0]["info"]["tft_set_number"]))
        settings = Settings(my_platform="euw1")
        regions = {"europe": 4, "asia": 4}
        kept, scope = cli.clean_boards(settings, store, boards, gamedata, regions)
        assert scope is None and len(kept) == len(boards)  # too few European games yet
        monkeypatch.setattr(cli, "MIN_REGION_MATCHES", 3)
        kept, scope = cli.clean_boards(settings, store, boards, gamedata, regions)
        assert scope == "europe" and {b.match_id[:4] for b in kept} == {"EUW1"}
        settings.stats_region = "all"
        assert cli.clean_boards(settings, store, boards, gamedata, regions)[1] is None
