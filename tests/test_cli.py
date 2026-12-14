import pytest

from autotft.cli import main
from autotft.store.db import Store

from conftest import synthetic_matches


@pytest.fixture
def data_dir(tmp_path, monkeypatch, gamedata):
    # Run away from any developer .env and environment settings.
    monkeypatch.chdir(tmp_path)
    for name in ("RIOT_API_KEY", "AUTOTFT_DATA_DIR", "AUTOTFT_PLATFORMS", "AUTOTFT_MIN_TIER"):
        monkeypatch.delenv(name, raising=False)
    data = tmp_path / "data"
    gamedata.save(data / "gamedata.json")
    return data


def run(data_dir, *args: str) -> int:
    return main(["--data-dir", str(data_dir), *args])


def test_stats_and_tierlist(data_dir, capsys):
    with Store(data_dir / "autotft.sqlite") as store:
        for match in synthetic_matches(60):
            store.add_match(match, "europe", set_number=19)
    assert run(data_dir, "stats") == 0
    assert (data_dir / "stats.json").is_file()
    capsys.readouterr()
    assert run(data_dir, "tierlist") == 0
    out = capsys.readouterr().out
    assert "Pentakill Karthus" in out and "planner: 02" in out
    assert out.index("Pentakill Karthus") < out.index("Sniper Kai'Sa")


def test_commands_without_data(data_dir, capsys):
    assert run(data_dir, "stats") == 1
    assert run(data_dir, "tierlist") == 1
    assert "autotft update" in capsys.readouterr().out


def test_planner_code(data_dir, capsys):
    assert run(data_dir, "planner-code", "Karthus", "kai'sa", "TFT19_Ahri") == 0
    code = capsys.readouterr().out.strip()
    assert code == "02" + "006005001" + "000" * 7 + "TFTSet19"
    assert run(data_dir, "planner-code", "--decode", code) == 0
    assert "Kai'Sa" in capsys.readouterr().out
    assert run(data_dir, "planner-code", "Teemo") == 1


def test_stats_are_kept_without_new_games(data_dir, caplog):
    with Store(data_dir / "autotft.sqlite") as store:
        for match in synthetic_matches(60):
            store.add_match(match, "europe", set_number=19)
    assert run(data_dir, "stats") == 0
    first = (data_dir / "stats.json").read_text()
    caplog.clear()
    with caplog.at_level("INFO", logger="autotft"):
        assert run(data_dir, "stats") == 0
    assert "kept as they are" in caplog.text
    assert (data_dir / "stats.json").read_text() == first
    with Store(data_dir / "autotft.sqlite") as store:  # a new game: computed again
        store.add_match(synthetic_matches(61, prefix="NA1_")[-1], "americas", set_number=19)
    caplog.clear()
    with caplog.at_level("INFO", logger="autotft"):
        assert run(data_dir, "stats") == 0
    assert "kept as they are" not in caplog.text and "Stats," in caplog.text


def test_traits_read_from_games_are_kept_for_the_patch(data_dir, gamedata, caplog):
    from dataclasses import replace

    replace(gamedata, source="ddragon:16.24.1").save(data_dir / "gamedata.json")
    with Store(data_dir / "autotft.sqlite") as store:
        store.record_game_data(19, "aaa", source="ddragon:16.24.1", now_ms=1)
        for match in synthetic_matches(60):
            store.add_match(match, "europe", set_number=19)
    with caplog.at_level("INFO", logger="autotft"):
        assert run(data_dir, "stats") == 0
    assert "Filled in from 480 boards" in caplog.text
    caplog.clear()
    with caplog.at_level("INFO", logger="autotft"):
        assert run(data_dir, "stats", "--force") == 0
    assert "Champion traits read from 480 boards of this patch: kept" in caplog.text
