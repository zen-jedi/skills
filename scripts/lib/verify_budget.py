"""TD-28: the finite budget for a verification the coordinator runs itself.

A verifier the coordinator runs (`run drive`'s reply and wave checks, `run resume`'s own host
re-verification) can hold the coordinator lock forever: `subprocess.run` had no timeout, so a sleeping
verifier wedged every later `run drive` behind `coordinator_busy`. This module runs one verification command
under an explicit positive finite deadline.

The command runs through `subprocess.Popen(start_new_session=True)`: the leader's own pid is the group the
run owns, no pid is captured inside the child. All three streams go through unnamed temporary files, so
neither a large reply on stdin nor a large receipt on stdout can block: the child never sees a full pipe and
no reader threads are needed. A run that finishes keeps its complete stdout and stderr (the driven callers
parse full JSON receipts); only a run killed at its deadline keeps a bounded tail, because a verifier cut
mid-write can leave anything behind.

At the deadline the run signals exactly the process group it created (SIGTERM, then SIGKILL after a short
grace), waits for the leader itself, and only then reaps it: while the leader is unreaped its pid, and so
its whole group, cannot be recycled to another process. A leader that exits while its own children live gets
the same group sweep after `wait`, so nothing the verifier started outlives the budget holding the lock fd.
The `verify` command from a host shell keeps no deadline: its budget is the human's Ctrl-C, exactly as
before; only the driven paths pass an explicit budget.
"""

from __future__ import annotations

import math
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

# The documented bounded default for a driven verification: 15 minutes.
DEFAULT_VERIFY_SECONDS = 900

# After the deadline the group gets SIGTERM, then this many seconds before SIGKILL. The bound is small on
# purpose: a wedged coordinator must release its lock in bounded time.
_GRACE_SECONDS = 5.0

# A timed-out run's diagnostics tail: bounded because the verifier was cut mid-write, never judged.
_TAIL_BYTES = 4096
_TAIL_CHARS = 4000

RECEIPT_TIMEOUT: dict[str, Any] = {
    "schema_version": "1.0",
    "cmd": None,  # filled by the caller
    "exit_code": None,
    "passed": False,
    "tree_mutated": None,
    "tests_executed": None,
    "timed_out": True,
    "output_tail": "",
}


def valid_budget(value: Any) -> bool:
    """True when `value` is a positive finite number of seconds (never a bool, 0, a negative, NaN or inf)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and value > 0


def _signal_group(pgid: int, sig: int) -> None:
    """Signal the process group `pgid` (the run started it); ignore a group already gone."""
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(pgid: int) -> bool:
    """True when any live process still runs in group `pgid`: only group members are ever considered."""
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/stat", "rb") as stat:
                raw = stat.read()
        except OSError:
            continue  # exited between listdir and open
        close = raw.rfind(b")")
        if close < 0:
            continue
        fields = raw[close + 2:].split()
        if len(fields) < 3:
            continue
        try:
            state, pgrp = fields[0].decode(), int(fields[2])
        except (UnicodeDecodeError, ValueError):
            continue
        if pgrp == pgid and state != "Z":
            return True
    return False


def _wait_group_gone(pgid: int, bound: float) -> bool:
    """True when no live process remains in group `pgid` within `bound` seconds."""
    end = time.monotonic() + bound
    while True:
        if not _group_alive(pgid):
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(0.05)


def _stop_group(pgid: int) -> bool:
    """Stop exactly the group this run started, within a small hard bound. True when nothing lives in it."""
    _signal_group(pgid, signal.SIGTERM)
    if _wait_group_gone(pgid, _GRACE_SECONDS):
        return True
    _signal_group(pgid, signal.SIGKILL)
    return _wait_group_gone(pgid, _GRACE_SECONDS)


def _read_all(handle: Any) -> str:
    handle.seek(0)
    return handle.read().decode("utf-8", "replace")


def _read_tail(handle: Any) -> str:
    handle.seek(0, os.SEEK_END)
    size = handle.tell()
    handle.seek(max(0, size - _TAIL_BYTES))
    return handle.read().decode("utf-8", "replace")[-_TAIL_CHARS:]


def run_bounded(argv: list[str], timeout: float, *, cwd: Path | None = None, env: dict[str, str] | None = None,
                input_bytes: bytes | None = None, pass_fds: tuple[int, ...] = (),
                preexec_fn: Any = None) -> tuple[int | None, str, str, bool]:
    """Run `argv` under a positive finite `timeout` seconds, in its own process group.

    Returns (exit_code, stdout, stderr, timed_out); a run that finished keeps its complete stdout and stderr,
    a run cut at its deadline keeps only their tails and reports `exit_code` None (callers branch on
    `timed_out` first). `input_bytes` feeds stdin of any size through a file, so the parent never blocks
    writing; otherwise stdin is /dev/null. `pass_fds` (the coordinator's lock fd) and `preexec_fn` (the bwrap
    output rlimit) reach `Popen` unchanged."""
    if not valid_budget(timeout):
        raise ValueError(f"The verification budget must be a positive finite number of seconds, not {timeout!r}.")
    stdin_handle = None
    if input_bytes is not None:
        stdin_handle = tempfile.TemporaryFile()
        stdin_handle.write(input_bytes)
        stdin_handle.flush()
        stdin_handle.seek(0)
    with tempfile.TemporaryFile() as out_file, tempfile.TemporaryFile() as err_file:
        try:
            proc = subprocess.Popen(
                argv,
                cwd=None if cwd is None else str(cwd),
                env=env,
                stdin=stdin_handle if stdin_handle is not None else subprocess.DEVNULL,
                stdout=out_file,
                stderr=err_file,
                pass_fds=pass_fds,
                preexec_fn=preexec_fn,
                start_new_session=True,
            )
        finally:
            if stdin_handle is not None:
                stdin_handle.close()  # the child holds its own descriptor; the parent never blocks on stdin
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            # The leader stays unreaped while its group is stopped, so its pid (and its group) cannot be
            # recycled to another process; only then is the leader itself reaped.
            _stop_group(proc.pid)
            try:
                proc.wait(timeout=_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                pass  # unkillable even under SIGKILL: the lock fd still closes with this process
            return None, _read_tail(out_file), _read_tail(err_file), True
        _stop_group(proc.pid)  # a leader that exited can still have left its own children behind
        return code, _read_all(out_file), _read_all(err_file), False


def timeout_receipt(cmd: list[str], output_tail: str, budget: float) -> dict[str, Any]:
    """The receipt a timed-out verification reports: `passed` False, `timed_out` True, no exit code or test
    count, and the bounded output it produced, so it can never be mistaken for a passing or ordinary failing
    run."""
    return {**RECEIPT_TIMEOUT, "cmd": list(cmd), "output_tail": output_tail[-_TAIL_CHARS:],
            "verify_budget_seconds": budget}


def timed_out(receipt: dict[str, Any] | None) -> bool:
    """True when a receipt records a verification that hit its budget."""
    return isinstance(receipt, dict) and receipt.get("timed_out") is True
