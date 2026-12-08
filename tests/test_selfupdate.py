"""AutoTFT.exe updating itself from the GitHub Release, without touching settings or data."""

import hashlib

import httpx

from autotft import desktop, selfupdate

OLD = "a" * 40
NEW = "b" * 40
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


def make_exe(tmp_path):
    exe = tmp_path / "AutoTFT.exe"
    exe.write_bytes(b"MZ old exe")
    return exe


def test_newer_release_is_installed_and_restarted(tmp_path, monkeypatch):
    exe = make_exe(tmp_path)
    started = []
    monkeypatch.setattr(selfupdate, "restart", lambda path, argv: started.append((path, argv)))
    done = selfupdate.offer_update(["--port", "9000"], client=fake_github(), exe=exe, current=OLD,
                                   confirm=lambda q: True)
    assert done
    assert exe.read_bytes() == EXE
    assert (tmp_path / "AutoTFT.exe.old").read_bytes() == b"MZ old exe"
    assert started == [(exe, ["--port", "9000"])]
    selfupdate.cleanup(exe)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["AutoTFT.exe"]


def test_declined_or_up_to_date_changes_nothing(tmp_path, monkeypatch):
    exe = make_exe(tmp_path)
    monkeypatch.setattr(selfupdate, "restart", lambda *a: (_ for _ in ()).throw(AssertionError("restarted")))
    assert not selfupdate.offer_update([], client=fake_github(), exe=exe, current=OLD, confirm=lambda q: False)
    asked = []
    assert not selfupdate.offer_update([], client=fake_github(release_commit=OLD), exe=exe, current=OLD[:7],
                                       confirm=asked.append)
    assert asked == []
    assert exe.read_bytes() == b"MZ old exe"
    assert [p.name for p in tmp_path.iterdir()] == ["AutoTFT.exe"]


def test_bad_download_keeps_the_running_version(tmp_path, monkeypatch, capsys):
    exe = make_exe(tmp_path)
    monkeypatch.setattr(selfupdate, "restart", lambda *a: (_ for _ in ()).throw(AssertionError("restarted")))
    client = fake_github(digest="sha256:" + "0" * 64)
    assert not selfupdate.offer_update([], client=client, exe=exe, current=OLD, confirm=lambda q: True)
    assert "checksum" in capsys.readouterr().out
    not_an_exe = fake_github(payload=b"<html>nope</html>")
    assert not selfupdate.offer_update([], client=not_an_exe, exe=exe, current=OLD, confirm=lambda q: True)
    assert exe.read_bytes() == b"MZ old exe"
    assert [p.name for p in tmp_path.iterdir()] == ["AutoTFT.exe"]


def test_offline_or_no_release_starts_as_is(tmp_path):
    exe = make_exe(tmp_path)

    def offline(request):
        raise httpx.ConnectError("no internet", request=request)

    client = httpx.Client(transport=httpx.MockTransport(offline))
    assert not selfupdate.offer_update([], client=client, exe=exe, current=OLD, confirm=lambda q: True)
    assert not selfupdate.offer_update([], client=fake_github(status=404), exe=exe, current=OLD,
                                       confirm=lambda q: True)
    assert exe.read_bytes() == b"MZ old exe"


def test_from_source_never_updates(tmp_path):
    exe = make_exe(tmp_path)
    assert selfupdate.frozen_exe() is None
    assert not selfupdate.offer_update([], client=fake_github(), current=OLD, confirm=lambda q: True)
    assert not selfupdate.offer_update([], client=fake_github(), exe=exe, current="", confirm=lambda q: True)


def test_check_shows_the_build(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AUTOTFT_HOME", str(tmp_path))
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    assert desktop.main(["--check"]) == 0
    assert "(build " in capsys.readouterr().out


def test_check_is_visible_when_up_to_date(tmp_path, capsys):
    exe = make_exe(tmp_path)
    assert not selfupdate.offer_update([], client=fake_github(release_commit=OLD), exe=exe, current=OLD,
                                       confirm=lambda q: True)
    out = capsys.readouterr().out
    assert "Looking for a newer AutoTFT (this one is build aaaaaaa)" in out
    assert "up to date" in out


def test_already_running_tells_to_close_it(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AUTOTFT_HOME", str(tmp_path))
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    monkeypatch.setattr(desktop, "port_in_use", lambda port: True)
    release = selfupdate.Release(NEW, "2026-12-08", "https://example.invalid/AutoTFT.exe", 1, None)
    monkeypatch.setattr(selfupdate, "newer_release", lambda: release)
    monkeypatch.setattr("builtins.input", lambda q: "")
    assert desktop.main(["--no-browser"]) == 0
    out = capsys.readouterr().out
    assert "already running" in out and "close the AutoTFT window" in out


def test_settings_page_shows_the_build(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from autotft.config import Settings
    from autotft.web.app import create_app

    settings = Settings(data_dir=tmp_path)
    with TestClient(create_app(settings)) as client:
        assert "AutoTFT build <code>source</code>" in client.get("/settings").text
