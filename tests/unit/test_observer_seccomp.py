"""Check the actual profile launch, independently of the bwrap readiness probe."""

from __future__ import annotations

import errno
import os
import runpy
import subprocess
from pathlib import Path

import pytest

from lib import isolation, project_spec


def _observer(profile: str):
    return runpy.run_path(str(project_spec.INSTALL / "profiles" / profile / "observer.py"))["observe"]


@pytest.mark.parametrize("profile", project_spec.KNOWN_PROFILES)
def test_filter_and_status_reach_each_observer(profile: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    observe = _observer(profile)
    program = isolation.seccomp_program("x86_64")
    assert program
    monkeypatch.setattr(isolation, "seccomp_program", lambda: program)
    calls = []

    def refused(command, *, pass_fds, **kwargs):
        calls.append(command)
        assert command[0] == "bwrap" and command.count("--seccomp") == 1
        status = int(command[command.index("--json-status-fd") + 1])
        policy = int(command[command.index("--seccomp") + 1])
        assert command.index("--seccomp") < command.index("--")
        assert pass_fds == (status, policy) and status != policy
        assert os.read(policy, len(program) + 1) == program
        os.fstat(status)
        raise OSError("launch failed")

    monkeypatch.setattr(subprocess, "Popen", refused)
    namespace = ["bwrap", "--unshare-all"]
    assert observe(namespace, tmp_path, ["-V"]) == {"error": "runner_unavailable"}
    assert len(calls) == 1 and namespace == ["bwrap", "--unshare-all"]
    for flag in ("--json-status-fd", "--seccomp"):
        with pytest.raises(OSError) as closed:
            os.fstat(int(calls[0][calls[0].index(flag) + 1]))
        assert closed.value.errno == errno.EBADF


def test_unsupported_machine_preserves_the_status_pipe(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    observe = _observer(project_spec.CLI_PROFILE)
    monkeypatch.setattr(isolation, "seccomp_program", lambda: None)
    script = tmp_path / "bwrap"
    script.write_text(
        "#!/usr/bin/python3\n"
        "import os, sys\n"
        "assert '--seccomp' not in sys.argv\n"
        "fd = int(sys.argv[sys.argv.index('--json-status-fd') + 1])\n"
        "os.write(fd, b'{\"exit-code\":7}\\n')\n"
        "print('hello')\n"
        "sys.exit(7)\n"
    )
    script.chmod(0o700)
    assert observe([str(script)], tmp_path, ["-V"]) == {"exit": 7, "raw": b"hello\n"}


def test_filter_refusal_is_not_retried_without_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    observe = _observer("http-sqlite-v1")
    monkeypatch.setattr(isolation, "seccomp_program", lambda: b"fixture")
    script = tmp_path / "bwrap"
    script.write_text('#!/bin/sh\necho "$1" >> "$0.calls"\nexit 1\n')
    script.chmod(0o700)
    assert observe([str(script)], tmp_path, ["-V"]) == {"error": "isolation_unavailable"}
    assert script.with_suffix(".calls").read_text().splitlines() == ["--seccomp"]


def test_timeout_reaps_child_and_closes_filter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    observe = _observer("queue-worker-v1")
    monkeypatch.setattr(isolation, "seccomp_program", lambda: b"fixture")
    script = tmp_path / "bwrap"
    script.write_text("#!/bin/sh\nexec sleep 20\n")
    script.chmod(0o700)
    children = []

    def timeout(proc):
        children.append(proc)
        fd = int(proc.args[proc.args.index("--seccomp") + 1])
        with pytest.raises(OSError) as closed:
            os.fstat(fd)
        assert closed.value.errno == errno.EBADF
        raise subprocess.TimeoutExpired(proc.args, 1)

    monkeypatch.setitem(observe.__globals__, "capture", timeout)
    assert observe([str(script)], tmp_path, ["-V"]) == {"error": "timeout"}
    child, = children
    assert child.returncode is not None and child.stdout.closed
