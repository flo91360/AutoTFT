"""The Windows app's launcher: its home folder, its settings file and its self-check."""

from autotft import desktop

real = desktop.check_pages


def test_home_and_settings(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOTFT_DATA_DIR", raising=False)
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    monkeypatch.setenv("AUTOTFT_HOME", str(tmp_path))
    assert desktop.app_home() == tmp_path
    (tmp_path / "settings.env").write_text("RIOT_API_KEY=RGAPI-test\n", encoding="utf-8")
    settings = desktop.load_settings(tmp_path)
    assert settings.data_dir == tmp_path / "data"
    assert settings.env_file == tmp_path / "settings.env"
    assert settings.api_key == "RGAPI-test"


def test_local_app_data(tmp_path, monkeypatch):
    monkeypatch.delenv("AUTOTFT_HOME", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert desktop.app_home() == tmp_path / "AutoTFT"


def test_check_opens_every_page(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AUTOTFT_HOME", str(tmp_path))
    monkeypatch.delenv("RIOT_API_KEY", raising=False)
    assert desktop.main(["--check"]) == 0
    assert "(build source): " in (out := capsys.readouterr().out) and "pages open" in out
    seen = {}
    monkeypatch.setattr(desktop, "check_pages", lambda app: seen.update(real(app)) or {**seen, "/me?mode=doubleup": 500})
    assert desktop.main(["--check"]) == 1
    assert "these pages fail: /me?mode=doubleup (500)" in capsys.readouterr().out
    assert {"/?mode=solo", "/me?mode=doubleup", "/settings?mode=solo", "/openings?mode=doubleup", "/static/app.css"} <= set(seen)
    assert set(seen.values()) == {200}
