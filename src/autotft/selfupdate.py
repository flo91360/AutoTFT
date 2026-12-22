"""Update AutoTFT.exe in place from the repository's GitHub Release, and go back when needed.

Each push to main publishes ``AutoTFT.exe`` as the ``app-latest`` release once the tests pass, built
from that commit. The exe knows the commit it was built from (``autotft/_build.py``, written by the
build), so at launch it asks GitHub which commit the release was built from. When they
differ, it offers to update: it downloads the new exe next to the running one, checks it is whole,
starts it once to see that it runs on this computer (``--check``, on an empty folder), keeps a copy of
itself, swaps the two files (Windows lets a running exe be renamed, not overwritten) and restarts.

The version used before stays in ``%LOCALAPPDATA%\\AutoTFT\\previous``. The Settings page puts it back
in one click; the version left is then not offered again, only the next one.

Settings and data live in ``%LOCALAPPDATA%\\AutoTFT``, apart from the exe, so an update
keeps the Riot API key, the settings and the match database as they are.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import httpx

from autotft.config import load_dotenv, save_dotenv

log = logging.getLogger(__name__)

REPO = "flo91360/AutoTFT"
RELEASE_TAG = "app-latest"
ASSET_NAME = "AutoTFT.exe"
RELEASE_API = f"https://api.github.com/repos/{REPO}/releases/tags/{RELEASE_TAG}"
RELEASES_PAGE = f"https://github.com/{REPO}/releases"  # the last builds, each under its own tag
SKIP = "AUTOTFT_SKIP_BUILD"  # in the settings file: the build this computer does not want
CHECK_TIMEOUT = 180.0  # seconds a new version has to show that it starts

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


@dataclass
class Previous:
    """The version used before this one, kept on this computer."""

    build: str
    exe: Path
    until: datetime  # when this computer left it


def frozen_exe() -> Path | None:
    """The running AutoTFT.exe, or None when AutoTFT runs from Python."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    return None


def same_build(one: str | None, other: str | None) -> bool:
    """Whether two commits are the same one, either of them possibly shortened."""
    return bool(one and other) and (one.startswith(other) or other.startswith(one))


@dataclass
class Installed:
    """The AutoTFT.exe of this computer: the running version, and the one used before it.

    From Python (``exe`` or ``build`` missing) there is nothing to update, nor to go back to."""

    home: Path
    exe: Path | None = field(default_factory=frozen_exe)
    build: str | None = BUILD_COMMIT
    replaced: Path | None = None  # where the running exe was moved, once another took its place

    @property
    def is_app(self) -> bool:
        return bool(self.exe and self.build)

    @property
    def folder(self) -> Path:
        return self.home / "previous"

    @property
    def new(self) -> Path:
        """Where the next version is written, beside the running one."""
        return self.exe.with_name(f"{self.exe.stem}-new.exe")

    @property
    def previous(self) -> Previous | None:
        if not self.is_app:
            return None
        kept = [(path.stem.removeprefix("AutoTFT-"), path) for path in self.folder.glob("AutoTFT-*.exe")]
        found = [
            Previous(build, path, datetime.fromtimestamp(path.stat().st_mtime))
            for build, path in kept if not same_build(build, self.build)
        ]
        return max(found, key=lambda p: p.until, default=None)

    @property
    def skipped(self) -> str | None:
        """The build that is not offered here: one left for the version before it, or one that did not start."""
        return load_dotenv(self.home / "settings.env").get(SKIP)

    def skip(self, build: str | None) -> None:
        if build or self.skipped:
            save_dotenv(self.home / "settings.env", {SKIP: build[:7] if build else None})

    def wants(self, release: Release) -> bool:
        return is_newer(release, self.build) and not same_build(release.commit, self.skipped)

    def swap(self) -> None:
        """Keep a copy of the running version, then put the exe waiting at ``new`` in its place."""
        self.folder.mkdir(parents=True, exist_ok=True)
        part = self.folder / "copy.part"
        shutil.copyfile(self.exe, part)
        part.replace(self.folder / f"AutoTFT-{self.build[:7]}.exe")
        self.replaced = install(self.exe, self.new)

    def go_back(self) -> Previous:
        """Put the version used before in this one's place; ``start_replaced`` then starts it. This one
        is kept in turn, and not offered again."""
        before = self.previous
        if before is None:
            raise FileNotFoundError("the version before this one is not on this computer")
        if self.replaced is None:  # not done yet by a first click
            shutil.copyfile(before.exe, self.new)
            self.swap()
            self.skip(None if same_build(before.build, self.skipped) else self.build)
        return before

    def start_replaced(self, argv: list[str]) -> None:
        """Start the exe that took this one's place; if Windows refuses, this one takes it back."""
        try:
            restart(self.exe, argv)
        except OSError:
            self.replaced.replace(self.exe)
            self.replaced = None
            raise

    def cleanup(self) -> None:
        """At launch: remove what the last change of version left beside the exe (the old one could not
        be deleted while it ran), and all the versions kept but the last."""
        if not self.is_app:
            return
        kept = self.previous
        leftovers = [self.exe.with_name(self.exe.name + ".old"), self.exe.with_name(self.exe.name + ".new"), self.new]
        for path in (*leftovers, *(self.folder.iterdir() if self.folder.is_dir() else ())):
            if kept is None or path != kept.exe:
                _discard(path)


