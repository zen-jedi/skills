"""The CI workflow's `Test` step runs every ticked unit's acceptance file, in numeric phase-and-unit order.

Regression for `sort -un` on the `phase unit` pairs: its whole-line numeric key made distinct units of one
phase compare equal (`1 2` and `1 10` both numerically equal), so `-u` silently dropped all but one of a
phase's units from the run. Units ticked only in past `docs/PROGRESS.md` revisions must keep running too.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import yaml

from conftest import git_run, init_git_repo

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"

# One phase with two currently ticked units (U2, U10) and one ticked only in the former commit (U3):
# lexicographic unit order would run U10 first, and a bad dedup drops units of the same phase entirely.
PROGRESS_FORMER = """# Progress

## Phase 1

- [x] P1.U2 Formerly and currently ticked
- [x] P1.U3 Ticked only in the former commit
"""

PROGRESS_CURRENT = """# Progress

## Phase 1

- [x] P1.U2 Formerly and currently ticked
- [ ] P1.U3 Ticked only in the former commit
- [x] P1.U10 Currently ticked, lexicographically before U2
"""

ACCEPTANCE_TEST = (
    "import os\n"
    "\n"
    "\n"
    "def test_ran():\n"
    '    with open(os.environ["ORDER_LOG"], "a", encoding="utf-8") as fh:\n'
    '        fh.write("{unit}\\n")\n'
    "    assert {assertion}\n"
)


def _run_test_step(repo: Path, tmp_path: Path, order_log: Path) -> subprocess.CompletedProcess[str]:
    """Run the workflow's real `Test` step in `repo`, the way GitHub Actions runs it (bash -eo pipefail)."""
    steps = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["check"]["steps"]
    run = next(s["run"] for s in steps if s.get("name") == "Test")
    assert "${{" not in run, "this simulator does not expand GitHub Actions expressions"
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    python = bindir / "python"  # the step calls `python -m pytest`; stand in for setup-python
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    script = tmp_path / "test-step.sh"
    script.write_text(run, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST")}
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(key, None)
    env.update(PATH=f"{bindir}{os.pathsep}{env['PATH']}", PYTEST_ADDOPTS="", ORDER_LOG=str(order_log),
               GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=repo,
                          env=env, capture_output=True, text=True, timeout=300)


def test_ticked_acceptance_files_run_in_numeric_order_and_failures_propagate(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={
        "docs/PROGRESS.md": PROGRESS_FORMER,
        "tests/test_base.py": "def test_base():\n    assert True\n",
        "tests/acceptance/phase1/test_u2_unit.py": ACCEPTANCE_TEST.format(unit="u2", assertion="True"),
        "tests/acceptance/phase1/test_u3_unit.py": ACCEPTANCE_TEST.format(unit="u3", assertion="True"),
    })
    for rel, text in {
        "docs/PROGRESS.md": PROGRESS_CURRENT,
        "tests/acceptance/phase1/test_u10_unit.py": ACCEPTANCE_TEST.format(unit="u10", assertion="True"),
    }.items():
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "untick U3, tick U10")

    order_log = tmp_path / "order.log"
    passing = _run_test_step(repo, tmp_path, order_log)
    assert passing.returncode == 0, passing.stdout + passing.stderr
    assert order_log.read_text(encoding="utf-8").split() == ["u2", "u3", "u10"], (
        "every ticked or historically ticked unit's acceptance file must run, ordered by numeric unit"
        f" within its phase; ran: {order_log.read_text(encoding='utf-8').split()!r}"
    )

    # A failing assertion planted in the formerly ticked unit's file must fail the whole Test step.
    (repo / "tests/acceptance/phase1/test_u2_unit.py").write_text(
        ACCEPTANCE_TEST.format(unit="u2", assertion='False, "planted regression failure"'), encoding="utf-8")
    failing = _run_test_step(repo, tmp_path, order_log)
    assert failing.returncode != 0, failing.stdout + failing.stderr
    assert "planted regression failure" in failing.stdout + failing.stderr, failing.stdout + failing.stderr
