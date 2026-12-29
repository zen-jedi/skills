"""The system call filter lcb gives bwrap: the program itself, and that each launch site attaches it."""

from __future__ import annotations

import errno
import json
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import findings, guard, host_verify, isolation
from lib.git_ops import LcbError

ALLOW, DENY, KILL = 0x7FFF0000, 0x00050000 | errno.EPERM, 0x80000000
X86, ARM, I386 = 0xC000003E, 0xC00000B7, 0x40000003
VSOCK = 40


def _verdict(program: bytes, arch: int, nr: int, arg0: int = 0) -> int:
    """Run a classic-BPF program over one `struct seccomp_data`, as the kernel would."""
    data = struct.pack("<IIQ6Q", nr & 0xFFFFFFFF, arch, 0, arg0 & 0xFFFFFFFFFFFFFFFF, 0, 0, 0, 0, 0)
    rows = [struct.unpack_from("<HBBI", program, at) for at in range(0, len(program), 8)]
    at, acc = 0, 0
    while True:
        code, yes, no, k = rows[at]
        at += 1
        if code == 0x20:
            acc = struct.unpack_from("<I", data, k)[0]
        elif code == 0x15:
            at += yes if acc == k else no
        elif code == 0x35:
            at += yes if acc >= k else no
        elif code == 0x06:
            return k
        else:
            raise AssertionError(f"unexpected opcode {code:#x}")


@pytest.mark.parametrize(("machine", "arch", "sock", "ptrace"), [("x86_64", X86, 41, 101), ("aarch64", ARM, 198, 117)])
def test_the_program_refuses_only_the_ways_out(machine: str, arch: int, sock: int, ptrace: int) -> None:
    program = isolation.seccomp_program(machine)
    assert program is not None
    refused = [(sock, VSOCK), (sock, (1 << 32) | VSOCK), (sock, (0xFFFFFFFF << 32) | VSOCK), (425, 0), (426, 0),
               (427, 0), (0x40000000 | sock, VSOCK), (0x40000000 | sock, 2), (0x40000000, 0), (-1, 0)]
    assert {case: _verdict(program, arch, *case) for case in refused} == dict.fromkeys(refused, DENY)
    # AF_UNIX, AF_INET and AF_INET6 sockets, vsock's neighbours, ptrace, and calls whose argument happens to be 40.
    allowed = [(sock, 1), (sock, 2), (sock, 10), (sock, 39), (sock, 41), (sock, VSOCK << 32), (ptrace, 0), (0, VSOCK),
               (424, 0), (428, 0), (sock - 1, VSOCK), (sock + 1, VSOCK)]
    assert {case: _verdict(program, arch, *case) for case in allowed} == dict.fromkeys(allowed, ALLOW)
    assert _verdict(program, I386, 359, VSOCK) == KILL


def test_an_unknown_machine_runs_without_the_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isolation.seccomp_program("s390x") is None
    monkeypatch.setattr(isolation.platform, "machine", lambda: "s390x")
    done = isolation.run_bwrap([sys.executable, "-c", "import sys; print(sys.argv[1:])", "x"],
                               capture_output=True, text=True)
    assert done.stdout.strip() == "['x']"


def _open_fds() -> set[str]:
    return set(os.listdir("/proc/self/fd"))


def test_no_descriptor_is_left_open(tmp_path: Path) -> None:
    fake = tmp_path / "bwrap"
    fake.write_text("#!/bin/sh\nexec sleep 30\n")
    fake.chmod(0o755)
    before = _open_fds()
    with pytest.raises(subprocess.TimeoutExpired):
        isolation.run_bwrap([str(fake)], timeout=0.2)
    with pytest.raises(FileNotFoundError):
        isolation.run_bwrap([str(tmp_path / "absent")])
    assert _open_fds() == before


@pytest.mark.skipif(isolation.seccomp_program() is None, reason="lcb has no filter for this machine")
def test_a_host_that_refuses_the_filter_has_no_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake = tmp_path / "bwrap"
    fake.write_text('#!/bin/sh\n[ "$1" = --seccomp ] && { echo "bwrap: prctl(PR_SET_SECCOMP)" >&2; exit 1; }\nexit 0\n')
    fake.chmod(0o755)
    for module in (isolation, host_verify):
        monkeypatch.setattr(module, "system_binary", lambda name: str(fake))
    assert findings._namespace_works(tmp_path, 10) is False
    with pytest.raises(LcbError) as exc:
        host_verify._host_namespace(tmp_path, ["/usr/bin/true"], {})
    assert exc.value.code == "isolation_unavailable"


def _bwrap_works() -> bool:
    found = shutil.which("bwrap")
    return bool(found) and subprocess.run([found, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"],
                                          capture_output=True, check=False).returncode == 0


live = pytest.mark.skipif(not _bwrap_works() or isolation.seccomp_program() is None,
                          reason="needs bwrap user namespaces and a machine with a filter")

# Prints {name: errno, 0 for success} for real system calls, and the descriptors the program was given.
_PROBE = """
import json, os
fds = sorted(int(f) for f in os.listdir("/proc/self/fd") if os.path.lexists("/proc/self/fd/" + f))
import ctypes, platform  # after the listing: ctypes may open a descriptor of its own
libc = ctypes.CDLL(None, use_errno=True)
libc.syscall.argtypes = [ctypes.c_long] * 7
sock, ptrace = {"x86_64": (41, 101), "aarch64": (198, 117)}[platform.machine()]
calls = {"vsock": (sock, 40, 1, 0), "vsock_high_bits": (sock, (1 << 32) | 40, 1, 0), "unix": (sock, 1, 1, 0),
         "inet": (sock, 2, 1, 0), "io_uring": (425, 0, 0, 0), "ptrace": (ptrace, 0, 0, 0)}
out = {}
for name, call in calls.items():
    ctypes.set_errno(0)
    out[name] = ctypes.get_errno() if libc.syscall(*call, 0, 0, 0) < 0 else 0
print(json.dumps({"calls": out, "fds": fds}))
"""


def _check(seen: dict) -> None:
    calls = seen["calls"]
    assert {n: calls[n] for n in ("vsock", "vsock_high_bits", "io_uring")} == dict.fromkeys(
        ("vsock", "vsock_high_bits", "io_uring"), errno.EPERM)
    assert (calls["unix"], calls["inet"], calls["ptrace"]) == (0, 0, 0)
    assert set(seen["fds"]) == {0, 1, 2}


@live
def test_the_snapshot_reviewer_runs_under_the_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    argv = ["/usr/bin/python3", "-I", "-c", _PROBE]
    _check(findings._isolated(tmp_path, argv, 60)["output"])
    # The control: the same namespace without the filter does not answer EPERM.
    monkeypatch.setattr(isolation, "seccomp_program", lambda: None)
    calls = findings._isolated(tmp_path, argv, 60)["output"]["calls"]
    assert errno.EPERM not in (calls["vsock"], calls["vsock_high_bits"])


@live
def test_run_resumes_own_verification_runs_under_the_filter(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files={"probe.py": _PROBE})
    receipt, _empty = guard.run_verification(repo, ["/usr/bin/python3", "probe.py"], isolated=True)
    assert receipt["exit_code"] == 0, receipt
    _check(json.loads(receipt["output_tail"]))
