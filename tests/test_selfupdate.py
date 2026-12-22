"""AutoTFT.exe updating itself from the GitHub Release, and going back, without touching settings or data."""

import hashlib
import sys
from datetime import datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from autotft import desktop, selfupdate
from autotft.config import Settings, load_dotenv
from autotft.selfupdate import Installed, offer_update
from autotft.web.app import create_app

OLD = "a" * 40
NEW = "b" * 40
NEXT = "c" * 40
EXE = b"MZ" + b"new exe" * 100


def fake_github(release_commit=NEW, payload=EXE, status=200, digest=None):
    digest = digest or "sha256:" + hashlib.sha256(payload).hexdigest()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            if status != 200:
                return httpx.Response(status)
            return httpx.Response(200, json={
                "tag_name": "app-latest",
                "target_commitish": release_commit,
                "published_at": "2026-12-08T10:00:00Z",
                "assets": [{
                    "name": "AutoTFT.exe",
                    "size": len(payload),
                    "digest": digest,
                    "browser_download_url": "https://github.com/flo91360/AutoTFT/releases/download/app-latest/AutoTFT.exe",
                }],
            })
        return httpx.Response(200, content=payload)

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def started(monkeypatch):
    """The programs an update starts, in place of starting them: the new exe always passes its check."""
    calls = []
    monkeypatch.setattr(selfupdate, "restart", lambda path, argv: calls.append((path, argv)))
    monkeypatch.setattr(selfupdate, "start_problem", lambda exe: None)
    return calls


@pytest.fixture
def app(tmp_path):
    """AutoTFT.exe of build OLD, in a folder of its own."""
    exe = tmp_path / "Desktop" / "AutoTFT.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"MZ old exe")
    return Installed(tmp_path / "home", exe, OLD)


def beside(app):
    return sorted(p.name for p in app.exe.parent.iterdir())


def yes(_question, _default=True):
    return True


def test_newer_release_is_installed_and_restarted(app, started):
    assert offer_update(app, ["--port", "9000"], client=fake_github(), confirm=yes)
    assert app.exe.read_bytes() == EXE
    assert started == [(app.exe, ["--port", "9000"])]
    # At its first start, the new version tidies up and knows the one before it.
    now = Installed(app.home, app.exe, NEW)
    now.cleanup()
    assert beside(app) == ["AutoTFT.exe"]
    assert now.previous.build == OLD[:7] and now.previous.exe.read_bytes() == b"MZ old exe"


def test_declined_or_up_to_date_changes_nothing(app, started):
    assert not offer_update(app, [], client=fake_github(), confirm=lambda q: False)
    asked = []
    app.build = OLD[:7]
    assert not offer_update(app, [], client=fake_github(release_commit=OLD), confirm=asked.append)
    assert asked == [] and started == []
    assert app.exe.read_bytes() == b"MZ old exe" and beside(app) == ["AutoTFT.exe"]
    assert app.previous is None


def test_bad_download_keeps_the_running_version(app, started, capsys):
    assert not offer_update(app, [], client=fake_github(digest="sha256:" + "0" * 64), confirm=yes)
    assert "checksum" in capsys.readouterr().out
    assert not offer_update(app, [], client=fake_github(payload=b"<html>nope</html>"), confirm=yes)
    assert started == [] and app.exe.read_bytes() == b"MZ old exe" and beside(app) == ["AutoTFT.exe"]


def test_a_version_that_does_not_start_here_is_not_installed(app, started, monkeypatch, capsys):
    tried = []
    monkeypatch.setattr(selfupdate, "start_problem", lambda exe: tried.append(exe.read_bytes()) or "ImportError: no DLL")
    assert not offer_update(app, [], client=fake_github(), confirm=selfupdate.ask_nobody)
    assert tried == [EXE] and "does not start here: ImportError: no DLL" in capsys.readouterr().out
    assert app.exe.read_bytes() == b"MZ old exe" and beside(app) == ["AutoTFT.exe"] and started == []
    # Not downloaded again at each launch: only the next one is offered.
    assert not offer_update(app, [], client=fake_github(), confirm=yes)
    assert len(tried) == 1 and "is not for this computer" in capsys.readouterr().out
    monkeypatch.setattr(selfupdate, "start_problem", lambda exe: None)
    assert offer_update(app, [], client=fake_github(release_commit=NEXT), confirm=selfupdate.ask_nobody)
    assert app.skipped is None and len(started) == 1


