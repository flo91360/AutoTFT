"""Entry point of the Windows app (AutoTFT.exe): no Python, uv or command line needed.

Double-click: AutoTFT keeps its settings and data in ``%LOCALAPPDATA%\\AutoTFT``, starts the
web app on this computer only, opens it in the browser (on the Settings page the first time)
and updates the meta in the background. An icon in the notification area opens the page, hides
the window or quits; ``--background`` (start with Windows) starts hidden. At launch, it offers
to update itself when a newer AutoTFT.exe is published, and the Settings page can put the version
used before back (see ``autotft.selfupdate``).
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

from autotft import __version__, selfupdate
from autotft.config import MODES, Settings, move_key_to_store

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


def check_pages(app) -> dict[str, int]:
    """The answer of every page that needs no address of its own, in both modes."""
    from fastapi.responses import HTMLResponse
    from fastapi.testclient import TestClient

    paths = [route.path for route in app.routes
             if getattr(route, "response_class", None) is HTMLResponse and "GET" in route.methods and "{" not in route.path]
    with TestClient(app) as client:
        answers = {f"{path}?mode={mode}": client.get(path, params={"mode": mode}).status_code
                   for path in paths for mode in MODES}
        return {**answers, "/static/app.css": client.get("/static/app.css").status_code}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="AutoTFT", description="AutoTFT: TFT meta and coaching, on this computer.")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser")
    parser.add_argument("--check", nargs="?", const="", metavar="EXE",
                        help="Check that the app starts and shows its pages (or that another AutoTFT.exe does), then exit")
    parser.add_argument("--no-update", action="store_true", help="Do not look for a newer AutoTFT.exe at launch")
    parser.add_argument("--background", action="store_true",
                        help="Start hidden, with an icon in the notification area (used when AutoTFT starts with Windows)")
    parser.add_argument("--version", action="version", version=f"AutoTFT {__version__}")
    argv = sys.argv[1:] if argv is None else argv
    args = parser.parse_args(argv)
    if args.check:  # another exe, started from this one as an update does
        problem = selfupdate.start_problem(Path(args.check).resolve())
        print(f"{args.check}: {problem or 'it starts'}")
        return 1 if problem else 0
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    home = app_home()
    home.mkdir(parents=True, exist_ok=True)
    settings = load_settings(home)
    settings.data_dir.mkdir(parents=True, exist_ok=True)

    from autotft.cli import make_game_watch, make_updater
    from autotft.web.app import create_app

    installed = selfupdate.Installed(home)
    updater = make_updater(settings, UPDATE_EVERY_HOURS)
    app = create_app(settings, updater=updater, installed=installed)
    if args.check is not None:  # the installed AutoTFT.exe asks this of the next one: 0 has to mean "it runs"
        pages = check_pages(app)
        failed = [f"{page} ({code})" for page, code in pages.items() if code != 200]
        print(f"AutoTFT {__version__} (build {(installed.build or 'source')[:7]}): "
              + (f"these pages fail: {', '.join(failed)}" if failed else f"{len(pages)} pages open"))
        return 1 if failed else 0

    url = f"http://{HOST}:{args.port}/" + ("" if settings.api_key else "settings")
    if port_in_use(args.port):  # already running: just show it
        print(f"AutoTFT is already running: {url}")
        if args.background:
            return 0
        if not args.no_update and (release := selfupdate.newer_release(installed)):
            print(f"A new version of AutoTFT is available (build {release.short}). To update, close the "
                  "AutoTFT window that is already open, then launch AutoTFT.exe again.")
            try:
                input("Press Enter to continue. ")
            except (EOFError, KeyboardInterrupt):
                pass
        if not args.no_browser:
            webbrowser.open(url)
        return 0

    installed.cleanup()
    from autotft import tray

    tray.set_console_title(f"AutoTFT {__version__}")
    if args.background:
        tray.show_console(False)  # started with Windows: no window, the tray icon instead
    if not args.no_update and not os.environ.get("AUTOTFT_NO_UPDATE"):
        from autotft.backup import backup_before_update

        if selfupdate.offer_update(installed, argv, confirm=selfupdate.ask_nobody if args.background else selfupdate.ask,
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

    from autotft.lan import SERVER, bind_host

    host = bind_host(settings)  # the local network too when phone access is on (behind its secret link)
    if host != HOST:
        print("Phone access is on: open the link on the Settings page from your phone, on the same Wi-Fi.")
    server = uvicorn.Server(uvicorn.Config(app, host=host, port=args.port, log_config=None, **SERVER))

    def quit_app() -> None:
        server.should_exit = True

    app.state.stop = quit_app  # for the Settings page, once it has put the version before back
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
    if installed.replaced is not None:
        try:  # the page that asked waits for it, and an update is not what was asked
            installed.start_replaced([*argv, "--no-update", "--no-browser"])
        except OSError as exc:
            print(f"The version before does not start ({exc}): launch AutoTFT.exe again, this one is back.")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
