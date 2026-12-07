"""Client-side rate limiting for the Riot API.

Riot enforces limits per API key and per host: an *application* limit (20 requests
per second and 100 per 2 minutes for development and personal keys) and *method*
limits per endpoint. Both are announced in response headers, which this limiter
reads so it adapts to the key it runs with. A 429 answer blocks the host for the
``Retry-After`` delay.
"""

from __future__ import annotations

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable, Iterable, Mapping

DEFAULT_APP_LIMITS: tuple[tuple[int, float], ...] = ((20, 1.0), (100, 120.0))
# Riot counts a request when it arrives; a small margin keeps us clear of the edge.
WINDOW_MARGIN = 1.05


def parse_limit_header(value: str | None) -> list[tuple[int, float]]:
    """``"20:1,100:120"`` -> ``[(20, 1.0), (100, 120.0)]``. Malformed parts are ignored."""
    limits: list[tuple[int, float]] = []
    for part in (value or "").split(","):
        count, _, window = part.strip().partition(":")
        if count.isdigit() and window.replace(".", "", 1).isdigit() and int(count) > 0:
            limits.append((int(count), float(window)))
    return limits


class _Windows:
    """Sliding windows sharing one history of request timestamps."""

    def __init__(self, limits: Iterable[tuple[int, float]]):
        self.limits = list(limits)
        self.history: deque[float] = deque()

    def wait_time(self, now: float) -> float:
        if not self.limits:
            return 0.0
        horizon = max(window for _, window in self.limits) * WINDOW_MARGIN
        while self.history and self.history[0] <= now - horizon:
            self.history.popleft()
        wait = 0.0
        for count, window in self.limits:
            span = window * WINDOW_MARGIN
            recent = [t for t in self.history if t > now - span]
            if len(recent) >= count:
                wait = max(wait, recent[-count] + span - now)
        return wait

    def record(self, now: float) -> None:
        self.history.append(now)


class RateLimiter:
    def __init__(
        self,
        app_limits: Iterable[tuple[int, float]] = DEFAULT_APP_LIMITS,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._app = _Windows(app_limits)
        self._methods: dict[str, _Windows] = {}
        self._blocked_until = 0.0
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()

    async def acquire(self, method: str | None = None) -> None:
        while True:
            async with self._lock:
                now = self._clock()
                method_windows = self._methods.get(method) if method else None
                wait = self._blocked_until - now
                if wait <= 0:
                    wait = self._app.wait_time(now)
                    if method_windows is not None:
                        wait = max(wait, method_windows.wait_time(now))
                if wait <= 0:
                    self._app.record(now)
                    if method_windows is not None:
                        method_windows.record(now)
                    return
            await self._sleep(wait)

    def update_from_headers(self, headers: Mapping[str, str], method: str | None = None) -> None:
        app_limits = parse_limit_header(headers.get("X-App-Rate-Limit"))
        if app_limits:
            self._app.limits = app_limits
        method_limits = parse_limit_header(headers.get("X-Method-Rate-Limit"))
        if method and method_limits:
            windows = self._methods.get(method)
            if windows is None:
                # The request that brought these headers already counts against the limit.
                windows = self._methods[method] = _Windows(method_limits)
                windows.record(self._clock())
            else:
                windows.limits = method_limits

    def block_for(self, seconds: float) -> None:
        self._blocked_until = max(self._blocked_until, self._clock() + max(seconds, 0.0))
