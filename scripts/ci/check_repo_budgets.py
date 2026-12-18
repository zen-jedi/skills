"""Check the shipped repository's tighter limits without changing the public validate contract."""

from __future__ import annotations

import json
import sys
from pathlib import Path

README = Path("scripts/lib/README.md")
GUARD = Path("scripts/lib/guard.py")
CEILING = 8700
MAX_WORDS = 8265
MAX_LINES = 2433


def check(report: dict) -> None:
    if (report["ok"] is not True or report["strict"] is not True or report["schema_version"] != "1.0"
            or type(report["exit_code"]) is not int or report["exit_code"] != 0
            or report["errors"] != [] or report["warnings"] != []):
        raise ValueError("expected a clean strict validate report")

    budget = report["doc_budgets"][README.as_posix()]
    words = len(README.read_text(encoding="utf-8").split())
    remaining = CEILING - words
    expected = {
        "words": words, "ceiling": CEILING, "headroom_words": remaining,
        "headroom": round(remaining / CEILING, 4), "headroom_pct": round(remaining / CEILING * 100, 2),
    }
    for key, value in expected.items():
        if type(budget[key]) is not type(value) or budget[key] != value:
            raise ValueError(f"{README}: inconsistent {key}, expected {value}")

    lines = len(GUARD.read_text(encoding="utf-8").splitlines())
    if not 0 < words <= MAX_WORDS or not 0 < lines <= MAX_LINES:
        raise ValueError(f"{README}: {words} words (limit {MAX_WORDS}), {GUARD}: {lines} lines (limit {MAX_LINES})")


if __name__ == "__main__":
    try:
        check(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        sys.exit(f"Repository budget check failed: {exc}")
