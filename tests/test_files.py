import json
import os
import stat

import pytest

from autotft import files
from autotft.config import save_dotenv
from autotft.files import copy_of, load_own, save_own, write_json, write_text
from autotft.journal import load_journal, save_entry


def test_a_file_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    path = tmp_path / "data" / "notes.json"
    write_json(path, {"a": 1})
    monkeypatch.setattr(files.os, "fsync", lambda fd: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError):
        write_json(path, {"a": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}  # the old version is whole
    assert [p.name for p in path.parent.iterdir()] == ["notes.json"]  # and nothing is left behind


def test_a_file_another_program_reads_is_tried_again(tmp_path, monkeypatch):
    path, tries = tmp_path / "status.json", []
    write_text(path, "old")
    replace = files.Path.replace

    def busy(self, target):
        tries.append(target)
        if len(tries) < 3:
            raise PermissionError("in use")
        return replace(self, target)

    monkeypatch.setattr(files, "RETRY_AFTER", (0, 0, 0))
    monkeypatch.setattr(files.Path, "replace", busy)
    write_text(path, "new")
    assert path.read_text(encoding="utf-8") == "new" and len(tries) == 3


def test_your_files_keep_the_version_before(tmp_path):
    path = tmp_path / "quiz.json"
    assert load_own(path) is None
    save_own(path, {"n": 1})
    assert not copy_of(path).exists()
    save_own(path, {"n": 2})
    assert load_own(path) == {"n": 2} and json.loads(copy_of(path).read_text(encoding="utf-8")) == {"n": 1}
    path.write_text('{"n": 2, "cut in the mid', encoding="utf-8")
    assert load_own(path) == {"n": 1}  # broken: the copy
    save_own(path, {"n": 3})
    assert load_own(path) == {"n": 3} and load_own(copy_of(path)) == {"n": 1}  # the good copy was kept
    assert load_own(path, list) is None  # not what the caller expects, and the copy neither


def test_a_broken_journal_does_not_lose_the_notes(tmp_path):
    path = tmp_path / "journal.json"
    save_entry(path, "EUW1_1", {"note": "slow start"}, None)
    save_entry(path, "EUW1_2", {"streak": "win"}, None)
    path.write_text("", encoding="utf-8")  # a power cut, as an older AutoTFT could leave it
    assert list(load_journal(path)) == ["EUW1_1"]
    save_entry(path, "EUW1_3", {"pivot": "on"}, None)
    assert list(load_journal(path)) == ["EUW1_1", "EUW1_3"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such file mode")
def test_the_settings_file_keeps_its_rights(tmp_path):
    env = tmp_path / ".env"
    env.write_text("# mine\nAUTOTFT_RIOT_ID=A#1\n", encoding="utf-8")
    env.chmod(0o600)
    save_dotenv(env, {"AUTOTFT_RIOT_ID": "B#2"})
    assert env.read_text(encoding="utf-8") == "# mine\nAUTOTFT_RIOT_ID=B#2\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