def test_a_false_alarm_can_be_overruled(app, started, monkeypatch):
    monkeypatch.setattr(selfupdate, "start_problem", lambda exe: "blocked")
    assert offer_update(app, [], client=fake_github(), confirm=yes) and app.exe.read_bytes() == EXE


def test_when_windows_refuses_the_new_exe_the_old_one_is_back(app, started, monkeypatch, capsys):
    def refused(path, argv):
        raise PermissionError("blocked by an administrator")

    monkeypatch.setattr(selfupdate, "restart", refused)
    assert not offer_update(app, [], client=fake_github(), confirm=yes)
    assert app.exe.read_bytes() == b"MZ old exe" and beside(app) == ["AutoTFT.exe"] and app.replaced is None
    assert "blocked by an administrator" in capsys.readouterr().out


def test_offline_or_no_release_starts_as_is(app):
    def offline(request):
        raise httpx.ConnectError("no internet", request=request)

    assert not offer_update(app, [], client=httpx.Client(transport=httpx.MockTransport(offline)), confirm=yes)
    assert not offer_update(app, [], client=fake_github(status=404), confirm=yes)
    assert app.exe.read_bytes() == b"MZ old exe"


def test_from_source_never_updates(app):
    source = Installed(app.home)
    assert source.exe is None and not source.is_app and source.previous is None
    assert not offer_update(source, [], client=fake_github(), confirm=yes)
    app.build = ""
    assert not offer_update(app, [], client=fake_github(), confirm=yes)


# -- going back --------------------------------------------------------------------
def test_back_to_the_version_before_and_forward_again(app, started):
    (app.home).mkdir()
    (app.home / "settings.env").write_text("AUTOTFT_RIOT_ID=Me#EUW\n", encoding="utf-8")
    assert offer_update(app, [], client=fake_github(), confirm=yes)

    newer = Installed(app.home, app.exe, NEW)
    newer.cleanup()
    assert newer.go_back().build == OLD[:7]
    assert newer.go_back().build == OLD[:7]  # a second click changes nothing
    assert app.exe.read_bytes() == b"MZ old exe"
    newer.start_replaced(["--no-update"])
    assert started[-1] == (app.exe, ["--no-update"])

    older = Installed(app.home, app.exe, OLD)
    older.cleanup()
    assert beside(app) == ["AutoTFT.exe"] and [p.name for p in older.folder.iterdir()] == [f"AutoTFT-{NEW[:7]}.exe"]
    assert older.skipped == NEW[:7] and load_dotenv(app.home / "settings.env")["AUTOTFT_RIOT_ID"] == "Me#EUW"
    # The version left is not offered again, even without asking; the next one is.
    assert not offer_update(older, [], client=fake_github(), confirm=yes)
    assert older.wants(selfupdate.Release(NEXT, "", "", 0, None))

    older.go_back()  # after all
    assert app.exe.read_bytes() == EXE and older.skipped is None


def test_only_the_last_version_is_kept(app, started):
    for release, payload in ((NEW, EXE), (NEXT, b"MZ next exe")):
        assert offer_update(app, [], client=fake_github(release, payload), confirm=yes)
        app = Installed(app.home, app.exe, release)
        app.cleanup()
    assert [p.name for p in app.folder.iterdir()] == [f"AutoTFT-{NEW[:7]}.exe"]
    assert app.previous.build == NEW[:7]


def test_nothing_to_go_back_to(app):
    with pytest.raises(FileNotFoundError):
        app.go_back()
    assert app.exe.read_bytes() == b"MZ old exe"


