"""Compare two complete, successful pytest_results journals for one interpreter and selection."""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path


def index(path: Path, *, parallel: bool) -> dict:
    data = json.loads(path.read_bytes())
    count, status, reports = data["collected"], data["exitstatus"], data["reports"]
    if (type(status) is not int or status != 0 or type(count) is not int or count <= 0
            or not isinstance(reports, list) or not reports):
        raise ValueError(f"{path.name}: expected a non-empty successful run")

    tests = {}
    for row in reports:
        node, phase, outcome = row["nodeid"], row["phase"], row["outcome"]
        worker, duration = row["worker"], row["duration"]
        if (not isinstance(node, str) or not node.strip() or phase not in ("setup", "call", "teardown")
                or outcome not in ("passed", "skipped")
                or not re.fullmatch(r"gw[0-9]+" if parallel else "controller", worker)
                or type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0):
            raise ValueError(f"{path.name}: invalid phase or execution mode for {node!r}")
        reason = row.get("wasxfail", row.get("reason"))
        if (("reason" in row and ("wasxfail" in row or outcome != "skipped"))
                or (outcome == "skipped" or "wasxfail" in row) and (not isinstance(reason, str) or not reason)):
            raise ValueError(f"{node!r}: invalid skip or xfail evidence")
        phases = tests.setdefault(node, {})
        if phase in phases:
            raise ValueError(f"{node!r}: duplicate {phase}")
        phases[phase] = (outcome, row.get("reason"), row.get("wasxfail"))

    if len(tests) != count:
        raise ValueError(f"{path.name}: {count} collected but {len(tests)} reported")
    for node, phases in tests.items():
        expected = {"setup", "teardown"}
        if phases.get("setup", (None,))[0] == "passed":
            expected.add("call")
        if phases.keys() != expected:
            raise ValueError(f"{node!r}: incomplete or unexpected phases")
    return tests


def compare(serial: Path, parallel: Path) -> dict[str, int]:
    left, right = index(serial, parallel=False), index(parallel, parallel=True)
    for node in sorted(left.keys() | right.keys()):
        if left.get(node) != right.get(node):
            raise ValueError(f"{node!r}: serial {left.get(node)!r}, xdist {right.get(node)!r}")
    return {"tests": len(left), "phases": sum(map(len, left.values()))}


if __name__ == "__main__":
    try:
        print(json.dumps(compare(Path(sys.argv[1]), Path(sys.argv[2]))))
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError) as exc:
        sys.exit(f"Pytest equivalence failed: {exc}")
