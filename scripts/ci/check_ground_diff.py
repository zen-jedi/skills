"""Fail CI on removed or renamed names that documents still mention, and on broken links."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

LCB = Path(__file__).resolve().parents[1] / "lcb.py"
HISTORICAL_DOCS = {"docs/specs/phase-5-support.md"}


def ground(*args: str) -> dict:
    proc = subprocess.run(
        [sys.executable, str(LCB), "--repo", ".", "ground", *args],
        capture_output=True, text=True,
    )
    if proc.returncode not in (0, 3):
        sys.stderr.write(proc.stderr or proc.stdout)
        raise SystemExit(proc.returncode)
    result = json.loads(proc.stdout)
    explained = result.get("diff_drift") and (
        result["ok"] or result["diff_drift"]["stale_mentions"] or any(not link["ok"] for link in result["links"]))
    if not explained:
        sys.stderr.write(proc.stdout)
        raise SystemExit(3)
    return result


def check(report: dict) -> dict:
    drift = report["diff_drift"]
    # Documents describe no test helpers: `run` or `plan` there is another word.
    bad = [item for item in drift["stale_mentions"]
           if item["doc"] not in HISTORICAL_DOCS and not item["file"].startswith("tests/")]
    links = [link for link in report["links"] if not link["ok"] and link["source_file"] not in HISTORICAL_DOCS]
    return {"ok": not (links or bad), "range": drift["base_ref"], "links_checked": len(report["links"]),
            "bad_links": links, "bad_drift": bad}


if __name__ == "__main__":
    result = check(ground(*sys.argv[1:]))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 3)
