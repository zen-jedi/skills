#!/usr/bin/env python3
"""Parse the F12 qualification node from a real pytest JUnit report.

Run by `.github/workflows/f12-browser.yml` after the exact node
`tests/unit/test_service_profiles.py::test_browser_driver_render_runs_where_a_qualified_engine_is_pinned`
has run on the real pinned engine. The report is parsed with the product's own JUnit
model (`scripts/lib/junit.py`), the same code `guard --mode ci` uses: the node must be present
exactly once, executed (not skipped), and the whole run must report zero failures and
zero errors. A missing report, a missing node, a skip or any failure fails the job.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = next(p for p in Path(__file__).resolve().parents if (p / "scripts/lcb.py").is_file())
sys.path.insert(0, str(ROOT / "scripts"))

from lib.junit import (  # noqa: E402
    JUnitReportError,
    _load_suites,
    executed_tests,
    node_id_is,
)

NODE_FILE = "tests/unit/test_service_profiles.py"
NODE_NAME = "test_browser_driver_render_runs_where_a_qualified_engine_is_pinned"


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: f12_browser_node.py REPORT.xml", file=sys.stderr)
        return 2
    report = Path(argv[1])
    try:
        suites = _load_suites(report)
        executed = executed_tests(report)
    except JUnitReportError as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    cases = []
    for suite in suites:
        for case in suite.iter("testcase"):
            if (case.get("file") or "") == NODE_FILE and node_id_is(case.get("name") or "", NODE_NAME):
                cases.append(case)
    if len(cases) != 1:
        print(f"::error::expected exactly one {NODE_FILE}::{NODE_NAME} case, found {len(cases)}", file=sys.stderr)
        return 1
    case = cases[0]
    if case.find("skipped") is not None:
        print(f"::error::{NODE_NAME} skipped on a runner with a qualified pinned engine", file=sys.stderr)
        return 1
    if case.find("failure") is not None or case.find("error") is not None:
        print(f"::error::{NODE_NAME} did not pass", file=sys.stderr)
        return 1
    total = sum(int(suite.get("tests", 0)) for suite in suites)
    failures = sum(int(suite.get("failures", 0)) for suite in suites)
    errors = sum(int(suite.get("errors", 0)) for suite in suites)
    skipped = sum(int(suite.get("skipped", 0)) for suite in suites)
    print({"node": f"{NODE_FILE}::{NODE_NAME}", "cases": len(cases), "executed": executed,
           "total": total, "failures": failures, "errors": errors, "skipped": skipped,
           "verdict": "passed" if executed == 1 and failures == errors == skipped == 0 else "failed"})
    return 0 if executed == 1 and failures == errors == skipped == 0 else 1


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="f12-node-"):  # keep stdlib paths predictable
        sys.exit(main(sys.argv))
