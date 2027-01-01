"""Observable process ownership on the proof path."""

import os
import signal
import subprocess
import sys

import pytest

from conftest import init_git_repo
from lib import prove_test
from lib.git_ops import LcbError


def proof(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "test_add.py": "import unittest\nclass T(unittest.TestCase):\n def test_add(self): self.assertEqual(2+3,5)\n",
    })
    tmp = tmp_path / "snapshot"
    tmp.mkdir()
    tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    result = prove_test._run([sys.executable, "-m", "unittest", "test_add"], repo, tree, ["test_add.py"], tmp, set())
    assert result["tests_executed"] == 1 and result["exit_code"] == 0, result


def test_without_python_waitid_or_pidfd_still_signals_before_reap(tmp_path, monkeypatch):
    # Save the kernel observation independently of the API seen by lcb.
    observe = getattr(os, "waitid", None)
    send = os.killpg
    observed = []

    def record(pid, sig):
        assert pid > 1 and pid != os.getpgrp()
        if observe is not None:
            event = observe(os.P_PID, pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)
            assert event is not None and event.si_pid == pid
        observed.append(sig)
        send(pid, sig)

    monkeypatch.delattr(os, "waitid", raising=False)
    monkeypatch.delattr(os, "pidfd_open", raising=False)
    monkeypatch.setattr(os, "killpg", record)
    monkeypatch.setattr(prove_test, "_PDEATHSIG", False)
    proof(tmp_path)
    assert observed == [signal.SIGKILL]


def test_unconfirmed_group_cleanup_cannot_pass(tmp_path, monkeypatch):
    # This fixture has no descendants. Reap even when cleanup reports failure.
    leaders = []
    popen = subprocess.Popen

    def capture(*args, **kwargs):
        p = popen(*args, **kwargs)
        if kwargs.get("start_new_session"):
            leaders.append(p)
        return p

    def deny(pid, sig):
        assert pid == leaders[-1].pid and sig == signal.SIGKILL
        raise PermissionError("injected denial")

    monkeypatch.setattr(subprocess, "Popen", capture)
    monkeypatch.setattr(os, "killpg", deny)
    if sys.platform == "darwin":
        from lib import process_group
        monkeypatch.setattr(process_group, "_only_zombie", lambda pid: False)
    with pytest.raises(LcbError, match="process group"):
        proof(tmp_path)
    assert len(leaders) == 1 and leaders[0].returncode == 0
