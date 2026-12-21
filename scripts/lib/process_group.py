"""Observe an owned session leader without consuming its status. Reap only after the final group signal."""

from __future__ import annotations

import contextlib
import errno
import os
import signal
import subprocess
import sys
import time

from .git_ops import EXIT_POLICY_FAIL, LcbError


class GroupError(LcbError):
    """An operation failed while lcb still owns the leader."""


class OwnershipLost(LcbError):
    """The group identifier can no longer be used, even during cancellation."""

    def __init__(self) -> None:
        super().__init__("Lost ownership of the child process group. No result was accepted.",
                         EXIT_POLICY_FAIL, code="process_group_lost")


def _libc_exited(pid: int) -> bool:
    # CPython did not expose Darwin's waitid until 3.13. Use the same non-reaping
    # operation as newer Python. Only si_signo (the first int) is read. A fresh,
    # zeroed, aligned buffer covers siginfo_t on both supported ABIs.
    import ctypes

    if sys.platform == "darwin":
        # XNU bsd/sys/wait.h: P_PID, WEXITED, WNOWAIT, WNOHANG.
        kind, flags = 1, 0x04 | 0x20 | 1
    elif sys.platform == "linux":
        kind, flags = os.P_PID, os.WEXITED | os.WNOWAIT | os.WNOHANG
    else:
        raise OSError(errno.ENOSYS, "No non-reaping wait on this platform")
    waitid = ctypes.CDLL(None, use_errno=True).waitid
    waitid.argtypes = (ctypes.c_int, ctypes.c_uint, ctypes.c_void_p, ctypes.c_int)
    waitid.restype = ctypes.c_int
    while True:
        info = (ctypes.c_uint64 * 32)()
        if waitid(kind, pid, info, flags) == 0:
            return ctypes.c_int.from_buffer(info).value == signal.SIGCHLD
        error = ctypes.get_errno()
        if error != errno.EINTR:
            raise OSError(error, os.strerror(error))


def exited(pid: int, *, block: bool = False) -> bool:
    """Wait for just this child. Neither poll() nor waitpid() is a safe fallback."""
    try:
        if hasattr(os, "waitid") and hasattr(os, "WNOWAIT"):
            flags = os.WEXITED | os.WNOWAIT | (0 if block else os.WNOHANG)
            result = os.waitid(os.P_PID, pid, flags)
            if result is not None and result.si_pid == pid:
                return True
            if block or (result is not None and result.si_pid):
                raise OSError(errno.EIO, "Unexpected wait result")
            return False
        # Keep the ctypes call nonblocking so Python gets to service signals.
        while not _libc_exited(pid):
            if not block:
                return False
            time.sleep(0.025)
        return True
    except ChildProcessError as exc:
        raise OwnershipLost() from exc
    except (ImportError, AttributeError, OSError) as exc:
        raise GroupError(f"Cannot observe the process group leader without reaping it: {exc}",
                       EXIT_POLICY_FAIL, code="process_group_unavailable") from exc


def _only_zombie(pid: int) -> bool:
    """Darwin can return EPERM for a group containing only its zombie leader.

    Query only this group (XNU PROC_PGRP_ONLY). Two slots distinguish exactly
    one match from a truncated list. Zero bytes can indicate an error.
    """
    import ctypes

    members = (ctypes.c_int * 2)()
    listpids = ctypes.CDLL("/usr/lib/libproc.dylib").proc_listpids
    listpids.argtypes = (ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_int)
    listpids.restype = ctypes.c_int
    count = listpids(2, pid, members, ctypes.sizeof(members))
    return count == ctypes.sizeof(ctypes.c_int) and members[0] == pid


def abort_leader(proc: subprocess.Popen) -> None:
    """Best effort after a denied sweep. Caller must first disarm group signalling.

    Popen.kill can consume the exit status. Neither a timeout nor a second
    signal error may mask the original cleanup failure or imply group success.
    """
    with contextlib.suppress(OSError):
        proc.kill()
    with contextlib.suppress(OSError, subprocess.TimeoutExpired):
        proc.wait(timeout=1)


def send(proc: subprocess.Popen, sig: int) -> None:
    """Signal an unreaped leader's group. Never treat a real denial as confirmed cleanup."""
    if proc.returncode is not None:
        raise OwnershipLost()
    try:
        os.killpg(proc.pid, sig)
    except ProcessLookupError:
        return
    except PermissionError as exc:
        if sys.platform == "darwin" and exited(proc.pid):
            try:
                if _only_zombie(proc.pid):
                    return
            except (ImportError, AttributeError, OSError):
                pass
        raise GroupError("Cannot confirm cleanup of the process group. Check signal permissions.",
                       EXIT_POLICY_FAIL, code="process_group_denied") from exc
