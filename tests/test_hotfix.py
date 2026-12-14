import random
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from autotft.config import Settings
from autotft.meta.boards import Board, Unit
from autotft.meta.hotfix import detect_hotfix
from autotft.store.db import Store, published_version
from autotft.web.app import create_app

DAY_MS = 24 * 3600 * 1000
T0 = int(datetime(2026, 12, 7, tzinfo=timezone.utc).timestamp() * 1000)
CHAMPS = [f"TFT19_C{i}" for i in range(12)]
NERFED = CHAMPS[:4]


def lobby(rng: random.Random, match_id: str, at_ms: int, nerfed: bool) -> list[Board]:
    """8 boards of 4 random champions. After the hotfix, boards with a nerfed champion place worse."""
    boards = []
    for _ in range(8):
        units = rng.sample(CHAMPS, 4)
        weak = nerfed and any(u in NERFED for u in units)
        boards.append((rng.random() + (1.5 if weak else 0), units))
    boards.sort(key=lambda b: b[0])
    return [
        Board(match_id, f"p{i}", i + 1, 8, "Set 19", (), tuple(Unit(u, 2) for u in units), (), at_ms)
        for i, (_, units) in enumerate(boards)
    ]


def boards_over(days: int, per_day: int, hotfix_day: int | None, seed: int = 3) -> list[Board]:
    rng = random.Random(seed)
    out = []
    for day in range(days):
        for n in range(per_day):
            at = T0 + day * DAY_MS + n * 60_000
            out.extend(lobby(rng, f"M{day}_{n}", at, hotfix_day is not None and day >= hotfix_day))
    return out


def test_a_sudden_break_points_to_the_hotfix_day():
    hint = detect_hotfix(boards_over(6, 80, hotfix_day=3), None)
    assert hint is not None
    assert hint["at_ms"] == T0 + 3 * DAY_MS and hint["at"].startswith("2026-12-10")
    assert {u["id"] for u in hint["units"]} & set(NERFED)
    nerfed = next(u for u in hint["units"] if u["id"] in NERFED)
    assert nerfed["avg_after"] > nerfed["avg_before"]


def test_no_hint_without_a_break_or_with_too_few_games():
    assert detect_hotfix(boards_over(6, 80, hotfix_day=None), None) is None
    assert detect_hotfix(boards_over(6, 20, hotfix_day=3), None) is None  # under 150 games a side
    # Only the games of the current patch count: a start after the break hides it.
    assert detect_hotfix(boards_over(6, 80, hotfix_day=3), None, patch_start_ms=T0 + 3 * DAY_MS) is None


def test_a_new_published_version_starts_a_patch_even_with_the_same_content(tmp_path):
    assert published_version("cdragon:latest+ddragon:16.24.1") == "16.24.1"
    assert published_version("cdragon:latest") is None
    with Store(tmp_path / "db.sqlite") as store:
        store.record_game_data(19, "aaa", source="ddragon:16.24.1", now_ms=T0)
        _, new = store.record_game_data(19, "aaa", source="ddragon:16.24.1", now_ms=T0 + 1)
        assert not new
        _, new = store.record_game_data(19, "aaa", source="cdragon:latest", now_ms=T0 + 2)
        assert not new  # no version to compare: nothing new
        patch, new = store.record_game_data(19, "aaa", source="ddragon:16.24.2", now_ms=T0 + DAY_MS)
        assert new and patch.start_ms == T0 + DAY_MS


def test_hotfix_starts_a_patch_and_keeps_the_version(tmp_path):
    with Store(tmp_path / "db.sqlite") as store:
        assert store.start_hotfix(19, at_ms=T0) is None  # no patch known yet
        store.record_game_data(19, "aaa", source="ddragon:16.24.1", version_label="19.1", now_ms=T0)
        assert store.start_hotfix(19, at_ms=0) is None  # not after the current start
        patch = store.start_hotfix(19, at_ms=T0 + 3 * DAY_MS, detected=True)
        assert patch.label == "19.1 · hotfix 2026-12-10" and patch.source == "hotfix:detected ddragon:16.24.1"
        assert store.current_patch(19) == patch
        # The next game data check sees the same content and version: no other patch.
        same, new = store.record_game_data(19, "aaa", source="ddragon:16.24.1", now_ms=T0 + 4 * DAY_MS)
        assert not new and same.label == patch.label
        second = store.start_hotfix(19, at_ms=T0 + 3 * DAY_MS + 3600_000)
        assert second.label == "19.1 · hotfix 2026-12-10 (2)"


def test_hotfix_button(tmp_path, gamedata):
    settings = Settings(data_dir=tmp_path)
    client = TestClient(create_app(settings))
    assert client.post("/api/hotfix").status_code == 409  # no game data yet
    gamedata.save(settings.gamedata_path)
    with Store(settings.db_path) as store:
        store.record_game_data(gamedata.set_number, "aaa", source="ddragon:16.24.1", now_ms=T0)
    response = client.post("/api/hotfix")
    assert response.status_code == 200 and "hotfix" in response.json()["patch"]
    assert client.post("/api/hotfix", data={"at_ms": "5"}).status_code == 409
    assert client.post("/api/hotfix", headers={"origin": "https://evil.example"}).status_code == 403
