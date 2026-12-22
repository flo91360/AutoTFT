"""Who gets in: this computer, a phone with the secret link (U9), and no web site."""

import threading
import time

import httpx
import uvicorn
from fastapi.testclient import TestClient

from autotft import lan
from autotft.config import Settings, load_dotenv
from autotft.web.app import create_app

PHONE = ("192.168.1.42", 50000)


def make(tmp_path, **kwargs):
    env = tmp_path / "settings.env"
    settings = Settings(data_dir=tmp_path / "data", env_file=env, **kwargs)
    app = create_app(settings)
    return settings, TestClient(app), TestClient(
        app, base_url="http://192.168.1.10:8765", client=PHONE, follow_redirects=False
    )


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


def test_a_header_does_not_change_who_asks(tmp_path):
    """On a real server: a page cannot pass for another device, or for these tests, with a header."""
    app = create_app(Settings(data_dir=tmp_path))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None, **lan.SERVER))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        while not server.started and thread.is_alive():
            time.sleep(0.02)
        address = f"127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
        with httpx.Client(base_url=f"http://{address}", trust_env=False) as client:
            assert client.get("/").status_code == 200
            for who in ("testclient", "192.168.1.10"):
                assert client.get("/", headers={"host": "evil.example", "x-forwarded-for": who}).status_code == 403
                assert client.get("/", headers={"x-forwarded-for": who}).status_code == 200  # still this computer
    finally:
        server.should_exit = True
        thread.join(10)


def test_no_other_site_can_post_here(tmp_path):
    app = create_app(Settings(data_dir=tmp_path))
    client = TestClient(app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 50000))
    posts = [route.path.replace("{", "").replace("}", "") for route in app.routes if "POST" in getattr(route, "methods", ())]
    assert len(posts) > 10
    for path in posts:
        for headers in ({"origin": "https://evil.example"}, {"referer": "https://evil.example/x"}, {"sec-fetch-site": "cross-site"}):
            assert client.post(path, headers=headers).status_code == 403, (path, headers)
    assert list(tmp_path.iterdir()) == []


def test_a_site_whose_name_points_here_is_refused(tmp_path):
    """DNS rebinding: the page of evil.example, once its name points to this computer, is on the same
    origin as its own requests. Only the name it was opened with gives it away."""
    settings = Settings(data_dir=tmp_path)
    here = TestClient(create_app(settings), base_url="http://evil.example:8765", client=("127.0.0.1", 50000))
    assert here.get("/").status_code == 403
    assert here.post("/favorites/jazz-jinx", headers={"origin": "http://evil.example:8765"}).status_code == 403
    assert not settings.favorites_path.exists()
    for address in ("127.0.0.1:8765", "localhost:8765", "[::1]:8765", "192.168.1.10:8765"):
        assert here.get("/", headers={"host": address}).status_code == 200
    for name in ("", "evil.example", "127.0.0.1.evil.example:8765", "localhost.evil.example", "autotft"):
        assert not lan.host_ok(name, "127.0.0.1")
