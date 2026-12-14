"""Fail when a Riot API key is about to be committed.

Riot keys look like ``RGAPI-`` followed by a UUID. Placeholders (``RGAPI-xxxxxxxx-...``,
``RGAPI-test``) pass. Run by the tests on every pull request, and usable as a Git hook:

    git config core.hooksPath scripts/hooks
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

RIOT_KEY = re.compile(r"RGAPI-[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE)


def tracked_files(root: Path, *, staged: bool = False) -> list[Path]:
    args = ["git", "diff", "--cached", "--name-only", "--diff-filter=ACM"] if staged else ["git", "ls-files"]
    out = subprocess.run(args, cwd=root, capture_output=True, text=True, check=True).stdout
    return [root / line for line in out.splitlines() if line]


def find_keys(paths: list[Path]) -> list[str]:
    found = []
    for path in paths:
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if RIOT_KEY.search(line):
                found.append(f"{path}:{number}")
    return found


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    root = Path(subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=True).stdout.strip())
    found = find_keys(tracked_files(root, staged="--staged" in argv))
    for place in found:
        print(f"Riot API key found: {place}. Keep it in .env or the Settings page, never in Git.", file=sys.stderr)
    return 1 if found else 0


if __name__ == "__main__":
    raise SystemExit(main())
