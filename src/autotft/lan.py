"""Open AutoTFT from your phone on the same Wi-Fi, behind a secret link.

Off by default: AutoTFT listens on this computer only. Turned on in Settings, it listens on the
local network too, and a device other than this computer must open the link shown in Settings
once (it carries a random access code, then kept in a cookie). Without it, the page answers 401.
The Settings page and the API key never open from another device.
"""

from __future__ import annotations

import ipaddress
import secrets
import socket

COOKIE = "autotft_lan"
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
