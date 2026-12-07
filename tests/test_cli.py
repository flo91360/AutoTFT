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
