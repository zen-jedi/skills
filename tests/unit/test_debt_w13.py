"""debt-w13: the prove-test runner group dies when lcb itself is SIGKILLed (FOLLOWUPS line ~314).

Since debt-w6 the run leads its own session, and lcb kills that group on timeout, error and return and
forwards a supervisor's SIGTERM/SIGHUP to it -- but a SIGKILL of lcb runs no lcb code at all, so the runner
group (pytest and any child a test left behind) kept running. On Linux the run is now led by a tiny
supervisor that arms PR_SET_PDEATHSIG against lcb and kills its own process group when lcb dies outright;
these tests pin that with a real `lcb.py prove-test` whose test starts a marked long-sleeping grandchild,
plus the control that an ordinary run still produces today's receipt. The sleeper helpers and the cleanup
style are the ones `tests/unit/test_prove_test.py` uses (`_kill_sleepers`, marked processes), so a failure
never leaves a 300 s sleeper behind."""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from conftest import LCB_ENTRYPOINT, init_git_repo

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="PR_SET_PDEATHSIG is Linux-only")

PY = sys.executable
BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
OLD_TEST = (
    "import unittest\n\nfrom calc import add\n\n\nclass Old(unittest.TestCase):\n"
    "    def test_zero(self):\n        self.assertEqual(add(0, 0), 0)\n"
)
REGRESSION = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
PYTEST = [PY, "-m", "pytest", "-q"]
TEST = "tests/test_add.py"
_DROP_PREFIXES = ("GIT_", "CLAUDE_", "LCB_", "PYTEST_", "ANTIGRAVITY_", "OPENCODE_", "BASH_FUNC_")


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith(_DROP_PREFIXES)}
    env.pop("PYTHONPATH", None)  # the runs must not depend on the developer's own PYTHONPATH (sitecustomize)
    env.update(HOME=str(home), XDG_CONFIG_HOME=str(home / ".config"), XDG_CACHE_HOME=str(home / ".cache"),
               XDG_DATA_HOME=str(home / ".local/share"), XDG_STATE_HOME=str(home / ".local/state"),
               GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
    env.update(extra)
    return env


def _repo(tmp_path: Path) -> Path:
    """Base commit: buggy `calc.py` and a passing `tests/test_old.py`."""
    return init_git_repo(tmp_path / "repo", files={"calc.py": BUGGY, "tests/test_old.py": OLD_TEST})


def _write(repo: Path, rel: str, text: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _prove(repo: Path, tmp_path: Path, tests: list[str], cmd: list[str]) -> tuple[int, dict[str, Any]]:
    """Run `prove-test` with a private TMPDIR that must be empty again afterwards."""
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    run_env = _env(tmp_path, TMPDIR=str(tmpdir))
    args = ["--repo", str(repo), "prove-test", *[a for t in tests for a in ("--test", t)], "--", *cmd]
    proc = subprocess.run([PY, str(LCB_ENTRYPOINT), *args], cwd=repo, env=run_env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=240, check=False)
    try:
        out = json.loads(proc.stdout)
    except ValueError as exc:
        raise AssertionError(f"non-JSON stdout (rc={proc.returncode}): {proc.stdout!r} {proc.stderr!r}") from exc
    assert list(tmpdir.iterdir()) == [], f"prove-test left temporary files: {list(tmpdir.iterdir())}"
    return proc.returncode, out


def _receipt(repo: Path, out: dict[str, Any]) -> dict[str, Any]:
    receipt = json.loads((repo / ".lcb" / "prove_receipt.json").read_text(encoding="utf-8"))
    assert {k: v for k, v in out.items() if k not in ("ok", "receipt_path")} == receipt
    return receipt


def _group_alive(pgid: int) -> bool:
    """True while the group `pgid` still holds a process (a killed but unreaped zombie counts, as on
    main's `test_prove_test.py`; the polling helper below waits those out)."""
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_group_dead(pgid: int, timeout: float = 10.0) -> bool:
    """Wait until the group is gone, then report it (the same polling helper as `test_prove_test.py`:
    right after a group SIGKILL the killed orphan can still exist as an unreaped zombie in that group)."""
    deadline = time.monotonic() + timeout
    while _group_alive(pgid):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)
    return True


def _sleeper_marker(tmp_path: Path) -> str:
    """A unique marker for this test's sleepers, so a `ps` scan never matches a sibling test's sleepers
    (they run concurrently under -n 4) and a failure cannot leave one behind unnoticed."""
    return f"lcb-sleeper-{uuid.uuid4().hex}"


def _marked_processes(marker: str) -> list[tuple[int, int, str]]:
    """Every process carrying the marker, as (pid, pgid, args): matched in args, never in the pid or
    pgid column, so a sibling test's sleepers (unique markers) never match. `ps` is asked twice for wide
    output (`-eww`): without a terminal it truncates `args=` to 80 columns, which would cut the marker
    out of the sleeper's `-c` command line and make a live sleeper invisible."""
    listed = subprocess.run(["ps", "-eww", "-o", "pid=,pgid=,args="], capture_output=True, text=True).stdout
    found: list[tuple[int, int, str]] = []
    for line in listed.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and marker in parts[2] and parts[0].isdigit() and parts[1].isdigit():
            found.append((int(parts[0]), int(parts[1]), parts[2]))
    return found


def _sleepers(marker: str) -> list[str]:
    """The `args` of every process carrying the marker."""
    return [args for _pid, _pgid, args in _marked_processes(marker)]


def _sleeper_groups(marker: str) -> list[int]:
    """The process groups of every process carrying the marker: the sleeper runs in the runner's group,
    so its pgid is the runner group's too."""
    return sorted({pgid for _pid, pgid, _args in _marked_processes(marker)})


def _kill_sleepers(marker: str) -> None:
    """Kill the process group of every marked sleeper (a failed test must not leave a 300 s sleeper --
    or the runner leading its group -- behind). Only groups found through this test's own marker are
    signalled, so no foreign process group is ever touched. A marked process whose pgid is the test's
    own group (or an unusable id <= 1) is killed by pid alone: a group kill there would take the whole
    test session down with it."""
    mine = os.getpgrp()
    for pid, pgid, _args in _marked_processes(marker):
        if pgid == mine or pgid <= 1:  # never the test's own group, never init's
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            continue
        try:
            os.killpg(pgid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def test_the_runner_group_dies_when_lcb_is_sigkilled(tmp_path: Path) -> None:
    """A SIGKILL of the lcb process runs no lcb code, so debt-w6's forwarding and group kill cannot
    fire; the supervisor that leads the run must still take the whole group -- the runner, and the marked
    grandchild the test started -- down with it, within a few seconds."""
    marker = _sleeper_marker(tmp_path)
    lcb: subprocess.Popen | None = None
    try:
        repo = _repo(tmp_path)
        _write(repo, "calc.py", FIXED)
        _write(repo, TEST, "import subprocess\nimport sys\nimport time\n\nfrom calc import add\n\n"
                           "def test_add():\n"
                           "    assert add(1, 2) == 3\n"
                           f"    subprocess.Popen([sys.executable, '-c', \"import time; time.sleep(300); "
                           f"print('{marker}')\"] )\n"
                           f"    time.sleep(300)  # {marker} (keeps the runner in the run; the\n"
                           "                          # spawned sleeper above carries the marker into ps)\n")
        tmpdir = tmp_path / "tmpdir"
        tmpdir.mkdir(exist_ok=True)
        args = ["--repo", str(repo), "prove-test", "--test", TEST, "--", *PYTEST, TEST]
        lcb = subprocess.Popen([PY, str(LCB_ENTRYPOINT), *args], cwd=repo,
                               env=_env(tmp_path, TMPDIR=str(tmpdir)),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                               errors="replace")
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:  # wait until the sleeper exists, so the kill lands mid-run
            if _sleepers(marker) and lcb.poll() is None:
                break
            assert lcb.poll() is None, f"lcb exited before the sleeper started: {lcb.communicate()}"
            time.sleep(0.2)
        assert _sleepers(marker), "the grandchild sleeper never started"
        groups = _sleeper_groups(marker)  # the sleeper's group is the runner group's
        lcb.kill()  # SIGKILL lcb itself: no lcb code runs, nothing lcb owns can clean up
        lcb.wait(timeout=60)
        # Every process of the runner group -- the runner, the supervisor and the grandchild -- is gone
        # within a few seconds (the supervisor's PR_SET_PDEATHSIG kill, not lcb's).
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and any(_group_alive(pgid) for pgid in groups):
            time.sleep(0.1)
        for pgid in groups:
            assert _wait_group_dead(pgid), f"group {pgid} of the runner survived lcb's SIGKILL"
        assert not _sleepers(marker), "the sleeper survived lcb's SIGKILL"
        assert lcb.returncode == -signal.SIGKILL, lcb.returncode
        assert not (repo / ".lcb" / "prove_receipt.json").is_file()
    finally:
        if lcb is not None and lcb.poll() is None:  # a failed wait must not leak lcb (and its run) too
            lcb.kill()
            lcb.wait(timeout=60)
        _kill_sleepers(marker)


def test_a_normal_prove_test_run_still_produces_today_receipt(tmp_path: Path) -> None:
    """The control: with the supervisor leading the run, an ordinary prove-test run still proves the
    change and writes the same receipt -- verdict, reason, classifications, counts and exit code -- as
    before debt-w13, and leaves no temporary files behind."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    code, out = _prove(repo, tmp_path, [TEST], [*PYTEST, TEST])
    receipt = _receipt(repo, out)
    assert (code, receipt["verdict"], receipt["reason"]) == (0, "PROVEN", None), receipt["base"]
    assert receipt["candidate"]["classification"] == "passed"
    assert receipt["base"]["classification"] == "assertion_failure"
    assert receipt["candidate"]["tests_executed"] == 1
    assert receipt["base"]["tests_executed"] == 1  # prove-test runs the named test only, on both sides
    assert receipt["candidate"]["executed_per_test"] == {TEST: 1}
    assert receipt["base"]["executed_per_test"] == {TEST: 1}
    assert receipt["candidate"]["failures"] == receipt["candidate"]["errors"] == 0
    assert receipt["base"]["failures"] == 1
    assert receipt["base"]["failed_tests"] == [f"{TEST}::test_add"]


def test_a_runner_killed_by_a_signal_keeps_mains_status_and_reason(tmp_path: Path) -> None:
    """A runner that dies from a signal must be reported exactly as on main: the supervisor re-raises the
    signal (SIGKILL cannot be re-armed, so it falls back to the conventional 128+sig only if the signal were
    somehow blocked) and lcb sees the same negative exit code, `no_tests` classification, probe
    `report_error`, empty tail and `candidate_no_tests` reason -- not exit 1 with a supervisor traceback,
    which `_base_reason` would read as a test failure."""
    for sig, name in ((signal.SIGKILL, "SIGKILL"), (signal.SIGTERM, "SIGTERM")):
        repo = _repo(tmp_path / name)
        _write(repo, "calc.py", FIXED)
        _write(repo, TEST, "import os\nimport signal\n\nfrom calc import add\n\n"
                           "def test_add():\n"
                           "    assert add(1, 2) == 3\n"
                           f"    os.kill(os.getpid(), signal.{name})\n")
        code, out = _prove(repo, tmp_path / name, [TEST], [*PYTEST, TEST])
        receipt = _receipt(repo, out)
        cand = receipt["candidate"]
        assert code == 3, (name, code)  # exit EXIT_UNPROVEN, exactly as on main
        assert cand["exit_code"] == -sig, (name, cand)  # main: -9 / -15, never 1 or 127
        assert cand["classification"] == "no_tests", (name, cand)
        assert cand["tests_executed"] == 0, (name, cand)
        assert cand["report_error"] is not None and "probe" in cand["report_error"], (name, cand)
        assert cand["output_tail"] == "", (name, cand)  # no supervisor traceback in the tail
        assert "supervisor" not in cand["output_tail"], (name, cand)
        assert receipt["base"]["classification"] == "assertion_failure", (name, receipt["base"])
        assert (receipt["verdict"], receipt["reason"]) == ("UNPROVEN", "candidate_no_tests"), (name, receipt)


def test_a_runner_that_cannot_be_started_refuses_like_main(tmp_path: Path) -> None:
    """A runner lcb resolves but cannot start (a `pytest` on PATH whose shebang names a deleted interpreter:
    `which` finds it, `execve` fails with ENOENT) must be refused exactly as on main: `missing_binary`,
    exit 5, no receipt -- the supervisor hands the errno back instead of exiting 127 and turning the run
    into a `candidate_no_tests` receipt."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    dead = bindir / "pytest"
    dead.write_text("#!/nonexistent/interpreter/python\n", encoding="utf-8")
    dead.chmod(0o755)
    run_env = _env(tmp_path, PATH=f"{bindir}{os.pathsep}{os.environ['PATH']}")
    args = ["--repo", str(repo), "prove-test", "--test", TEST, "--", "pytest", "-q", TEST]
    proc = subprocess.run([PY, str(LCB_ENTRYPOINT), *args], cwd=repo, env=run_env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=240, check=False)
    assert proc.returncode == 5, proc.stdout  # EXIT_MISSING_BINARY, exactly as on main
    assert "Test command not found" in proc.stdout and "missing_binary" in proc.stdout, proc.stdout
    assert str(dead) in proc.stdout, proc.stdout  # the resolved runner is named, as on main
    assert not (repo / ".lcb" / "prove_receipt.json").is_file()


def test_the_runner_inherits_lcbs_ignored_sigterm(tmp_path: Path) -> None:
    """debt-w6's contract: the runner inherits lcb's signal dispositions, so a lcb started with SIGTERM
    ignored must hand that `SIG_IGN` to the runner, as it would if lcb started the runner directly. The
    supervisor re-arms `SIG_IGN` in the child before the exec (a caught handler would be reset to SIG_DFL
    there anyway); it keeps its own PDEATHSIG handler, so it still dies with lcb while the runner ignores
    the signal."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    disposition = tmp_path / "disposition"
    _write(repo, TEST, "import signal\n\nfrom calc import add\n\n"
                       "def test_add():\n"
                       "    assert add(1, 2) == 3\n"
                       f"    open({str(disposition)!r}, 'w').write(repr(signal.getsignal(signal.SIGTERM)))\n")
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    args = ["--repo", str(repo), "prove-test", "--test", TEST, "--", *PYTEST, TEST]
    # lcb itself runs with SIGTERM ignored, as a supervisor of lcb might start it
    lcb = subprocess.Popen([PY, "-c", "import os, signal, sys\n"
                                      "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                                      "os.execv(sys.argv[1], sys.argv[1:])\n",
                            str(LCB_ENTRYPOINT), *args],
                           cwd=repo, env=_env(tmp_path, TMPDIR=str(tmpdir)),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                           errors="replace")
    try:
        out, err = lcb.communicate(timeout=240)
    finally:
        if lcb.poll() is None:  # a hang must not leave lcb (and its runner group) behind
            lcb.kill()
            lcb.wait()
    assert lcb.returncode == 0, (out, err)
    assert disposition.read_text(encoding="utf-8") == repr(signal.SIG_IGN), disposition.read_text()
    receipt = _receipt(repo, json.loads(out))
    assert (receipt["verdict"], receipt["reason"]) == ("PROVEN", None), receipt["base"]


def test_without_pdeathsig_the_runner_is_the_direct_child(tmp_path: Path,
                                                          monkeypatch: pytest.MonkeyPatch) -> None:
    """The `_PDEATHSIG = False` path (no `prctl`, non-Linux): prove-test starts the runner directly, as
    before debt-w13 -- the runner is lcb's own child, not a supervisor's. An ordinary run still produces
    today's receipt, byte for byte in the fields the control test pins."""
    import lib.prove_test as pt

    seen: list[list[str]] = []
    real_popen = subprocess.Popen

    class _Popen(real_popen):  # records the argv of every process this process starts for the run
        def __init__(self, argv: list[str], **kwargs: Any) -> None:
            seen.append(list(argv))
            super().__init__(argv, **kwargs)

    monkeypatch.setattr(pt, "_PDEATHSIG", False)
    monkeypatch.setattr(pt.subprocess, "Popen", _Popen)
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    args = argparse.Namespace(repo=str(repo), test=[TEST], base_ref="HEAD", cmd=[*PYTEST, TEST], out=None)
    exit_code = pt.handle(args)  # in-process, so the monkeypatched _PDEATHSIG is what the run sees
    assert exit_code == 0
    receipt = json.loads((repo / ".lcb" / "prove_receipt.json").read_text(encoding="utf-8"))
    assert (receipt["verdict"], receipt["reason"]) == ("PROVEN", None), receipt["base"]
    assert receipt["candidate"]["classification"] == "passed"
    assert receipt["base"]["classification"] == "assertion_failure"
    assert receipt["candidate"]["tests_executed"] == 1
    assert receipt["base"]["tests_executed"] == 1
    assert receipt["candidate"]["executed_per_test"] == {TEST: 1}
    assert receipt["base"]["executed_per_test"] == {TEST: 1}
    assert receipt["base"]["failures"] == 1
    # No supervisor anywhere: every process prove-test started is the runner itself (the pytest argv with
    # lcb's flags), started directly -- as on main -- never [python, -I, supervisor.py, ...].
    started = [a for a in seen if os.path.basename(a[0]) != "git"]  # the git calls are not the runner
    assert started, seen
    for argv in started:
        assert "supervisor.py" not in " ".join(argv), argv
        assert argv[:2] != [PY, "-I"], argv
    assert any(PY in a[:4] and "-m" in a[:4] and "pytest" in a for a in started), started  # the runner
