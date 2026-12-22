"""Keep the stats fresh while the web app runs: update now and then every few hours.

Each run re-reads the settings and the ``.env`` file, so a new Riot API key is picked
up without restarting. The outcome goes to ``status.json``, which the web app shows.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

from autotft.riot.client import RiotApiError

log = logging.getLogger(__name__)

KEY_REJECTED = (
    "The Riot API refused the key (HTTP {status}). A development key expires after 24 hours: "
    "paste a new one on the Settings page (or RIOT_API_KEY=... in the .env file) and AutoTFT uses it at once."
)


class _ProgressHandler(logging.Handler):
    """Copies AutoTFT's log lines into the status file while an update runs, a few times a minute."""

    def __init__(self, status: dict, status_path: Path, every: float = 3.0):
        super().__init__(level=logging.INFO)
        self.status, self.status_path, self.every = status, status_path, every
        self._last_write = 0.0

    def emit(self, record: logging.LogRecord) -> None:
        if not record.name.startswith("autotft"):
            return
        try:
            self.status["progress"] = record.getMessage()
            now = time.monotonic()
            if now - self._last_write >= self.every:
                self._last_write = now
                write_status(self.status_path, self.status)
        except Exception:  # progress is a nicety: never break the update for it
            pass


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="seconds") if moment else None


def read_status(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def write_status(path: Path, status: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(path)


class AutoUpdater:
    """Runs ``update`` in a background thread: at start if the data is old, then on a timer."""

    def __init__(
        self,
        run_update: Callable[[], None],
        status_path: Path,
        *,
        interval: timedelta,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        at_start: Callable[[], None] | None = None,
    ):
        self.run_update = run_update
        self.status_path = status_path
        self.interval = interval
        self.clock = clock
        self.at_start = at_start  # run once in the background before the first update is considered
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._live: dict | None = None  # the running update's status, with its latest progress line

    # -- status ------------------------------------------------------------------
    def status(self) -> dict:
        live = self._live
        return dict(live) if live is not None else read_status(self.status_path)

    def last_success(self) -> datetime | None:
        value = self.status().get("last_success")
        try:
            return datetime.fromisoformat(value) if value else None
        except ValueError:
            return None

    def next_run(self) -> datetime | None:
        """When the next update is due; ``None`` if AutoTFT never updated successfully."""
        last = self.last_success()
        return last + self.interval if last else None

    def due(self) -> bool:
        next_run = self.next_run()
        return next_run is None or self.clock() >= next_run

    # -- running -----------------------------------------------------------------
    def run_once(self) -> bool:
        """Run one update now (unless one is already running). Returns ``True`` on success."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            started = self.clock()
            status = self.status()
            status.update(
                state="running",
                last_attempt=_iso(started),
                interval_hours=self.interval / timedelta(hours=1),
                progress="Starting",
            )
            write_status(self.status_path, status)
            self._live = status
            progress = _ProgressHandler(status, self.status_path)
            package_log = logging.getLogger("autotft")
            previous_level = package_log.level
            if package_log.getEffectiveLevel() > logging.INFO:
                package_log.setLevel(logging.INFO)  # the progress lines are INFO
            package_log.addHandler(progress)
            try:
                self.run_update()
            except RiotApiError as exc:
                message = KEY_REJECTED.format(status=exc.status) if exc.status in (401, 403) else str(exc)
                status.update(state="error", error=message)
                log.error("Update failed: %s", message)
            except Exception as exc:  # keep the thread alive whatever happens
                status.update(state="error", error=f"{type(exc).__name__}: {exc}")
                log.exception("Update failed")
            else:
                status.update(state="idle", error=None, last_success=_iso(self.clock()))
            finally:
                package_log.removeHandler(progress)
                package_log.setLevel(previous_level)
                self._live = None
            status.pop("progress", None)
            status["next_run"] = _iso(self.clock() + self.interval)
            write_status(self.status_path, status)
            return status["state"] == "idle"
        finally:
            self._lock.release()

    def trigger(self) -> None:
        """Ask for an update as soon as possible."""
        self._wake.set()

    def _loop(self) -> None:
        if self.at_start is not None:
            try:
                self.at_start()
            except Exception:  # the updates run whatever happens here
                log.exception("Start-up job failed")
        retry_at: datetime | None = None  # after a failure, wait a bit before trying again
        while not self._stop.is_set():
            waiting = retry_at is not None and self.clock() < retry_at
            if self._wake.is_set() or (self.due() and not waiting):
                self._wake.clear()
                ok = self.run_once()
                retry_at = None if ok else self.clock() + min(self.interval, timedelta(minutes=30))
            self._wake.wait(60.0)  # a trigger wakes the loop at once

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="autotft-updater", daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread is not None:
            self._thread.join(timeout)



class Repeater:
    """Runs a small job now and then every ``every`` in a background thread; errors are logged, never fatal."""

    def __init__(self, job: Callable[[], None], every: timedelta, *, name: str = "autotft-repeater"):
        self.job, self.every, self.name = job, every, name
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.job()
            except RiotApiError as exc:
                log.warning("%s: %s", self.name, exc)
            except Exception:
                log.exception("%s failed", self.name)
            self._stop.wait(self.every.total_seconds())

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._loop, name=self.name, daemon=True)
            self._thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)
