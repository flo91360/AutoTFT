"""AutoTFT's icon in the taskbar's notification area (Windows app): open the page, show or
hide the log window, quit. Without pystray (or off Windows) AutoTFT simply runs without it."""

from __future__ import annotations

import logging
import sys
import threading
import webbrowser
from collections.abc import Callable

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


def icon_image(size: int = 64):
    """A plain badge: a gold hexagon with the letter A, drawn so no image file ships."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    s = size
    hexagon = [(s * 0.5, s * 0.03), (s * 0.93, s * 0.27), (s * 0.93, s * 0.73), (s * 0.5, s * 0.97),
               (s * 0.07, s * 0.73), (s * 0.07, s * 0.27)]
    draw.polygon(hexagon, fill=(212, 167, 44, 255), outline=(40, 30, 10, 255))
    draw.line([(s * 0.3, s * 0.75), (s * 0.5, s * 0.22), (s * 0.7, s * 0.75)], fill=(20, 20, 30, 255), width=max(2, s // 10))
    draw.line([(s * 0.38, s * 0.55), (s * 0.62, s * 0.55)], fill=(20, 20, 30, 255), width=max(2, s // 12))
    return image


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
