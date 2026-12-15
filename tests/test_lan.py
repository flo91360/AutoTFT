"""Phone access on the local network, behind a secret link (U9)."""

from fastapi.testclient import TestClient

from autotft import lan
from autotft.config import Settings, load_dotenv
from autotft.web.app import create_app

PHONE = ("192.168.1.42", 50000)


def make(tmp_path, **kwargs):
    env = tmp_path / "settings.env"
    settings = Settings(data_dir=tmp_path / "data", env_file=env, **kwargs)
    app = create_app(settings)
    return settings, TestClient(app), TestClient(app, client=PHONE, follow_redirects=False)


def test_off_by_default_another_device_is_refused(tmp_path):
    settings, local, phone = make(tmp_path)
    assert local.get("/settings").status_code == 200
    assert phone.get("/").status_code == 403
    assert lan.bind_host(settings) == "127.0.0.1"


def test_turning_it_on_gives_a_secret_link(tmp_path, monkeypatch):
    monkeypatch.setattr(lan, "lan_address", lambda: "192.168.1.10")
    settings, local, phone = make(tmp_path)
    local.post("/settings", data={"my_platform": "euw1", "lan_access": "on"})
    token = load_dotenv(settings.env_file)["AUTOTFT_LAN_TOKEN"]
    assert settings.lan_access and settings.lan_token == token and len(token) >= 20
    assert lan.bind_host(settings) == "0.0.0.0"
    assert f"http://192.168.1.10:8765/?key={token}" in local.get("/settings").text

    assert phone.get("/").status_code == 401  # no link yet
    assert phone.get("/?key=wrong").status_code == 401
    response = phone.get(f"/compare?key={token}")
    assert response.status_code == 303 and response.headers["location"] == "/compare"  # the code leaves the address bar
    assert phone.get("/compare").status_code == 200  # the cookie lets it in from now on
    assert phone.get("/settings").status_code == 403  # never Settings, nor the key
    assert phone.post("/settings", data={"api_key": "RGAPI-evil"}).status_code == 403
    assert phone.post("/api/update").status_code == 403

    local.post("/settings", data={"my_platform": "euw1", "lan_access": "on", "lan_new_code": "on"})
    assert settings.lan_token != token
    assert phone.get("/compare").status_code == 401  # the old link stops working
    local.post("/settings", data={"my_platform": "euw1"})
    assert not settings.lan_access and "AUTOTFT_LAN_ACCESS" not in load_dotenv(settings.env_file)
    assert phone.get("/compare").status_code == 403


def test_local_addresses():
    assert lan.is_local("127.0.0.1") and lan.is_local("::1") and lan.is_local("localhost")
    assert not lan.is_local("192.168.1.42") and not lan.is_local(None)
    assert lan.token_ok("abc", "abc") and not lan.token_ok("", "abc") and not lan.token_ok("abc", None)