def _discard(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:  # still in use: next time
        pass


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
    return bool(current) and not same_build(release.commit, current)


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


def _environment(**more: str) -> dict[str, str]:
    """For an AutoTFT.exe started from another: PyInstaller must unpack it afresh, not reuse our files."""
    return {**os.environ, "PYINSTALLER_RESET_ENVIRONMENT": "1", **more}


def start_problem(exe: Path, timeout: float = CHECK_TIMEOUT) -> str | None:
    """Why this AutoTFT.exe does not run on this computer, or ``None`` when it does: it starts, shows its
    pages to itself on an empty data folder and stops. No answer in time (a slow computer, an antivirus
    reading it) is not held against it."""
    with tempfile.TemporaryDirectory(prefix="autotft-check-", ignore_cleanup_errors=True) as home:
        report = Path(home) / "check.txt"
        try:
            with report.open("wb") as out:
                done = subprocess.run(
                    [str(exe), "--check"], stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                    env=_environment(AUTOTFT_HOME=home, AUTOTFT_DATA_DIR=str(Path(home) / "data")),
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=timeout,
                )
        except subprocess.TimeoutExpired:
            return None
        except OSError as exc:  # Windows does not run it at all
            return str(exc)
        if done.returncode == 0:
            return None
        lines = report.read_text(encoding="utf-8", errors="replace").splitlines()
    said = [line.strip() for line in lines if line.strip() and not line.startswith("[PYI-")]  # the launcher's own
    return said[-1] if said else f"it stopped with code {done.returncode}"


def restart(exe: Path, argv: list[str]) -> None:
    """Start the new exe in its own window; the caller then exits."""
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    subprocess.Popen([str(exe), *argv], env=_environment(), creationflags=flags, close_fds=True)


def newer_release(installed: Installed) -> Release | None:
    """The published release when it is newer than this exe; None otherwise, or on any failure."""
    if not installed.is_app:
        return None
    try:
        with httpx.Client(timeout=10.0, headers={"User-Agent": "AutoTFT-updater"}) as client:
            release = latest_release(client)
    except (httpx.HTTPError, ValueError):
        return None
    return release if release is not None and installed.wants(release) else None


def ask(question: str, default: bool = True) -> bool:
    """Yes or no in AutoTFT's window; Enter takes ``default``, a closed window is a no."""
    try:
        answer = input(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer in ("y", "yes", "o", "oui") if answer else default


def ask_nobody(_question: str, default: bool = True) -> bool:
    """Hidden, nobody can answer: do what Enter does."""
    return default


def offer_update(installed: Installed, argv: list[str], *, client: httpx.Client | None = None,
                 confirm=ask, before_install=None) -> bool:
    """At launch: if a newer AutoTFT.exe is published, offer it. True when the new one was started.

    Any failure (offline, GitHub down, a bad download) is reported and AutoTFT starts as it is.
    ``before_install(build)`` runs first (the data backup); when it returns False, nothing changes.
    """
    if not installed.is_app:
        return False
    current = installed.build[:7]
    own_client = client is None
    client = client or httpx.Client(timeout=httpx.Timeout(10.0, read=60.0), headers={"User-Agent": "AutoTFT-updater"})
    try:
        print(f"Looking for a newer AutoTFT (this one is build {current})...", flush=True)
        release = latest_release(client)
        if release is None or not is_newer(release, installed.build):
            print("AutoTFT is up to date.")
            return False
        if not installed.wants(release):
            print(f"Build {release.short} is not for this computer (see About on the Settings page): "
                  "the next one will be offered.")
            return False
        print(f"A new version of AutoTFT is available (build {release.short} of {release.published_at}; "
              f"this one is {current}).")
        if not confirm("Update now? Your settings and data are kept. [Y/n] "):
            print("Starting this version. You will be asked again next time.")
            return False
        if before_install is not None and not before_install(release.short):
            return False
        print(f"Downloading {ASSET_NAME}...")
        download(client, release, installed.new)
        print("Checking that it runs on this computer...", flush=True)
        problem = start_problem(installed.new)
        if problem:
            print(f"The new version does not start here: {problem}")
        if problem and not confirm("Install it anyway? [y/N] ", False):
            installed.skip(release.commit)
            _discard(installed.new)
            print("You keep this version. The next one will be offered.")
            return False
        installed.swap()
        installed.skip(None)
        print("AutoTFT is updated. Restarting...")
        installed.start_replaced(argv)
        return True
    except (httpx.HTTPError, OSError, ValueError) as exc:
        print(f"Could not update AutoTFT ({exc}). Starting this version.")
        _discard(installed.new)
        return False
    finally:
        if own_client:
            client.close()
