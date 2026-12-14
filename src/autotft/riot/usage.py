"""How AutoTFT uses the Riot API key: requests per day and per host, rate-limit answers by type
(application, method, service), errors. Saved in api_usage.json for the Data page; it holds no
key, no player name and no game data."""

from __future__ import annotations

import json
import os
import threading
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

KEEP_DAYS = 14
FIELDS = (
    "requests", "ok", "not_found", "rate_limited_application", "rate_limited_method",
    "rate_limited_service", "server_errors", "other_errors", "network_errors",
)
_LOCK = threading.Lock()


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def limit_kind(limit_type: str | None) -> str:
    """Riot's ``X-Rate-Limit-Type``: ``application`` and ``method`` are this key's limits; ``service``
    (or no header) is the service behind the endpoint, shared by every key."""
    kind = (limit_type or "").strip().lower()
    return kind if kind in ("application", "method") else "service"


class ApiUsage:
    """Counters of one run, added to the saved file when the client closes."""

    def __init__(self, today=_today):
        self._today = today
        self.counts: dict[tuple[str, str], Counter] = defaultdict(Counter)
        self.limits: dict[str, dict] = {}

    def record(self, host: str, status: int, headers=None) -> None:
        row = self.counts[(self._today(), host)]
        if status != 0:
            row["requests"] += 1
        if status == 200:
            row["ok"] += 1
        elif status == 404:
            row["not_found"] += 1
        elif status == 429:
            row[f"rate_limited_{limit_kind((headers or {}).get('X-Rate-Limit-Type'))}"] += 1
        elif status == 0:
            row["network_errors"] += 1
        elif status >= 500:
            row["server_errors"] += 1
        else:
            row["other_errors"] += 1
        if headers is not None and headers.get("X-App-Rate-Limit"):
            self.limits[host] = {
                "limit": headers.get("X-App-Rate-Limit"),
                "count": headers.get("X-App-Rate-Limit-Count"),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }

    def save(self, path: Path) -> None:
        if not self.counts and not self.limits:
            return
        with _LOCK:
            data = load_usage(path)
            days = data["days"]
            for (day, host), row in self.counts.items():
                saved = days.setdefault(day, {}).setdefault(host, {})
                for key, value in row.items():
                    saved[key] = saved.get(key, 0) + value
            data["limits"].update(self.limits)
            oldest = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
            data["days"] = {d: v for d, v in sorted(days.items()) if d >= oldest}
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
            tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
            tmp.replace(path)
        self.counts.clear()
        self.limits.clear()


def load_usage(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {"days": data.get("days") if isinstance(data.get("days"), dict) else {},
            "limits": data.get("limits") if isinstance(data.get("limits"), dict) else {}}


def usage_report(path: Path, days: int = 7) -> dict:
    """The Data page's view: one row per day (newest first) with each host's counters, and totals."""
    data = load_usage(path)
    rows = []
    for day in sorted(data["days"], reverse=True)[:days]:
        hosts = data["days"][day]
        total = Counter()
        for row in hosts.values():
            total.update({k: v for k, v in row.items() if k in FIELDS})
        rows.append({
            "day": day,
            "hosts": [{"host": h.split(".")[0], **{f: r.get(f, 0) for f in FIELDS}} for h, r in sorted(hosts.items())],
            "total": {f: total.get(f, 0) for f in FIELDS},
        })
    limits = [{"host": h.split(".")[0], **v} for h, v in sorted(data["limits"].items())]
    rate_limited = sum(r["total"][f] for r in rows for f in FIELDS if f.startswith("rate_limited"))
    return {"days": rows, "limits": limits, "rate_limited": rate_limited}
