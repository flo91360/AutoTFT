"""Update AutoTFT.exe in place from the repository's GitHub Release.

Each push to main publishes ``AutoTFT.exe`` as the ``app-latest`` release, built from that
commit. The exe knows the commit it was built from (``autotft/_build.py``, written by the
build), so at launch it asks GitHub which commit the release was built from. When they
differ, it offers to update: it downloads the new exe next to the running one, checks it,
swaps the two files (Windows lets a running exe be renamed, not overwritten) and restarts.

Settings and data live in ``%LOCALAPPDATA%\\AutoTFT``, apart from the exe, so an update
keeps the Riot API key, the settings and the match database as they are.
"""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

REPO = "flo91360/AutoTFT"
RELEASE_TAG = "app-latest"
ASSET_NAME = "AutoTFT.exe"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/tags/{RELEASE_TAG}"

try:
    from autotft._build import COMMIT as BUILD_COMMIT  # written by the Windows app build
except ImportError:  # running from source: no build commit, no self-update
    BUILD_COMMIT = None


@dataclass
class Release:
    commit: str
    published_at: str
    url: str
    size: int
    sha256: str | None

    @property
    def short(self) -> str:
        return self.commit[:7]


def frozen_exe() -> Path | None:
    """The running AutoTFT.exe, or None when AutoTFT runs from Python."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return None


def latest_release(client: httpx.Client) -> Release | None:
    """The published app release, or None when there is none right now (it is being replaced)."""
    response = client.get(RELEASE_API, headers={"Accept": "application/vnd.github+json"})
    if response.status_code == 404:
        return None
    response.raise_for_status()
    data = response.json()
    asset = next((a for a in data.get("assets", []) if a.get("name") == ASSET_NAME), None)
    commit = data.get("target_commitish") or ""
    if asset is None or len(commit) < 7:
        return None
    digest = asset.get("digest") or ""
    return Release(
        commit=commit,
        published_at=(data.get("published_at") or "")[:10],
        url=asset["browser_download_url"],
        size=int(asset.get("size") or 0),
        sha256=digest.removeprefix("sha256:") if digest.startswith("sha256:") else None,
    )


def is_newer(release: Release, current: str | None) -> bool:
    """Releases only come from main, which only moves forward: another commit is a newer one."""
    if not current:
        return False
    return not (release.commit.startswith(current) or current.startswith(release.commit))


def download(client: httpx.Client, release: Release, target: Path) -> None:
    """Download the release's exe to ``target`` and check it is whole and is an exe."""
    digest = hashlib.sha256()
    size = 0
    shown = -1
    with client.stream("GET", release.url, follow_redirects=True) as response:
        response.raise_for_status()
        with target.open("wb") as out:
            for chunk in response.iter_bytes(1 << 16):
                out.write(chunk)
                digest.update(chunk)
                size += len(chunk)
                if release.size:
                    percent = size * 100 // release.size
                    if percent // 10 != shown:
                        shown = percent // 10
                        print(f"  {percent}%", flush=True)
    if release.size and size != release.size:
        raise ValueError(f"incomplete download ({size} of {release.size} bytes)")
    if release.sha256 and digest.hexdigest() != release.sha256.lower():
        raise ValueError("the download does not match the release's checksum")
    with target.open("rb") as check:
        if check.read(2) != b"MZ":
            raise ValueError("the download is not a Windows program")


def install(exe: Path, new: Path) -> Path:
    """Swap the running exe for the new one; returns where the old one was moved."""
    old = exe.with_name(exe.name + ".old")
    old.unlink(missing_ok=True)
    exe.rename(old)  # allowed while it runs, unlike overwriting it
    try:
        new.rename(exe)
    except OSError:
        old.rename(exe)  # put the running version back
        raise
    return old


def cleanup(exe: Path | None = None) -> None:
    """Remove what a previous update left behind (the old exe could not be deleted while it ran)."""
    exe = exe or frozen_exe()
    if exe is None:
        return
    for leftover in (exe.with_name(exe.name + ".old"), exe.with_name(exe.name + ".new")):
        try:
            leftover.unlink(missing_ok=True)
        except OSError:  # still in use: next time
            pass


def restart(exe: Path, argv: list[str]) -> None:
    """Start the new exe in its own window; the caller then exits."""
    env = dict(os.environ)
    # A PyInstaller exe started from another must unpack itself afresh, not reuse our files.
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen([str(exe), *argv], env=env, creationflags=flags, close_fds=True)


def newer_release(current: str | None = None) -> Release | None:
    """The published release when it is newer than this exe; None otherwise, or on any failure."""
    current = current if current is not None else BUILD_COMMIT
    if frozen_exe() is None or not current:
        return None
    try:
        with httpx.Client(timeout=10.0, headers={"User-Agent": "AutoTFT-updater"}) as client:
            release = latest_release(client)
    except (httpx.HTTPError, ValueError):
        return None
    return release if release is not None and is_newer(release, current) else None


def ask(question: str) -> bool:
    try:
        answer = input(question)
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("", "y", "yes", "o", "oui")


def offer_update(argv: list[str], *, client: httpx.Client | None = None, exe: Path | None = None,
                 current: str | None = None, confirm=ask, before_install=None) -> bool:
    """At launch: if a newer AutoTFT.exe is published, offer it. True when the new one was started.

    Any failure (offline, GitHub down, a bad download) is reported and AutoTFT starts as it is.
    ``before_install(build)`` runs first (the data backup); when it returns False, nothing changes.
    """
    exe = exe or frozen_exe()
    current = current if current is not None else BUILD_COMMIT
    if exe is None or not current:
        return False
    own_client = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(10.0, read=60.0), headers={"User-Agent": "AutoTFT-updater"})
    new = exe.with_name(exe.name + ".new")
    try:
        print(f"Looking for a newer AutoTFT (this one is build {current[:7]})...", flush=True)
        release = latest_release(client)
        if release is None or not is_newer(release, current):
            print("AutoTFT is up to date.")
            return False
        print(f"A new version of AutoTFT is available (build {release.short} of {release.published_at}; "
              f"this one is {current[:7]}).")
        if not confirm("Update now? Your settings and data are kept. [Y/n] "):
            print("Starting this version. You will be asked again next time.")
            return False
        if before_install is not None and not before_install(release.short):
            return False
        print(f"Downloading {ASSET_NAME}...")
        download(client, release, new)
        install(exe, new)
        print("AutoTFT is updated. Restarting...")
        restart(exe, argv)
        return True
    except (httpx.HTTPError, OSError, ValueError) as exc:
        print(f"Could not update AutoTFT ({exc}). Starting this version.")
        try:
            new.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    finally:
        if own_client:
            client.close()
