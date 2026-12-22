"""Open AutoTFT from your phone on the same Wi-Fi, behind a secret link.

Off by default: AutoTFT listens on this computer only. Turned on in Settings, it listens on the
local network too, and a device other than this computer must open the link shown in Settings
once (it carries a random access code, then kept in a cookie). Without it, the page answers 401.
The Settings page and the API key never open from another device.

AutoTFT is opened by an address (127.0.0.1, 192.168.1.10) or as ``localhost``. A web site can make
its own name point to this computer (DNS rebinding): its page would then read and change your data as
if it were AutoTFT's own, so a request made under any other name is refused.
"""

from __future__ import annotations

import ipaddress
import secrets
import socket
from urllib.parse import urlsplit

COOKIE = "autotft_lan"
# The web server's options. A device's address comes from its connection, never from a header such as
# X-Forwarded-For: AutoTFT is behind no proxy, and any web page can send one.
SERVER = {"proxy_headers": False, "log_level": "warning"}
LOCAL_ONLY = ("/settings", "/api/update", "/api/hotfix")  # never from another device


def new_token() -> str:
    return secrets.token_urlsafe(18)


def is_local(host: str | None) -> bool:
    """This computer: loopback, or the test client."""
    if not host or host == "testclient":
        return host == "testclient"
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def host_ok(host: str | None, client: str | None) -> bool:
    """Whether a request's ``Host`` is an address or ``localhost``, never the name of a site."""
    if client == "testclient":  # the tests: no network connection can have this address
        return True
    try:
        name = urlsplit(f"//{host or ''}").hostname
        if name == "localhost":
            return True
        ipaddress.ip_address(name or "")
    except ValueError:
        return False
    return True


def token_ok(given: str | None, token: str | None) -> bool:
    return bool(given and token and secrets.compare_digest(given, token))


def lan_address() -> str | None:
    """This computer's address on the local network (no packet is sent), ``None`` if offline."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect(("10.255.255.255", 1))
            address = sock.getsockname()[0]
    except OSError:
        return None
    return None if address.startswith("127.") else address


def bind_host(settings) -> str:
    return "0.0.0.0" if settings.lan_access and settings.lan_token else "127.0.0.1"