def test_the_settings_page_goes_back(tmp_path, app, started):
    settings = Settings(data_dir=tmp_path / "data")
    offer_update(app, [], client=fake_github(), confirm=yes)
    now = Installed(app.home, app.exe, NEW)
    web = create_app(settings, installed=now)
    stopped = []
    web.state.stop = lambda: stopped.append(app.exe.read_bytes())
    client = TestClient(web)
    page = client.get("/settings").text
    assert f"Go back to build {OLD[:7]}" in page and f"until {datetime.now():%Y-%m-%d}" in page

    assert client.post("/settings/previous-version", headers={"origin": "https://evil.example"}).status_code == 403
    assert stopped == [] and app.exe.read_bytes() == EXE
    answer = client.post("/settings/previous-version")
    assert answer.status_code == 200 and f"Starting build {OLD[:7]}" in answer.text
    assert stopped == [b"MZ old exe"]  # in place before the server stops; the launcher then starts it
    assert "build" in client.get("/api/status").json()

    plain = TestClient(create_app(settings))
    assert "Go back to build" not in plain.get("/settings").text
    assert plain.post("/settings/previous-version").status_code == 404


def test_a_page_that_fails_offers_the_version_before(tmp_path, app, started):
    offer_update(app, [], client=fake_github(), confirm=yes)
    settings = Settings(data_dir=tmp_path / "data")
    settings.data_dir.mkdir()
    settings.stats_path.write_text('{"comps": 3}', encoding="utf-8")  # stats no version ever wrote
    client = TestClient(create_app(settings, installed=Installed(app.home, app.exe, NEW)), raise_server_exceptions=False)
    answer = client.get("/", headers={"accept": "text/html"})
    assert answer.status_code == 500 and "This page failed" in answer.text and f"Go back to build {OLD[:7]}" in answer.text
    assert client.get("/", headers={"accept": "application/json"}).json()["detail"]


# -- the launcher ------------------------------------------------------------------
@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOTFT_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    return tmp_path / "home"


def test_one_program_checks_that_another_starts(tmp_path, monkeypatch, capsys):
    """What an update does before it installs the exe it downloaded, with real programs."""
    script = tmp_path / "other.py"
    real = selfupdate.subprocess.run
    monkeypatch.setattr(selfupdate.subprocess, "run", lambda cmd, **kw: real([sys.executable, *cmd], **kw))
    script.write_text("import os, sys; sys.exit(0 if '--check' in sys.argv and os.environ['AUTOTFT_HOME'] else 3)")
    assert desktop.main(["--check", str(script)]) == 0
    script.write_text("import missing_module")
    assert "No module named 'missing_module'" in selfupdate.start_problem(script)
    assert desktop.main(["--check", str(script)]) == 1 and "missing_module" in capsys.readouterr().out
    script.write_text("raise SystemExit(7)")
    assert "code 7" in selfupdate.start_problem(script)
    script.write_text("import time; time.sleep(30)")
    assert selfupdate.start_problem(script, timeout=0.5) is None  # slow is not broken


def test_a_file_windows_cannot_run_is_a_problem(tmp_path):
    assert selfupdate.start_problem(tmp_path / "missing.exe")


def test_check_is_visible_when_up_to_date(app, capsys):
    assert not offer_update(app, [], client=fake_github(release_commit=OLD), confirm=yes)
    out = capsys.readouterr().out
    assert "Looking for a newer AutoTFT (this one is build aaaaaaa)" in out
    assert "up to date" in out


def test_already_running_tells_to_close_it(home, monkeypatch, capsys):
    monkeypatch.setattr(desktop, "port_in_use", lambda port: True)
    release = selfupdate.Release(NEW, "2026-12-08", "https://example.invalid/AutoTFT.exe", 1, None)
    monkeypatch.setattr(selfupdate, "newer_release", lambda installed: release)
    monkeypatch.setattr("builtins.input", lambda q: "")
    assert desktop.main(["--no-browser"]) == 0
    out = capsys.readouterr().out
    assert "already running" in out and "close the AutoTFT window" in out


@pytest.mark.parametrize("answer, default, expected", [("", True, True), ("", False, False), ("n", True, False), ("oui", False, True)])
def test_enter_takes_the_safe_answer(monkeypatch, answer, default, expected):
    monkeypatch.setattr("builtins.input", lambda q: answer)
    assert selfupdate.ask("?", default) is expected


def test_settings_page_shows_the_build(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert "AutoTFT build <code>source</code>" in client.get("/settings").text
