"""Start AutoTFT.exe with Windows: a value under the user's Run key, no admin rights needed.

The exe then starts with ``--background``: no browser, its window hidden, an icon in the
taskbar's notification area. Only for the Windows app (a frozen AutoTFT.exe).
"""

from __future__ import annotations

import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE = "AutoTFT"
BACKGROUND = "--background"


def available() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def command(exe: Path) -> str:
    return f'"{exe}" {BACKGROUND}'


def _key(write: bool = False):
    import winreg

    access = winreg.KEY_READ | (winreg.KEY_SET_VALUE if write else 0)
    return winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, access)


def is_enabled() -> bool:
    if not available():
        return False
    import winreg

    try:
        with _key() as key:
            value, _ = winreg.QueryValueEx(key, VALUE)
    except OSError:
        return False
    return BACKGROUND in str(value)


def set_enabled(enabled: bool, exe: Path | None = None) -> bool:
    """Add or remove the Run value; ``True`` when the change was made."""
    if not available():
        return False
    import winreg

    exe = exe or Path(sys.executable).resolve()
    try:
        with _key(write=True) as key:
            if enabled:
                winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, command(exe))
            else:
                try:
                    winreg.DeleteValue(key, VALUE)
                except FileNotFoundError:
                    pass
    except OSError:
        return False
    return True
