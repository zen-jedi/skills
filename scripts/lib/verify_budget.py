"""TD-28: run one verification command under a positive finite deadline.

`Popen(start_new_session=True)` makes the leader's pid the pgid of a group this run owns; no pid
is recorded inside the child. All three streams go through unnamed temporary files, so large
stdin or large stdout/stderr can never block; a finished run keeps its complete output, a run cut
at its deadline only a bounded tail. The leader is signalled and reaped in that order: while
unreaped its pid (and so its pgid) cannot be recycled, so `killpg` never hits a stranger, and
`proc.poll()` is never used (it reaps). Waiting uses a pidfd with `select.poll`, or bounded
sleeps plus `waitid(WEXITED|WNOHANG|WNOWAIT)`; no /proc scanning anywhere.
"""

from __future__ import annotations

import math
import os
import select
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

DEFAULT_VERIFY_SECONDS = 900  # the documented bounded default: 15 minutes
_GRACE_SECONDS = 0.2  # SIGTERM at the deadline, then this long before SIGKILL
_TAIL_BYTES = 4096  # a timed-out tail is bounded: cut mid-write, never judged
_TAIL_CHARS = 4000

RECEIPT_TIMEOUT: dict[str, Any] = {
    "schema_version": "1.0",
    "cmd": None,
    "exit_code": None,
    "passed": False,
    "tree_mutated": None,
    "tests_executed": None,
    "timed_out": True,
    "output_tail": "",
}


def valid_budget(value: Any) -> bool:  # a positive finite number of seconds, never a bool/NaN/inf
    return not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def _kill(pgid: int, sig: int) -> None:  # signal the run's own group; a gone group is fine
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def _stop_group(pgid: int) -> None:  # SIGTERM, a short grace, then SIGKILL on the run's group
    _kill(pgid, signal.SIGTERM)
    time.sleep(_GRACE_SECONDS)  # SIGKILL follows if the group ignored the TERM
    _kill(pgid, signal.SIGKILL)


def _await_leader(proc: subprocess.Popen, budget: float) -> tuple[bool, bool]:
    """(exited, owned): wait up to `budget` seconds for the leader without reaping it. `owned`
    is False only when waitid lost the child (ChildProcessError): then never signal."""
    try:
        pidfd = os.pidfd_open(proc.pid)
    except (AttributeError, OSError):  # no pidfds: waitid(WNOWAIT) on short bounded sleeps
        end = time.monotonic() + budget
        while time.monotonic() < end:
            try:
                if os.waitid(os.P_PID, proc.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT) is not None:
                    return True, True
            except ChildProcessError:
                return True, False  # ownership lost: never signal this pid again
            time.sleep(0.05)
        return False, True
    try:
        poller = select.poll()
        poller.register(pidfd, select.POLLIN)
        end = time.monotonic() + budget
        while True:  # bounded chunks: select.poll takes an int ms timeout
            remaining_ms = math.ceil((end - time.monotonic()) * 1000)
            if remaining_ms <= 0:
                return False, True
            if poller.poll(min(remaining_ms, 1000)):  # readable = leader exited
                return True, True
    finally:
        os.close(pidfd)


def _reap(proc: subprocess.Popen) -> int | None:
    """Reap the leader (the only place it is ever waited on); None if it cannot be reaped."""
    try:
        return proc.wait(timeout=_GRACE_SECONDS)
    except (subprocess.TimeoutExpired, ChildProcessError):
        return None  # unkillable even under SIGKILL: the lock fd still closes with this process


def _read(handle: Any, tail: bool = False) -> str:  # all of a finished run, or a bounded tail
    if tail:  # bounded: the run was cut mid-write, never judged
        handle.seek(0, os.SEEK_END)
        handle.seek(max(0, handle.tell() - _TAIL_BYTES))
    else:
        handle.seek(0)
    text = handle.read().decode("utf-8", "replace")
    return text[-_TAIL_CHARS:] if tail else text


def run_bounded(
    argv: list[str],
    timeout: float,
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    input_bytes: bytes | None = None,
    pass_fds: tuple[int, ...] = (),
    preexec_fn: Any = None,
) -> tuple[int | None, str, str, bool]:
    """Run `argv` in its own group under a positive finite `timeout`, returning (exit_code,
    stdout, stderr, timed_out): a finished run keeps its complete output, a timed-out one only
    tails and `exit_code` None. `input_bytes` (any size, via a file), `pass_fds` (the lock fd)
    and `preexec_fn` pass through unchanged."""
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
            proc = subprocess.Popen(  # own session: proc.pid is the pgid of the run's group
                argv,
                cwd=None if cwd is None else str(cwd),
                env=env,
                stdin=stdin_handle or subprocess.DEVNULL,
                stdout=out_file,
                stderr=err_file,
                pass_fds=pass_fds,
                preexec_fn=preexec_fn,
                start_new_session=True,
            )
        finally:
            if stdin_handle is not None:
                stdin_handle.close()  # the child holds its own copy
        error: BaseException | None = None
        try:
            try:
                exited, owned = _await_leader(proc, timeout)
            except BaseException as exc:  # interrupted while waiting: the leader is unreaped
                error = exc
                exited, owned = False, True
            if exited:
                if owned:  # leader exited: one SIGKILL sweeps leftover descendants, no delay
                    _kill(proc.pid, signal.SIGKILL)
            elif owned:  # deadline (or interrupt): TERM, grace, KILL while still unreaped
                _stop_group(proc.pid)
            code = _reap(proc)  # the leader is reaped only after the last signal it will get
        except BaseException as exc:  # never leak a live group on an unexpected error
            if error is None:
                error = exc
        # streams are read outside any handler that can still signal
        hit = error is None and not exited
        if hit:
            out, err = _read(out_file, True), _read(err_file, True)
        else:
            out, err = _read(out_file), _read(err_file)
        if error is not None:
            raise error
        return (None if hit else code), out, err, hit


def timeout_receipt(cmd: list[str], output_tail: str, budget: float) -> dict[str, Any]:
    """A timed-out run's receipt: `passed` False, `timed_out` True, no exit code, bounded output,
    never mistakable for a passing run."""
    return {
        **RECEIPT_TIMEOUT,
        "cmd": list(cmd),
        "output_tail": output_tail[-_TAIL_CHARS:],
        "verify_budget_seconds": budget,
    }


def timed_out(receipt: dict[str, Any] | None) -> bool:  # True when the receipt hit its budget
    return isinstance(receipt, dict) and receipt.get("timed_out") is True
