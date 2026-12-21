"""Observable process ownership across the proof, verification and CLI-worker paths."""

import os
import signal
import subprocess
import sys
import time

import pytest

from conftest import init_git_repo
from lib import driver_adapters, prove_test, verify_budget
from lib.git_ops import LcbError


def worker(tmp_path, script="print('worker')"):
    driver = driver_adapters.SubprocessDriver(
        {"driver": {"kind": "claude-cli", "command": [sys.executable, "-c", script]}}
    )
    driver.start(tmp_path, {"prompt": "fixture"}, {})
    return driver


def proof(tmp_path):
    repo = init_git_repo(tmp_path / "repo", files={
        "test_add.py": "import unittest\nclass T(unittest.TestCase):\n def test_add(self): self.assertEqual(2+3,5)\n",
    })
    tmp = tmp_path / "snapshot"
    tmp.mkdir()
    tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    result = prove_test._run([sys.executable, "-m", "unittest", "test_add"], repo, tree, ["test_add.py"], tmp, set())
    assert result["tests_executed"] == 1 and result["exit_code"] == 0, result


def exercise(path, tmp_path):
    if path == "proof":
        proof(tmp_path)
    elif path == "budget":
        assert verify_budget.run_bounded([sys.executable, "-c", "print(9)"], 10) == (0, "9\n", "", False)
    else:
        driver = worker(tmp_path)
        try:
            assert driver.poll(time.monotonic() + 10) == ("answered", {"exit_code": 0, "text": "worker\n"})
        finally:
            driver.cancel()
        assert driver.proc.stdout.closed


@pytest.mark.parametrize("path", ["proof", "budget", "worker"])
def test_without_python_waitid_or_pidfd_still_signals_before_reap(path, tmp_path, monkeypatch):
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
    exercise(path, tmp_path)
    assert observed == [signal.SIGKILL]


@pytest.mark.parametrize("path", ["proof", "budget", "worker"])
def test_unconfirmed_group_cleanup_cannot_pass(path, tmp_path, monkeypatch):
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
        exercise(path, tmp_path)
    assert len(leaders) == 1 and leaders[0].returncode == 0


def test_driver_never_signals_after_external_reap(tmp_path, monkeypatch):
    driver = worker(tmp_path)
    pid = driver.proc.pid
    assert os.waitpid(pid, 0)[0] == pid
    calls = []
    monkeypatch.setattr(os, "killpg", lambda p, s: calls.append((p, s)))
    with pytest.raises(LcbError, match="ownership"):
        try:
            driver.poll(time.monotonic() + 10)
        finally:
            driver.cancel()
    assert calls == [] and driver.proc.stdout.closed


def test_fallback_deadline_and_cancellation_leave_other_session_alone(tmp_path, monkeypatch):
    monkeypatch.delattr(os, "waitid", raising=False)
    monkeypatch.delattr(os, "pidfd_open", raising=False)
    script = "import time; time.sleep(30)"
    with subprocess.Popen([sys.executable, "-c", script], start_new_session=True) as other:
        try:
            assert verify_budget.run_bounded([sys.executable, "-c", script], 0.15) == (None, "", "", True)
            driver = worker(tmp_path, script)
            try:
                assert driver.poll(time.monotonic() + 0.15) == ("pending", {"reason": "wait_timeout"})
            finally:
                driver.cancel()
            assert driver.proc.returncode is not None and driver.proc.stdout.closed
            assert other.poll() is None
        finally:
            other.kill()



def test_cancel_after_external_reap_never_signals(tmp_path, monkeypatch):
    driver = worker(tmp_path)
    pid = driver.proc.pid
    assert os.waitpid(pid, 0)[0] == pid
    calls = []
    monkeypatch.setattr(os, "killpg", lambda p, s: calls.append((p, s)))
    with pytest.raises(LcbError, match="ownership"):
        driver.cancel()
    driver.cancel()
    assert calls == [] and driver.proc.stdout.closed


def test_denied_cancel_preserves_cleanup_error(tmp_path, monkeypatch):
    driver = worker(tmp_path, "import time; time.sleep(30)")
    proc = driver.proc

    def deny(pid, sig):
        assert pid == proc.pid
        raise PermissionError("denied")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(os, "killpg", deny)
            patch.setattr(proc, "kill", lambda: (_ for _ in ()).throw(PermissionError("still denied")))
            with pytest.raises(LcbError, match="process group"):
                driver.cancel()
        assert proc.stdout.closed
    finally:
        proc.kill()
        proc.wait(timeout=5)


def test_denied_deadline_cannot_leave_leader_running(monkeypatch):
    leaders = []
    popen = subprocess.Popen

    def capture(*args, **kwargs):
        p = popen(*args, **kwargs)
        leaders.append(p)
        return p

    def deny(pid, sig):
        assert pid == leaders[0].pid
        raise PermissionError("denied")

    monkeypatch.setattr(subprocess, "Popen", capture)
    monkeypatch.setattr(os, "killpg", deny)
    try:
        with pytest.raises(LcbError, match="process group"):
            verify_budget.run_bounded([sys.executable, "-c", "import time; time.sleep(30)"], 0.15)
        assert len(leaders) == 1 and leaders[0].returncode == -signal.SIGKILL
    finally:
        for p in leaders:
            p.kill()
            p.wait(timeout=5)


@pytest.mark.parametrize("path", ["worker", "budget"])
def test_child_holding_the_lease_dies_with_its_group(tmp_path, monkeypatch, path):
    """The grandchild inherits the lock. Completion alone would leave it held."""
    import fcntl

    monkeypatch.delattr(os, "waitid", raising=False)
    monkeypatch.delattr(os, "pidfd_open", raising=False)
    lease = tmp_path / "lease"
    script = (
        "import fcntl, os, subprocess, sys\n"
        f"f = open({str(lease)!r}, 'w')\n"
        "fcntl.flock(f, fcntl.LOCK_EX)\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'], pass_fds=(f.fileno(),))\n"
        "print('started')\n"
    )
    if path == "worker":
        driver = worker(tmp_path, script)
        try:
            assert driver.poll(time.monotonic() + 10) == ("answered", {"exit_code": 0, "text": "started\n"})
        finally:
            driver.cancel()
    else:
        code, out, _, hit = verify_budget.run_bounded([sys.executable, "-c", script], 10)
        assert (code, out, hit) == (0, "started\n", False)
    with lease.open() as f:
        end = time.monotonic() + 3
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                assert time.monotonic() < end, "the worker left its child running"
                time.sleep(0.02)
