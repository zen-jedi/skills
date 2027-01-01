"""Fail CI on new missing paths, even in a document with pre-existing examples."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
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
    if not result.get("diff_drift") or (not result["ok"] and not result["diff_drift"]["stale_mentions"]):
        sys.stderr.write(proc.stdout)
        raise SystemExit(3)
    return result


def check(report: dict) -> dict:
    drift = report["diff_drift"]
    mentions = drift["stale_mentions"]
    missing_docs = sorted({m["doc"] for m in mentions if m["reason"] == "missing_file"})
    budget: Counter[tuple[str, str]] = Counter()
    if missing_docs:
        # Recheck the same documents at the base with the same parser. Moving a line is
        # harmless, copying the same bad reference to another line or document is not.
        base = drift["base_sha"]
        previous = ground("--diff", f"{base}..{base}", "--docs", *missing_docs)
        budget.update((m["doc"], m["mention"]) for m in previous["diff_drift"]["stale_mentions"]
                      if m["reason"] == "missing_file")
    bad = []
    inherited = 0
    for item in mentions:
        if item["reason"] == "missing_file":
            key = item["doc"], item["mention"]
            if budget[key]:
                budget[key] -= 1
                inherited += 1
                continue
        elif item["doc"] in HISTORICAL_DOCS:
            continue
        elif item["reason"] == "removed_or_renamed_symbol" and item["file"].startswith("tests/"):
            continue  # documents describe no test helpers: `run` or `plan` there is another word
        bad.append(item)
    links = [link for link in report["links"] if not link["ok"] and link["source_file"] not in HISTORICAL_DOCS]
    return {"ok": not (links or bad), "range": drift["base_ref"], "links_checked": len(report["links"]),
            "inherited_missing": inherited, "bad_links": links, "bad_drift": bad}


if __name__ == "__main__":
    result = check(ground(*sys.argv[1:]))
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 3)
