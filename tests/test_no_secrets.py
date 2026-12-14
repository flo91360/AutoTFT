"""No Riot API key in the repository: the CI fails on any pull request that adds one."""

import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_secrets", ROOT / "scripts" / "check_secrets.py")
check_secrets = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_secrets)


def test_pattern_matches_real_keys_only():
    key = "RGAPI-" + "0a1b2c3d-1234-5678-9abc-def012345678"
    assert check_secrets.RIOT_KEY.search(f"RIOT_API_KEY={key}")
    assert not check_secrets.RIOT_KEY.search("RIOT_API_KEY=RGAPI-xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx")
    assert not check_secrets.RIOT_KEY.search('api_key="RGAPI-test"')


def test_find_keys_reports_file_and_line(tmp_path):
    leaky = tmp_path / "leaky.env"
    leaky.write_text("A=1\nRIOT_API_KEY=RGAPI-" + "0a1b2c3d-1234-5678-9abc-def012345678\n", encoding="utf-8")
    assert check_secrets.find_keys([leaky]) == [f"{leaky}:2"]


@pytest.mark.skipif(shutil.which("git") is None or not (ROOT / ".git").exists(), reason="needs a Git checkout")
def test_repository_holds_no_riot_key():
    assert check_secrets.find_keys(check_secrets.tracked_files(ROOT)) == []
