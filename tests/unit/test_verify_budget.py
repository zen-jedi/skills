"""Native pytest regression for TD-28's `lib.verify_budget`.

Run from a private tree that exposes the helper as `lib.verify_budget`:

    cd /tmp/work/t && python3 -m pytest ../../test_verify_budget.py -q

No /proc scanning and no global process scan: timeout-leak assertions scope to
the exact temp-path pid file the test's own child writes, and the pidfd-less
fallback is exercised with a monkeypatch local to this module.
"""

import json
import os
import signal
import sys
import time

import pytest

from lib import verify_budget


def test_positive_normal_large_output_and_stdin(tmp_path):
    # A fast, benign command: complete stdout and stderr, real exit code, no timeout.
    blob = json.dumps({"passed": True, "filler": "x" * 200_000})
    code, out, err, hit = verify_budget.run_bounded(
        [sys.executable, "-c", "import sys; sys.stderr.write('err-ok'); sys.stdout.write(sys.stdin.read())"],
        30.0,
        input_bytes=blob.encode(),
    )
    assert (code, hit, err) == (0, False, "err-ok")
    assert json.loads(out) == json.loads(blob)

    data = b"A" * (5 * 1024 * 1024)  # large stdin through the temporary file
    code, out, err, hit = verify_budget.run_bounded(
        [sys.executable, "-c", "import sys; d = sys.stdin.buffer.read(); sys.stdout.write(str(len(d)))"],
        30.0,
        input_bytes=data,
    )
    assert (code, hit, out) == (0, False, str(len(data)))


def test_negative_timeout_cuts_only_its_own_group(tmp_path):
    # A wedged parent plus a same-group sleeping child: cut at the budget, both stopped,
    # and the child's pid is tracked only via the temp file it writes for us.
    pid_file = tmp_path / "grandchild.pid"
    grand = f"import os,sys,time; open({str(pid_file)!r},'w').write(str(os.getpid())); time.sleep(60)"
    wedged = (
        "import subprocess,sys,time\n"
        f"subprocess.Popen([sys.executable,'-c',{grand!r}])\n"
        "sys.stdout.write('began'); sys.stdout.flush(); time.sleep(60)\n"
    )
    started = time.monotonic()
    code, out, err, hit = verify_budget.run_bounded([sys.executable, "-c", wedged], 0.5)
    assert hit is True and code is None
    assert out == "began"
    assert time.monotonic() - started < 15
    grandchild = int(pid_file.read_text())
    deadline = time.monotonic() + verify_budget._GRACE_SECONDS + 10
    gone = False
    while time.monotonic() < deadline:  # scoped to the exact recorded pid, no /proc scan
        try:
            os.kill(grandchild, 0)
            time.sleep(0.1)
        except OSError:
            gone = True
            break
    assert gone, "the run's own grandchild outlived the budget"


def test_pid_ownership_seam_every_signal_on_unreaped_pid(tmp_path, monkeypatch):
    # Seam around os.killpg: at every signal the leader must still be ours and unreaped,
    # i.e. waitid(P_PID, pgid, WEXITED|WNOHANG|WNOWAIT) must not raise ChildProcessError.
    pid_file = tmp_path / "child.pid"
    script = (
        "import os,subprocess,sys\n"
        f"open({str(pid_file)!r},'w').write(str(os.getpid()))\n"
        "subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'])\n"
        "print('done')\n"
    )
    seen = []
    real_killpg = os.killpg

    def seam_killpg(pgid, sig):
        try:
            os.waitid(os.P_PID, pgid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
            owned = True
        except ChildProcessError:
            owned = False
        seen.append((pgid, sig, owned))
        return real_killpg(pgid, sig)

    monkeypatch.setattr(verify_budget.os, "killpg", seam_killpg)
    started = time.monotonic()
    code, out, err, hit = verify_budget.run_bounded([sys.executable, "-c", script], 10.0)
    elapsed = time.monotonic() - started
    monkeypatch.undo()
    assert (code, out.strip(), hit) == (0, "done", False)
    assert elapsed < 3, "an ordinary short command must be immediate, with no teardown grace"
    assert seen and all(entry[2] for entry in seen), f"signal on a reaped pid: {seen}"
    assert all(entry[1] == signal.SIGKILL for entry in seen)  # ordinary sweep, no grace path


def test_wait_budget_and_receipt_helpers():
    assert verify_budget.DEFAULT_VERIFY_SECONDS == 900
    for bad in (0, -1, float("nan"), float("inf"), -float("inf"), None, "5", True):
        assert verify_budget.valid_budget(bad) is False
        with pytest.raises(ValueError):
            verify_budget.run_bounded([sys.executable, "-c", "pass"], bad)
    receipt = verify_budget.timeout_receipt(["cmd"], "t" * 9999, 2.5)
    assert receipt["passed"] is False and receipt["timed_out"] is True
    assert receipt["exit_code"] is None and receipt["cmd"] == ["cmd"]
    assert receipt["output_tail"] == "t" * verify_budget._TAIL_CHARS
    assert receipt["verify_budget_seconds"] == 2.5
    assert verify_budget.timed_out(receipt) and not verify_budget.timed_out({})
    # extremely large finite budget: poll chunks stay within select.poll's int ms limit
    assert verify_budget.valid_budget(10**12)


def test_pidfdless_fallback(tmp_path, monkeypatch):
    def no_pidfd(*args, **kwargs):
        raise OSError("no pidfd on this system")

    monkeypatch.setattr(verify_budget.os, "pidfd_open", no_pidfd)
    code, out, err, hit = verify_budget.run_bounded(
        [sys.executable, "-c", "import time; time.sleep(0.1); print('fb')"], 10.0
    )
    assert (code, out.strip(), hit) == (0, "fb", False)
