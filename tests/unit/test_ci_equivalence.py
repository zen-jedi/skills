"""Exercise the exact comparison CLI with successful and corrupted controller journals."""

import json
import subprocess
import sys

import pytest
import yaml

from conftest import REPO_ROOT

COMPARE = REPO_ROOT / "scripts/ci/compare_pytest_results.py"


def journal(parallel):
    rows = []
    for name in ("ordinary", "skip", "xfail", "xpass"):
        for phase in ("setup", "call", "teardown"):
            if name == "skip" and phase == "call":
                continue
            row = {"nodeid": f"suite.py::test_{name}", "phase": phase, "outcome": "passed",
                   "duration": 1.2 if parallel else 0, "worker": "gw0" if parallel else "controller"}
            if name == "skip" and phase == "setup":
                row.update(outcome="skipped", reason="Skipped: no fixture")
            if name in {"xfail", "xpass"} and phase == "call":
                row.update(outcome="skipped" if name == "xfail" else "passed", wasxfail="known issue")
            rows.append(row)
    return {"collected": 4, "exitstatus": 0, "reports": rows[::-1] if parallel else rows}


def compare(tmp_path, left, right):
    paths = [tmp_path / name for name in ("serial.json", "parallel.json")]
    for path, data in zip(paths, (left, right), strict=True):
        path.write_text(json.dumps(data))
    return subprocess.run([sys.executable, "-I", str(COMPARE), *paths], text=True, capture_output=True)


def test_compare_modes_ignores_scheduling_and_elapsed_time(tmp_path):
    result = compare(tmp_path, journal(False), journal(True))
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout) == {"tests": 4, "phases": 11}
    steps = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_bytes())["jobs"]["check"]["steps"]
    step = next(step for step in steps if COMPARE.name in step.get("run", ""))
    assert "-n 0" in step["run"] and "-n 2" in step["run"] and not step.get("continue-on-error")


@pytest.mark.parametrize("defect", [
    "empty", "duplicate", "missing", "id", "wrong_count", "boolean", "failure", "skip_reason", "xpass",
    "xfail", "same_mode", "bad_phase", "lost_call", "unknown_outcome", "exit", "no_reason", "bad_duration",
])
def test_compare_modes_fails_closed(tmp_path, defect):
    left, right = journal(False), journal(True)
    rows = left["reports"]
    if defect == "empty":
        for data in (left, right):
            data.update(collected=0, reports=[])
    elif defect == "duplicate":
        rows.append(rows[0])
    elif defect == "missing":
        rows.pop()
    elif defect == "id":
        for row in rows[:3]:
            row["nodeid"] += "[changed]"
    elif defect == "wrong_count":
        left["collected"] += 1
    elif defect == "boolean":
        left["exitstatus"] = False
    elif defect == "failure":
        rows[1]["outcome"] = "failed"
    elif defect == "skip_reason":
        rows[3]["reason"] = "Skipped: new reason"
    elif defect == "xpass":
        rows[9].pop("wasxfail")
    elif defect == "xfail":
        rows[6]["wasxfail"] = "another issue"
    elif defect == "same_mode":
        right = left
    elif defect == "bad_phase":
        rows[2]["phase"] = "collect"
    elif defect == "lost_call":
        for data in (left, right):
            data["reports"] = [r for r in data["reports"] if not (
                r["phase"] == "call" and r["nodeid"].endswith("ordinary"))]
    elif defect == "unknown_outcome":
        rows[0]["outcome"] = "missing"
    elif defect == "exit":
        right["exitstatus"] = 1
    elif defect == "no_reason":
        rows[3].pop("reason")
    else:
        rows[2]["duration"] = -1
    result = compare(tmp_path, left, right)
    assert result.returncode == 1 and "Traceback" not in result.stderr
