"""Run the real Test step and check the report independently of pytest's terminal output."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest
import yaml

from conftest import init_git_repo

ROOT = Path(__file__).resolve().parents[2]
SAMPLE = """import os
import pytest

def test_pass():
    assert "LCB_CI_RESULTS" not in os.environ

@pytest.mark.skip(reason="explicit skip")
def test_skip(): pass

@pytest.mark.xfail(reason="known issue")
def test_expected(): assert False

@pytest.mark.xfail(reason="unexpected pass")
def test_recovered(): pass
"""


@pytest.mark.parametrize("failing", [False, True])
def test_test_step_keeps_exact_phase_results_and_exit_status(tmp_path: Path, failing: bool) -> None:
    workflow = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    steps = workflow["jobs"]["check"]["steps"]
    step = next(s for s in steps if s.get("name") == "Test")
    upload = next(s for s in steps if s.get("name") == "Retain test results")
    assert upload["with"]["path"] == step["env"]["LCB_CI_RESULTS"]
    assert upload["with"]["if-no-files-found"] == "error"
    assert "--durations=50" in step["run"]
    source = SAMPLE
    if failing:
        source += '\ndef test_bad(): assert False, "traceback should not be archived"\n'
    repo = init_git_repo(tmp_path / "repo", files={"docs/PROGRESS.md": "", "tests/unit/test_sample.py": source})
    (repo / "scripts/ci").mkdir(parents=True)
    shutil.copyfile(ROOT / "scripts/ci/pytest_results.py", repo / "scripts/ci/pytest_results.py")
    log = tmp_path / "job results.json"
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST", "GIT_"))}
    env.update(PATH=f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}", LCB_CI_RESULTS=str(log),
               TMPDIR=str(tmp_path))
    proc = subprocess.run(["bash", "-eo", "pipefail", "-c", step["run"]], env=env, cwd=repo,
                          capture_output=True, text=True, timeout=90)
    assert proc.returncode == int(failing), proc.stdout + proc.stderr
    text = log.read_text(encoding="utf-8")
    assert "traceback should not be archived" not in text
    data = json.loads(text)
    assert data["collected"] == 4 + failing and data["exitstatus"] == proc.returncode
    want = {"pass": "passed", "expected": "skipped", "recovered": "passed"}
    if failing:
        want["bad"] = "failed"
    expected = []
    for name in [*want, "skip"]:
        node = f"tests/unit/test_sample.py::test_{name}"
        expected.append((node, "setup", "skipped" if name == "skip" else "passed"))
        if name in want:
            expected.append((node, "call", want[name]))
        expected.append((node, "teardown", "passed"))
    rows = data["reports"]
    assert Counter((r["nodeid"], r["phase"], r["outcome"]) for r in rows) == Counter(expected)
    assert {r["worker"] for r in rows} == {"gw0", "gw1"}
    assert all(r["duration"] >= 0 for r in rows)
    assert any("explicit skip" in r.get("reason", "") for r in rows)
    assert any("known issue" in r.get("wasxfail", "") for r in rows)
    assert any("unexpected pass" in r.get("wasxfail", "") and r["outcome"] == "passed" for r in rows)
