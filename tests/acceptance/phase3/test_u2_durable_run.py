"""P3.U2: the crash hook reaches no command that lcb runs, and the sandbox's deny of the run journal.

`run start|status|resume`, which this unit added, is gone. `project build` keeps the journal: see P5.U4, P6.U2, P8.U1
and `tests/unit/test_build_journal.py`. The points where the hook kills lcb are checked there and in P9.U4; the hook's
gate is checked in `tests/unit/test_run.py`.
"""

from __future__ import annotations

import json
from pathlib import Path

import p3_helpers as h


def test_run_is_gone(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    for operation in ("start", "status", "resume"):
        proc = h.lcb_raw(repo, "run", operation)
        assert proc.returncode == 2 and "invalid choice: 'run'" in proc.stdout + proc.stderr, proc


def test_the_crash_hook_reaches_no_command_lcb_runs(tmp_path: Path) -> None:
    probe = [h.PY, "-c", "import os, sys; sys.exit(1 if {'LCB_CRASH_AT', 'LCB_TEST_HOOKS'} & set(os.environ) else 0)"]
    repo = h.make_repo(tmp_path, with_policy=h.policy(ci_commands=[probe], locked_tests=[]))
    for point in ("run-before-publish", "no-such-point"):
        proc = h.lcb_raw(repo, "guard", "--mode", "ci", "--base-ref", "HEAD", "--run-verify",
                         extra_env={"LCB_CRASH_AT": point, "LCB_TEST_HOOKS": "1"})
        assert proc.returncode == 0, (point, proc.stdout[-2000:])
        assert [run["exit_code"] for run in json.loads(proc.stdout)["ci_commands"]] == [0], proc.stdout


def test_the_journal_is_denied_to_the_sandbox(tmp_path: Path) -> None:
    """P6.U1: the sandbox may not write the journal's directory."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    assert "Edit(./.git/refs/worktree/lcb-runs/**)" in h.deny_rules(out), h.deny_rules(out)
    assert (repo / ".git" / "refs" / "worktree" / "lcb-runs").is_dir(), "created, so no placeholder is planted"
