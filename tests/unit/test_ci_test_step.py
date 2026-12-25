"""The CI `Test` step runs the acceptance file of every unit ever ticked in docs/PROGRESS.md, so a
failure planted in the file of a unit ticked only in a former commit (unticked now) must still fail
the step. Regression for `sort -un`: its whole-line numeric key made distinct units of one phase
compare equal (`1 1` and `1 2` both parse as 1), so `-u` kept only one unit per phase."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from conftest import ci_step_env, git_run, init_git_repo

CI_WORKFLOW = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "ci.yml"
# Phase 1 with U1 and U2 ticked; the next commit unticks U2, whose file keeps a passing and a planted
# failing test. The broken sort keyed both pairs to 1, keeping only U1's file.
U2_FILE = ("def test_u2_passes():\n    assert True\n\n\n"
           "def test_u2_planted():\n    assert False, 'planted failure in the historically ticked unit'\n")


def _run_test_step(repo: Path, tmp_path: Path) -> subprocess.CompletedProcess[str]:
    """Run the workflow's real `Test` step in `repo` the way GitHub Actions runs it (bash -eo pipefail)."""
    steps = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["check"]["steps"]
    run = next(s["run"] for s in steps if s.get("name") == "Test")
    assert "${{" not in run, "this simulator does not expand GitHub Actions expressions"
    (bindir := tmp_path / "bin").mkdir()  # stand in for setup-python: the step calls `python -m pytest`
    python = bindir / "python"  # not a symlink: that would drop a venv interpreter's pyvenv.cfg
    python.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n', encoding="utf-8")
    python.chmod(0o755)
    (script := tmp_path / "test-step.sh").write_text(run, encoding="utf-8")
    env = ci_step_env("PYTEST", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE")
    env.update(PATH=f"{bindir}{os.pathsep}{env['PATH']}", PYTEST_ADDOPTS="", GIT_CONFIG_NOSYSTEM="1")
    return subprocess.run(["bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)], cwd=repo,
                          env=env, capture_output=True, text=True, timeout=300)


def test_a_historically_ticked_units_planted_failure_fails_the_test_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = init_git_repo(tmp_path / "repo", files={
        "docs/PROGRESS.md": "- [x] P1.U1 always ticked\n- [x] P1.U2 ticked only in the former commit\n",
        "tests/acceptance/phase1/test_u1_unit.py": "def test_u1_passes():\n    assert True\n",
        "tests/acceptance/phase1/test_u2_unit.py": U2_FILE,
    })
    (repo / "docs/PROGRESS.md").write_text(
        "- [x] P1.U1 always ticked\n- [ ] P1.U2 ticked only in the former commit\n", encoding="utf-8")
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", "untick U2")
    startup = tmp_path / "local-startup.sh"
    startup.write_text("exit 93\n", encoding="utf-8")
    monkeypatch.setenv("BASH_ENV", str(startup))
    proc = _run_test_step(repo, tmp_path)
    out = proc.stdout + proc.stderr
    # Inclusion, not nodeid order: `1 failed, 2 passed` shows both units' files ran. The failed
    # node is asserted as pytest actually prints it under the step's `-q -rs`: the FAILURES header
    # names the test, the traceback its file (the `FAILED <nodeid>` summary line would need -rf,
    # which the step does not pass) - never a `:line` position, which edits to the planted file
    # would silently break.
    assert proc.returncode != 0, out
    assert "tests/acceptance/phase1/test_u2_unit.py" in out, out
    assert "test_u2_planted" in out, out
    assert "AssertionError: planted failure in the historically ticked unit" in out, out
    assert "1 failed, 2 passed" in out, out


def _qualify_heredocs() -> list[str]:
    """Every `python - ... <<'PY'` heredoc body of the Qualify OCI step, verbatim."""
    steps = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["check"]["steps"]
    run = next(s["run"] for s in steps if s.get("name", "").startswith("Qualify the OCI"))
    bodies, current = [], None
    for line in run.splitlines():
        if "<<'PY'" in line:
            current = []
        elif line.strip() == "PY":
            if current is not None:
                bodies.append("\n".join(current))
            current = None
        elif current is not None:
            current.append(line)
    assert bodies, "the Qualify step must still contain at least one python heredoc"
    return bodies


def test_the_qualify_step_heredocs_index_only_arguments_actually_passed() -> None:
    """Regression (PR49 CI red): the preflight diagnostic heredoc took one argument
    (`python - "$diag_dir"`) but indexed `sys.argv[2]`, so the whole Qualify step died
    with an IndexError before the mandatory live controls could run. Every heredoc of
    that step must only index `sys.argv` positions that exist at its call site: each
    extracted body is executed with exactly the arguments its `python -` line passes
    (here, the same count, with a stand-in for each), so an off-the-end index raises
    IndexError into this test instead of failing a hosted run."""
    steps = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))["jobs"]["check"]["steps"]
    run = next(s["run"] for s in steps if s.get("name", "").startswith("Qualify the OCI"))
    calls = [line for line in run.splitlines() if "<<'PY'" in line]
    for call, body in zip(calls, _qualify_heredocs(), strict=False):
        argv = call.split()
        # tokens after `python -`, excluding the heredoc marker itself
        passed = sum(1 for token in argv[2:] if token != "-" and "<<'PY'" not in token)
        # The body is parsed for the highest sys.argv index it uses, which must
        # stay within the count the call site actually passes.
        import re as _re
        used = [int(n) for n in _re.findall(r"sys\.argv\[(\d+)\]", body)]
        assert not used or max(used) <= passed, (
            f"heredoc `{call.strip()}` passes {passed} argument(s) but indexes "
            f"sys.argv[{max(used)}]: IndexError before the mandatory controls")
