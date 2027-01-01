"""P3.U2: the crash hook of `verify`, and the sandbox's deny of the run journal.

`run start|status|resume`, which this unit added, is gone. `project build` keeps the journal: see P5.U4, P6.U2, P8.U1
and `tests/unit/test_build_journal.py`.
"""

from __future__ import annotations

import signal
from pathlib import Path

import p3_helpers as h
import pytest

VERIFY = [h.PY, "-c", "from pathlib import Path; assert Path('value').read_text() == 'one'"]


def _crash(repo: Path, point: str, *args: str) -> None:
    """Run one lcb command with the contract's crash hook (`LCB_CRASH_AT` plus `LCB_TEST_HOOKS=1`), in its own
    process."""
    proc = h.lcb_raw(repo, *args, extra_env={"LCB_CRASH_AT": point, "LCB_TEST_HOOKS": "1"})
    assert proc.returncode == -signal.SIGKILL, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])


def _wave(tmp_path: Path) -> Path:
    repo = h.make_repo(tmp_path)
    h.write(repo, "value", "one")
    h.commit_all(repo, "Wave")
    return repo


def test_run_is_gone(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    for operation in ("start", "status", "resume"):
        proc = h.lcb_raw(repo, "run", operation)
        assert proc.returncode == 2 and "invalid choice: 'run'" in proc.stdout + proc.stderr, proc


def test_verify_killed_before_its_receipt_is_written(tmp_path: Path) -> None:
    repo = _wave(tmp_path)
    _crash(repo, "verify-before-receipt", "verify", "--", *VERIFY)
    assert h.read_receipt(repo) == {}, "no receipt after the crash"
    rc, out = h.lcb(repo, "verify", "--", *VERIFY)
    assert rc == 0 and h.read_receipt(repo)["cmd"] == VERIFY, out


def test_the_crash_hook_reaches_no_command_lcb_runs(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path)
    probe = [h.PY, "-c", "import os, sys; sys.exit(1 if {'LCB_CRASH_AT', 'LCB_TEST_HOOKS'} & set(os.environ) else 0)"]
    hooks = {"LCB_CRASH_AT": "run-before-publish", "LCB_TEST_HOOKS": "1"}
    proc = h.lcb_raw(repo, "verify", "--", *probe, extra_env=hooks)
    assert proc.returncode == 0, proc.stdout[-2000:]
    unknown = {"LCB_CRASH_AT": "no-such-point", "LCB_TEST_HOOKS": "1"}
    assert h.lcb_raw(repo, "verify", "--", *probe, extra_env=unknown).returncode == 0, "no such point: nothing fires"


@pytest.mark.parametrize("gate", [None, "0", "yes"])
def test_the_crash_point_alone_does_nothing(tmp_path: Path, gate: str | None) -> None:
    """Without `LCB_TEST_HOOKS=1`, `LCB_CRASH_AT` is ignored: nothing is killed and the receipt is written."""
    hook = {"LCB_TEST_HOOKS": gate} if gate is not None else {}
    repo = _wave(tmp_path)
    proc = h.lcb_raw(repo, "verify", "--", *VERIFY, extra_env={"LCB_CRASH_AT": "verify-before-receipt", **hook})
    assert proc.returncode == 0, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    assert h.read_receipt(repo)["cmd"] == VERIFY, "the receipt is written"


def test_the_journal_is_denied_to_the_sandbox(tmp_path: Path) -> None:
    """P6.U1: the sandbox may not write the journal's directory."""
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = h.profile(repo)
    assert rc == 0, out
    assert "Edit(./.git/refs/worktree/lcb-runs/**)" in h.deny_rules(out), h.deny_rules(out)
    assert (repo / ".git" / "refs" / "worktree" / "lcb-runs").is_dir(), "created, so no placeholder is planted"
