"""The Windows app's start with Windows and tray icon, as far as they can run on any system."""

import html
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from autotft import tray, winstart
from autotft.config import Settings
from autotft.web.app import create_app


def test_start_with_windows_command_and_guard():
    exe = Path("C:/Apps/AutoTFT.exe")
    assert winstart.command(exe) == f'"{exe}" --background'  # quoted: the path may hold spaces
    if not getattr(sys, "frozen", False):  # tests run from Python, never from the exe
        assert not winstart.available()
        assert winstart.set_enabled(True) is False and winstart.is_enabled() is False


def test_tray_icon_or_nothing():
    try:
        import pystray  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        assert tray.start_tray("http://127.0.0.1:8765/", lambda: None) is None
    else:
        image = tray.icon_image(32)
        assert image.size == (32, 32) and image.getpixel((16, 16))[3] == 255
    if sys.platform != "win32":
        assert tray.console_window() == 0 and tray.show_console(False) is False
        assert tray.set_console_title() is False


def test_icon_files_ship():
    root = Path(__file__).resolve().parent.parent
    ico = (root / "packaging" / "AutoTFT.ico").read_bytes()
    assert ico[:4] == b"\x00\x00\x01\x00" and int.from_bytes(ico[4:6], "little") >= 6  # several sizes, 16 to 256
    assert tray.ICON_FILE.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    client = TestClient(create_app(Settings(data_dir=root / "tests" / "data")))
    page = client.get("/settings").text
    assert "/static/icon.png" in page and client.get("/static/icon.png").status_code == 200


def test_settings_offer_start_with_windows(tmp_path, monkeypatch):
    env_file = tmp_path / "settings.env"
    settings = Settings(data_dir=tmp_path, env_file=env_file)
    client = TestClient(create_app(settings))
    assert "Start AutoTFT with Windows" not in client.get("/settings").text  # not the Windows app

    calls = []
    monkeypatch.setattr(winstart, "available", lambda: True)
    monkeypatch.setattr(winstart, "is_enabled", lambda: bool(calls and calls[-1]))
    monkeypatch.setattr(winstart, "set_enabled", lambda enabled, exe=None: calls.append(enabled) or True)
    page = html.unescape(client.get("/settings").text)
    assert "Start AutoTFT with Windows" in page
    client.post("/settings", data={"my_platform": "euw1", "start_with_windows": "on"})
    assert calls == [True]
    assert 'name="start_with_windows" checked' in client.get("/settings").text
    client.post("/settings", data={"my_platform": "euw1"})
    assert calls == [True, False]
