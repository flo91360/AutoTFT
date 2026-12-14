import sys
import uuid

from fastapi.testclient import TestClient

from autotft import desktop, keystore
from autotft.config import Settings, load_dotenv
from autotft.web.app import create_app

from conftest import FakeCredentials


def use_fake_store(monkeypatch) -> FakeCredentials:
    fake = FakeCredentials()
    monkeypatch.setattr(keystore, "backend", lambda: fake)
    return fake


def test_the_app_moves_a_plain_key_to_the_credential_store(tmp_path, monkeypatch):
    fake = use_fake_store(monkeypatch)
    env = tmp_path / "settings.env"
    env.write_text("RIOT_API_KEY=RGAPI-plain\nAUTOTFT_RIOT_ID=Someone#EUW\n", encoding="utf-8")
    settings = desktop.load_settings(tmp_path)
    assert settings.api_key == "RGAPI-plain" and settings.key_in_store
    assert fake.saved == {keystore.TARGET: "RGAPI-plain"}
    assert "RGAPI" not in env.read_text() and load_dotenv(env)["AUTOTFT_RIOT_ID"] == "Someone#EUW"
    assert desktop.load_settings(tmp_path).api_key == "RGAPI-plain"  # read back from the store


def test_no_move_when_windows_cannot_keep_it(tmp_path, monkeypatch):
    fake = use_fake_store(monkeypatch)
    monkeypatch.setattr(fake, "write", lambda target, secret: (_ for _ in ()).throw(OSError(5, "denied")))
    env = tmp_path / "settings.env"
    env.write_text("RIOT_API_KEY=RGAPI-plain\n", encoding="utf-8")
    settings = desktop.load_settings(tmp_path)
    assert settings.api_key == "RGAPI-plain" and not settings.key_in_store
    assert "RGAPI-plain" in env.read_text()  # the key is never lost


def test_a_new_key_from_settings_goes_to_the_store(tmp_path, monkeypatch):
    fake = use_fake_store(monkeypatch)
    env = tmp_path / "settings.env"
    env.write_text("AUTOTFT_KEY_STORE=windows\n", encoding="utf-8")
    settings = Settings.from_env(env)
    settings.data_dir = tmp_path / "data"
    client = TestClient(create_app(settings, key_checker=lambda key, platform: _ok()))
    response = client.post("/settings", data={"api_key": "RGAPI-new", "my_platform": "euw1"},
                           headers={"origin": "http://testserver"}, follow_redirects=False)
    assert response.status_code == 303
    assert fake.saved[keystore.TARGET] == "RGAPI-new" and "RGAPI" not in env.read_text()
    assert "Credential Manager" in client.get("/settings").text
    client.post("/settings", data={"my_platform": "euw1"}, headers={"origin": "http://testserver"})
    assert fake.saved[keystore.TARGET] == "RGAPI-new" and "RGAPI" not in env.read_text()  # kept as it was


async def _ok():
    return "ok"


def test_windows_credential_manager_round_trip():
    """On Windows (CI runs there too) the real Credential Manager, under a test name of its own;
    elsewhere the Windows API is simply not there."""
    if sys.platform != "win32":
        try:
            keystore._WindowsCredentials()
        except (AttributeError, OSError):
            return
        raise AssertionError("advapi32 should not load outside Windows")
    store = keystore._WindowsCredentials()
    target = f"AutoTFT/Test-{uuid.uuid4().hex}"
    try:
        assert store.read(target) is None
        store.write(target, "RGAPI-test-é")
        assert store.read(target) == "RGAPI-test-é"
    finally:
        store.delete(target)
    assert store.read(target) is None
