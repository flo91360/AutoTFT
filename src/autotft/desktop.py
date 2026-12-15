"""Entry point of the Windows app (AutoTFT.exe): no Python, uv or command line needed.

Double-click: AutoTFT keeps its settings and data in ``%LOCALAPPDATA%\\AutoTFT``, starts the
web app on this computer only, opens it in the browser (on the Settings page the first time)
and updates the meta in the background. An icon in the notification area opens the page, hides
the window or quits; ``--background`` (start with Windows) starts hidden. At launch, it offers
to update itself when a newer AutoTFT.exe is published (see ``autotft.selfupdate``).
"""

from __future__ import annotations

import argparse
import logging
import os
import socket
import sys
import threading
import webbrowser
from pathlib import Path

from autotft import __version__
from autotft.config import Settings, move_key_to_store

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
UPDATE_EVERY_HOURS = 1.0  # each run reads players the previous runs did not: the sample keeps growing

log = logging.getLogger("autotft")


def app_home() -> Path:
    """Where the app keeps its settings and data, out of the download folder."""
    if override := os.environ.get("AUTOTFT_HOME"):
        return Path(override)
    if local := os.environ.get("LOCALAPPDATA"):
        return Path(local) / "AutoTFT"
    return Path.home() / ".autotft"


def load_settings(home: Path) -> Settings:
    if move_key_to_store(home / "settings.env"):
        log.info("Riot API key moved to the Windows Credential Manager")
    settings = Settings.from_env(home / "settings.env")
    if not os.environ.get("AUTOTFT_DATA_DIR") and "AUTOTFT_DATA_DIR" not in _file_keys(home / "settings.env"):
        settings.data_dir = home / "data"
    return settings


def _file_keys(path: Path) -> set[str]:
    from autotft.config import load_dotenv

    return set(load_dotenv(path))


def port_in_use(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        return sock.connect_ex((HOST, port)) == 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="AutoTFT", description="AutoTFT: TFT meta and coaching, on this computer.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser")
    parser.add_argument("--check", action="store_true", help="Check that the app can start, then exit")
    parser.add_argument("--no-update", action="store_true", help="Do not look for a newer AutoTFT.exe at launch")
    parser.add_argument("--background", action="store_true",
                        help="Start hidden, with an icon in the notification area (used when AutoTFT starts with Windows)")
    parser.add_argument("--version", action="version", version=f"AutoTFT {__version__}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    home = app_home()
    home.mkdir(parents=True, exist_ok=True)
    settings = load_settings(home)
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    from autotft.cli import make_game_watch, make_updater
    from autotft.web.app import create_app

    updater = make_updater(settings, UPDATE_EVERY_HOURS)
    app = create_app(settings, updater=updater)
    if args.check:
        from fastapi.testclient import TestClient

        with TestClient(app) as client:
            pages = {path: client.get(path).status_code for path in ("/", "/settings", "/items", "/static/app.css")}
        from autotft.selfupdate import BUILD_COMMIT

        print(f"AutoTFT {__version__} (build {(BUILD_COMMIT or 'source')[:7]}): {pages}")
        return 0 if all(code == 200 for code in pages.values()) else 1

    url = f"http://{HOST}:{args.port}/" + ("" if settings.api_key else "settings")
    if port_in_use(args.port):  # already running: just show it
        print(f"AutoTFT is already running: {url}")
        if args.background:
            return 0
        from autotft import selfupdate

        if not args.no_update and (release := selfupdate.newer_release()):
            print(f"A new version of AutoTFT is available (build {release.short}). To update, close the "
                  "AutoTFT window that is already open, then launch AutoTFT.exe again.")
            try:
                input("Press Enter to continue. ")
            except (EOFError, KeyboardInterrupt):
                pass
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    from autotft import selfupdate

    selfupdate.cleanup()
    from autotft import tray

    tray.set_console_title(f"AutoTFT {__version__}")
    if args.background:
        tray.show_console(False)  # started with Windows: no window, the tray icon instead
    if not args.no_update and not os.environ.get("AUTOTFT_NO_UPDATE"):
        # Hidden, nobody can answer: update without asking, as a click on "Y" would.
        confirm = (lambda _question: True) if args.background else selfupdate.ask
        from autotft.backup import backup_before_update

        if selfupdate.offer_update(sys.argv[1:] if argv is None else argv, confirm=confirm,
                                   before_install=lambda build: backup_before_update(settings, build)):
            return 0  # the new version is starting in its own window

    from autotft.cli import start_augments_refresh

    start_augments_refresh(settings)  # augment names as the game shows them, and MetaTFT's augment tier list
    if settings.api_key:
        updater.start()  # without a key, saving it on the Settings page starts the updates
    watch = make_game_watch(settings)  # waits for a key and a Riot ID, re-reading the settings each time
    watch.start()
    if not args.no_browser and not args.background:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    print(f"AutoTFT {__version__} is running at {url}")
    print(f"Settings and data: {home}")

    import uvicorn

    from autotft.lan import bind_host

    host = bind_host(settings)  # the local network too when phone access is on (behind its secret link)
    if host != HOST:
        print("Phone access is on: open the link on the Settings page from your phone, on the same Wi-Fi.")
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=args.port, log_level="warning", log_config=None))

    def quit_app() -> None:
        server.should_exit = True

    icon = tray.start_tray(url, quit_app, console_visible=not args.background)
    if icon is not None:
        print("AutoTFT's icon is in the notification area: open the page, hide this window or quit from it.")
    else:
        print("Keep this window open while you use AutoTFT; close it to stop.")
    try:
        server.run()
    finally:
        if icon is not None:
            icon.stop()
        updater.stop()
        watch.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
