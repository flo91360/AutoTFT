"""AutoTFT's icon in the taskbar's notification area (Windows app): open the page, show or
hide the log window, quit. Without pystray (or off Windows) AutoTFT simply runs without it."""

from __future__ import annotations

import logging
import sys
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path

log = logging.getLogger(__name__)
SW_HIDE, SW_SHOW = 0, 5


def console_window() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    return int(ctypes.windll.kernel32.GetConsoleWindow() or 0)


def show_console(show: bool) -> bool:
    """Show or hide AutoTFT's console window; ``False`` when there is none."""
    hwnd = console_window()
    if not hwnd:
        return False
    import ctypes

    ctypes.windll.user32.ShowWindow(hwnd, SW_SHOW if show else SW_HIDE)
    return True


ICON_FILE = Path(__file__).resolve().parent / "web" / "static" / "icon.png"  # also the exe's icon


def icon_image(size: int = 64):
    """AutoTFT's icon (drawn by ``scripts/make_icon.py``) at ``size`` pixels."""
    from PIL import Image

    with Image.open(ICON_FILE) as image:
        return image.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)


def set_console_title(title: str = "AutoTFT") -> bool:
    """Name the log window "AutoTFT" rather than the exe's path; ``False`` off Windows."""
    if sys.platform != "win32":
        return False
    import ctypes

    return bool(ctypes.windll.kernel32.SetConsoleTitleW(title))


def start_tray(url: str, on_quit: Callable[[], None], *, console_visible: bool = True):
    """Show the icon in a background thread; returns it (``.stop()`` removes it), or ``None``."""
    try:
        import pystray
    except Exception as exc:  # not installed, or no desktop to show it on
        log.debug("No tray icon: %s", exc)
        return None
    state = {"visible": console_visible}

    def open_page(icon=None, item=None) -> None:
        webbrowser.open(url)

    def toggle_window(icon=None, item=None) -> None:
        state["visible"] = not state["visible"]
        show_console(state["visible"])

    def quit_app(icon, item=None) -> None:
        icon.stop()
        on_quit()

    menu = pystray.Menu(
        pystray.MenuItem("Open AutoTFT", open_page, default=True),
        pystray.MenuItem("Show the log window", toggle_window, checked=lambda item: state["visible"],
                         visible=bool(console_window())),
        pystray.MenuItem("Quit AutoTFT", quit_app),
    )
    icon = pystray.Icon("AutoTFT", icon_image(), "AutoTFT", menu)
    threading.Thread(target=icon.run, name="autotft-tray", daemon=True).start()
    if getattr(icon, "HAS_NOTIFICATION", False):
        from autotft.notify import set_sink

        set_sink(lambda title, message: icon.notify(message, title))
    return icon
