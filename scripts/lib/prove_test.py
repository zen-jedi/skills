"""`prove-test`: do the named test files already pass on the old code (P11.U3)?

The command runs once, on the base snapshot: `--base-ref`'s tree with every changed test path (`is_test_path`,
plus each `--test` file) taken from the working tree's content tree (`compute_tree_hash`, `.lcb` excluded), so
only non-test code goes back to the base. The snapshot is materialised with git plumbing (`read-tree` +
`checkout-index` into a private index and a temporary directory outside the repository): no hook runs, no
`git worktree` entry is made, and the repository's index and working tree are never written. Only
`.lcb/prove_receipt.json` is written. `.lcb/` is left out of the snapshot, even where `--base-ref` tracks it.

- `PROVEN` (exit 0): a named file failed or errored on the base, whatever the kind.
- `UNPROVEN`, `base_passed` (exit 3): tests of the named files ran on the base and none failed or errored.
- `UNPROVEN`, `test_not_executed` (exit 0, a note): no test of the named files is known to have run or failed.

The runner (the command's program, and the program `uv run` wraps) is never a path into the snapshot: a
relative path is refused, a bare name is resolved on PATH before the snapshot becomes the working directory,
and a program that resolves inside the repository is refused (`unsupported_test_runner`). The launch uses the
selected external executable. Python still receives the original venv path as argv[0].

Only the named files count. pytest's own reports say which node ran or failed, through a probe plugin with a
per-run module name and nonce; the JUnit report, which a test can rewrite, is not read. unittest's closing
summary on stderr does not name files, so it counts only when every target of the command is a `--test` file
that no package or extension module in the snapshot shadows. Output that cannot be read counts as nothing.
Code under test runs in-process with the runner and can still imitate either; the proof is not tamper-proof
against it.
On Linux the run is led by a tiny supervisor (`_SUPERVISOR_SOURCE`) that arms PR_SET_PDEATHSIG against lcb
and kills its own process group -- the runner and everything it started -- when lcb dies outright
(debt-w13); without `prctl` the runner is started directly, as before.
"""

from __future__ import annotations

import argparse
import codecs
import contextlib
import dataclasses
import io
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from . import process_group
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    compute_tree_hash,
    head_sha,
    is_test_path,
    json_emit,
    repo_root,
    run_git,
    without_crash_hook,
    without_graft_env,
    write_state_file,
)
from .junit import (
    _PYTEST_EXES,
    _python_m_pytest_args,
    is_pytest_command,
    is_unittest_command,
    uv_run_command,
    with_pytest_flags,
)
from .shell_commands import _PYTHON_EXE_RE

RECEIPT_REL = ".lcb/prove_receipt.json"
SCHEMA_VERSION = "2.0"
# How much of each captured runner stream is kept (characters, after newline normalisation): the receipt's
# `output_tail` is the last this many characters of stdout-then-stderr, never a whole stream in memory.
_OUTPUT_TAIL = 2000
# unittest's closing lines: "Ran 3 tests in 0.001s", then "OK", "OK (skipped=1)", "FAILED (failures=1, errors=2)"
# or "NO TESTS RAN". A count with more digits than any real run has is no summary.
_UNITTEST_RAN_RE = re.compile(r"Ran ([0-9]{1,18}) tests? in [0-9]+(?:\.[0-9]+)?s\s*$")
_UNITTEST_RESULT_RE = re.compile(r"(?:OK|FAILED|NO TESTS RAN)(?: \(([^)]*)\))?\s*$")
_UNITTEST_COUNT_RE = re.compile(
    r"(skipped|expected failures|failures|errors|unexpected successes)=([0-9]{1,18})(?![0-9])")
_SUMMARY_TOKENS = ("Ran ", "OK", "FAILED", "NO TESTS RAN")
# A line longer than one piece is never held whole.
_SUMMARY_LINE_PIECE = 8192
_UNITTEST_VALUE_OPTS = ("-k", "--durations")
# Git variables that would point a `git` the tests start at the repository instead of the snapshot.
_GIT_LOCATION_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX")
_PROBE_PREFIX = "lcb_prove_probe_"
_PROBE_ENV = "LCB_PROVE_PROBE_OUT"
# The node ids pytest's own reports say ran, failed or errored (setup, teardown, collection). The nonce lives in
# the source, never in argv or the environment; the output path is popped from the environment on import.
_PROBE_SOURCE = '''"""lcb prove-test probe: the node ids that ran, failed or errored."""
import json
import os

_NONCE = @NONCE@
_OUT = os.environ.pop(@ENV@, "")
_ran = set()
_failures = set()
_errors = set()


def pytest_runtest_logreport(report):
    if report.when == "call" and report.outcome in ("passed", "failed"):
        _ran.add(report.nodeid)
    if report.failed:
        (_failures if report.when == "call" else _errors).add(report.nodeid)


def pytest_collectreport(report):
    if report.failed:
        _errors.add(report.nodeid)


def pytest_sessionfinish(session):
    if _OUT:
        with open(_OUT, "w", encoding="utf-8") as fh:
            json.dump({"nonce": _NONCE, "ran": sorted(_ran), "failures": sorted(_failures),
                       "errors": sorted(_errors)}, fh)
'''

# debt-w13: the runner's group leader. lcb starts this supervisor instead of the runner itself, and the
# supervisor starts the real runner as its own child in the same process group (the group lcb kills on
# timeout, error and return). The supervisor is the session leader (lcb's `start_new_session=True`), so its
# pid is the group's pgid and everything the runner starts joins it. It arms PR_SET_PDEATHSIG(SIGRTMIN)
# against lcb, so a SIGKILL of lcb -- where no lcb code can run, so debt-w6's signal forwarding and group
# kill cannot fire -- still reaches the supervisor, whose handler kills the whole group: the runner, its
# workers and any child a test left behind. PDEATHSIG fires when the *creating thread* exits, not the
# process; prove-test starts the runner from lcb's main thread only (the one thread that lives as long as
# the process), so lcb's normal path never triggers it early. Where `prctl` is missing (non-Linux) lcb
# starts the runner directly, keeping today's behaviour there.
_SUPERVISOR_SOURCE = '''"""debt-w13: the runner group leader -- dies with lcb, taking the whole group with it."""
import ctypes
import os
import signal
import subprocess
import sys

PR_SET_PDEATHSIG = 1
parent = int(sys.argv[1])
executable = sys.argv[3]  # selected external file, independent of the runner's venv argv[0]
runner = sys.argv[4:]


def _kill_group(*_args):  # a signal handler is handed (signum, frame); it may also be called directly
    try:
        os.killpg(0, signal.SIGKILL)  # this leader's own group: the runner and everything it started
    except OSError:
        pass
    os._exit(0)


# A group SIGTERM belongs to the runner. Keep its inherited disposition in both processes.
# Only the supervisor needs to receive the kernel's parent-death notification.
death_signal = signal.SIGRTMIN
ignored = signal.signal(death_signal, _kill_group) == signal.SIG_IGN
blocked = death_signal in signal.pthread_sigmask(signal.SIG_UNBLOCK, {death_signal})


def restore_runner_signals():
    if ignored:
        signal.signal(death_signal, signal.SIG_IGN)
    if blocked:
        signal.pthread_sigmask(signal.SIG_BLOCK, {death_signal})


try:
    ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, death_signal, 0, 0, 0)
except (AttributeError, OSError):
    pass  # no prctl here: today's behaviour, the runner runs on without a death signal
if os.getppid() != parent:  # lcb died before the death signal was armed: the fork/prctl race guard
    _kill_group()
try:
    # This supervisor is single-threaded. Caught handlers reset on exec.
    proc = subprocess.Popen(runner, executable=executable,
                            preexec_fn=restore_runner_signals if ignored or blocked else None)
except OSError as exc:
    # debt-w13 review: lcb's own Popen would have raised this OSError; hand its errno back so lcb can
    # raise it again in its own process (the file is read after the leader is reaped, then removed).
    try:
        with open(sys.argv[2], "w") as fh:  # sys.argv[2]: the supervisor error file lcb reads back
            fh.write(str(exc.errno if exc.errno is not None else 0))
    except OSError:
        pass
    os._exit(127)
code = proc.wait()
if code < 0:  # the runner died from a signal: die from it too, so lcb observes the same status
    sig = -code
    if sig != signal.SIGKILL:  # SIGKILL/SIGSTOP cannot be caught, so re-arming them would raise EINVAL
        signal.signal(sig, signal.SIG_DFL)
    os.kill(os.getpid(), sig)
    os._exit(128 + sig)  # unreachable for SIGKILL; the fallback if the signal is somehow blocked
os._exit(code)
'''


def _pdeathsig() -> bool:
    """True where the supervisor's `PR_SET_PDEATHSIG` can be armed: Linux with a `prctl` in the C library.
    Everywhere else (no `prctl` -- macOS, Windows, a bare libc) prove-test keeps today's behaviour and
    starts the runner directly, so lcb does not fail there; the supervisor above degrades the same way
    should `prctl` disappear between this check and its own call."""
    if sys.platform != "linux":
        return False
    try:
        import ctypes  # late: prove_test is imported by lcb.py, so a CPython without
    except ImportError:  # _ctypes must not break the whole CLI over an optional supervisor
        return False
    try:
        ctypes.CDLL(None, use_errno=True).prctl  # noqa: B018 - the attribute lookup is the check
    except (AttributeError, OSError):
        return False
    return True


_PDEATHSIG = _pdeathsig()


def _snapshot_error(what: str, stderr: str) -> LcbError:
    return LcbError(
        f"git {what} failed while building a prove-test snapshot: {stderr.strip()[-500:]}",
        EXIT_MISSING_BINARY,
        code="prove_snapshot_failed",
        details={"git": what, "stderr": stderr.strip()[-2000:]},
    )


def _git(root: Path, args: list[str], index: Path | None = None, stdin: str | None = None) -> str:
    env = {"GIT_INDEX_FILE": str(index)} if index is not None else None
    res = run_git(root, args, env=env, stdin=stdin)
    if res.returncode != 0:
        raise _snapshot_error(" ".join(args[:2]), res.stderr)
    return res.stdout


def _tree_entries(root: Path, tree: str) -> dict[str, str]:
    """`path -> "<mode> <type> <oid>\\t<path>"` for every non-tree entry of `tree` (no pathspec matching)."""
    out: dict[str, str] = {}
    for entry in _git(root, ["ls-tree", "-r", "-z", "--full-tree", tree]).split("\0"):
        if entry:
            out[entry.partition("\t")[2]] = entry
    return out


def _changed_paths(root: Path, base_sha: str, tree: str) -> list[str]:
    raw = _git(root, ["diff-tree", "-r", "-z", "--no-renames", "--name-status", base_sha, tree])
    items = raw.split("\0")
    return [items[i + 1] for i in range(0, len(items) - 1, 2) if items[i]]


def _index(tmp: Path) -> Path:
    return tmp / f"index-{secrets.token_hex(8)}"


def _base_tree(root: Path, base_sha: str, cand: dict[str, str], keep: list[str], tmp: Path) -> str:
    """`base_sha`'s tree with every path in `keep` set to its candidate entry, or removed (mode 0), and
    without `.lcb` (lcb's state, which the candidate tree never holds)."""
    index = _index(tmp)
    try:
        _git(root, ["read-tree", base_sha], index)
        _git(root, ["rm", "-r", "-f", "-q", "--cached", "--ignore-unmatch", "--", ".lcb"], index)
        zero = "0" * len(base_sha)
        lines = [cand[rel] if rel in cand else f"0 {zero}\t{rel}" for rel in keep]
        if lines:
            _git(root, ["update-index", "-z", "--index-info"], index, stdin="".join(f"{line}\0" for line in lines))
        return _git(root, ["write-tree"], index).strip()
    finally:
        index.unlink(missing_ok=True)


def _remove_tree(path: Path) -> None:
    """Remove `path`, first making every directory a run left unreadable or unwritable usable again.

    Removal is attempted as hard as it can be (a second pass once every directory is usable again); what is
    left behind is the caller's to refuse on (`_run` checks `lexists`), never a silent success."""
    if not os.path.lexists(path):
        return
    try:
        if not path.is_symlink():
            os.chmod(path, 0o700)
    except OSError:
        pass
    for dirpath, dirnames, _files in os.walk(path):
        for name in dirnames:
            sub = os.path.join(dirpath, name)
            try:
                if not os.path.islink(sub):
                    os.chmod(sub, 0o700)
            except OSError:
                pass
    try:
        shutil.rmtree(path)
    except OSError:
        shutil.rmtree(path, ignore_errors=True)


def _materialise(root: Path, tree: str, tmp: Path) -> tuple[Path, Path]:
    """Check `tree` out into `<run dir>/snap/<repo name>` and return `(snapshot, <run dir>/run)`.

    `tmp` holds nothing else while the run lasts: the private index is gone before it starts."""
    rundir = Path(tempfile.mkdtemp(dir=tmp))
    dest, work = rundir / "snap" / root.name, rundir / "run"
    dest.mkdir(parents=True)
    for sub in ("tmp", "pycache", "probe"):
        (work / sub).mkdir(parents=True)
    index = _index(tmp)
    try:
        _git(root, ["read-tree", tree], index)
        _git(root, ["checkout-index", "-a", "-f", f"--prefix={dest}/"], index)
    finally:
        index.unlink(missing_ok=True)
    return dest, work


def _pytest_result(result: dict[str, Any], probe: Path, nonce: str, tests: list[str]) -> None:
    """Fill `result` with what the probe saw of the `tests` files; a node id starts with its file's path."""
    try:
        data = json.loads(probe.read_text(encoding="utf-8"))
        if data["nonce"] != nonce:
            raise ValueError("it lacks this run's nonce")
        ran, failures, errors = ([node for node in data[key] if node.split("::", 1)[0] in tests]
                                 for key in ("ran", "failures", "errors"))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        result["report_error"] = f"lcb's prove-test probe left no usable output ({exc})"
        return
    result.update(tests_executed=len(ran), failures=len(failures), errors=len(errors),
                  failed_tests=sorted({*failures, *errors}))


def _unittest_targets(cmd: list[str]) -> list[str] | None:
    """The test names a `python -m unittest` command passes (paths or dotted names); None for discovery."""
    start, module = uv_run_command(cmd) or (0, False)
    first = start + 1 if module else _python_m_pytest_args(cmd, start, "unittest")
    if first is None:
        return None
    args, targets, i = cmd[first:], [], 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            targets += args[i + 1:]
            break
        if arg.startswith("-") and arg != "-":
            i += 2 if arg in _UNITTEST_VALUE_OPTS else 1
            continue
        targets.append(arg)
        i += 1
    if not targets or targets[0].lower() == "discover":
        return None
    return targets


def _unittest_target_file(target: str, tests: list[str]) -> str | None:
    name = target.replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    if name.endswith(".py"):
        return name if name in tests else None
    for rel in tests:
        module = rel[: -len(".py")].replace("/", ".")
        if rel.endswith(".py") and (name == module or name.startswith(module + ".")):
            return rel
    return None


def _shadowed_tests(tests: list[str], paths: set[str]) -> set[str]:
    """`--test` files whose dotted module name (what `python -m unittest` imports, from the snapshot root)
    loads something else among the snapshot's `paths`: a package `<module>/__init__.*` or an extension module
    beside the file wins over it, and a module file `<dir>.py` / `.pyc` / extension wins over a parent directory
    that is not a regular package."""
    out: set[str] = set()
    modules: set[str] = set()
    exts: set[str] = set()
    for path in paths:
        head, _, name = path.rpartition("/")
        low = name.lower()
        if low.endswith((".py", ".pyc")):
            modules.add(path.rsplit(".", 1)[0])
        elif low.endswith((".so", ".pyd")):
            ext = f"{head}/{name.split('.', 1)[0]}" if head else name.split(".", 1)[0]
            modules.add(ext)
            exts.add(ext)
    for rel in tests:
        parts = rel[: -len(".py")].split("/")
        for i in range(1, len(parts) + 1):
            stem = "/".join(parts[:i])
            package = f"{stem}/__init__" in modules
            if i == len(parts):
                if package or stem in exts:
                    out.add(rel)
            elif not package and stem in modules:
                out.add(rel)
                break
    return out


def _unittest_summary(stream: Any) -> dict[str, int]:
    """The counts of the one closing summary in a captured stream (a binary file positioned at its start).

    Read one `readline` piece at a time, so a runner that prints without bound cannot grow this process's memory.
    The run controls this output: no summary, more than one, or a summary-shaped line too long to hold whole is
    a ValueError, never a guess."""
    ran_lines = result_lines = 0
    counts = {"ran": 0}
    text = io.TextIOWrapper(stream, encoding="utf-8", errors="replace", newline=None)
    try:
        while piece := text.readline(_SUMMARY_LINE_PIECE):
            if len(piece) == _SUMMARY_LINE_PIECE and not piece.endswith("\n"):
                if piece.startswith(_SUMMARY_TOKENS):
                    raise ValueError("unittest printed a summary line too long to read whole")
                while len(piece) == _SUMMARY_LINE_PIECE and not piece.endswith("\n"):
                    piece = text.readline(_SUMMARY_LINE_PIECE)
            elif ran := _UNITTEST_RAN_RE.match(piece):
                ran_lines += 1
                counts["ran"] = int(ran.group(1))
            elif verdict := _UNITTEST_RESULT_RE.match(piece):
                result_lines += 1
                counts.update((key, int(n)) for key, n in _UNITTEST_COUNT_RE.findall(verdict.group(1) or ""))
    finally:
        text.detach()  # the caller owns the underlying file
    if (ran_lines, result_lines) != (1, 1):
        raise ValueError(f"unittest printed {ran_lines} 'Ran N tests' and {result_lines} result lines")
    return counts


def _unittest_result(result: dict[str, Any], cmd: list[str], stderr: Any, tests: list[str],
                     shadowed: set[str]) -> None:
    """Fill `result` from unittest's summary on stderr, which does not say which file a test is in: it counts
    only when every target of the command is a `--test` file and is what its module name imports."""
    files = {_unittest_target_file(target, tests) for target in _unittest_targets(cmd) or []}
    if not files or None in files:
        result["report_error"] = "unittest does not name files; the command must name --test files only"
        return
    if files & shadowed:
        result["report_error"] = (f"{', '.join(sorted(files & shadowed))} is not what unittest imports: a package "
                                  "or module in the snapshot shadows its name")
        return
    try:
        counts = _unittest_summary(stderr)
    except ValueError as exc:
        result["report_error"] = str(exc)
        return
    result["tests_executed"] = max(0, counts["ran"] - counts.get("skipped", 0) - counts.get("expected failures", 0))
    result["failures"] = counts.get("failures", 0) + counts.get("unexpected successes", 0)
    result["errors"] = counts.get("errors", 0)


def _run(cmd: list[str], root: Path, tree: str, tests: list[str], tmp: Path, shadowed: set[str],
         *, runner: _Runner | None = None) -> dict[str, Any]:
    """Check `tree` out, run `cmd` in it and record which tests of the `tests` files ran and failed; the run
    directory is gone again when this returns (a run that leaves it behind is refused)."""
    cwd, rundir = _materialise(root, tree, tmp)
    try:
        return _run_in(cmd, cwd, rundir, tests, tmp, shadowed, runner=runner)
    finally:
        _remove_tree(rundir.parent)
        if os.path.lexists(rundir.parent):
            raise LcbError(f"prove-test could not remove its run directory {rundir.parent}", EXIT_MISSING_BINARY,
                           code="prove_snapshot_failed", details={"path": str(rundir.parent)})


def _stream_tail(stream: Any, limit: int = _OUTPUT_TAIL, chunk: int = 8192) -> str:
    """The last `limit` characters of `stream`'s bytes, decoded as UTF-8 with errors replaced and CRLF and lone
    CR newlines normalised to LF (what `subprocess.run(text=True)` would have returned), read in fixed-size
    chunks: only the tail is ever held, so a runner that prints without bound cannot grow this process's
    memory. A CR at a chunk boundary is held back until the next chunk, so a CRLF split across chunks still
    normalises to one LF; a multibyte character split across chunks is handled by the incremental decoder."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    tail, pending_cr = "", False
    while True:
        data = stream.read(chunk)
        text = "\r" + decoder.decode(data, not data) if pending_cr else decoder.decode(data, not data)
        pending_cr = bool(data) and text.endswith("\r")
        if pending_cr:
            text = text[:-1]
        tail = (tail + text.replace("\r\n", "\n").replace("\r", "\n"))[-limit:]
        if not data:
            return tail


@contextlib.contextmanager
def _runner_signals(pgid: list[int], pending: list[int],
                    reaped: list[bool]) -> Iterator[Callable[[], None]]:
    """While a runner is running, forward SIGTERM/SIGHUP to its process group.

    The runner leads its own session (debt-w6), so a supervisor that signals lcb's process group (GNU
    timeout, driver_adapters' worker kills, a closing terminal's SIGHUP) no longer reaches it: these
    handlers kill the runner's group and then re-raise the signal under its previous disposition, so lcb
    still ends with the conventional status instead of leaving the runner behind. SIGINT already raises
    KeyboardInterrupt, whose unwind runs the group kill in `_run_in`'s finally. Three windows:
    before the pgid is known (after the fork, before the append) the signal is only recorded in `pending`
    and delivered right after the append by the yielded `drain`; while the runner runs it is delivered at
    once; once the leader is being reaped (`reaped`, the pgid cleared because it can be recycled) it is
    re-raised without killing anything, as on main. Main thread only (signal handlers cannot be installed
    elsewhere); a SIGKILL of lcb itself is closed on Linux by the debt-w13 supervisor's PR_SET_PDEATHSIG
    and stays open elsewhere (FOLLOWUPS)."""
    def reraise(signum: int) -> None:
        signal.signal(signum, previous.get(signum, signal.SIG_DFL))
        os.kill(os.getpid(), signum)  # re-raise under the previous disposition (default: conventional status)

    def deliver(signum: int) -> None:
        _kill_runner_group(pgid[0])
        reraise(signum)

    def forward(signum: int, _frame: Any) -> None:
        if pgid:
            deliver(signum)
        elif reaped:
            reraise(signum)  # the group is gone and the pgid can be recycled: kill nothing, just re-raise
        else:
            pending.append(signum)  # too early: the runner exists but its group is not known yet; drain
            # delivers it right after the append, so it is never lost and never kills a stranger

    def drain() -> None:
        while pending:
            deliver(pending.pop(0))

    previous: dict[int, Any] = {}
    try:
        for sig in (signal.SIGTERM, signal.SIGHUP):
            try:
                handler = signal.getsignal(sig)  # read the disposition BEFORE installing forward, so a
            except (ValueError, OSError):  # signal in the gap cannot be recorded as pending and later
                continue  # re-raised with SIG_DFL under an ignored disposition (nohup)
            if handler == signal.SIG_IGN:  # an ignored signal (e.g. under nohup) must stay ignored: the
                continue  # runner inherits "ignore" from lcb, as it would on main
            try:
                signal.signal(sig, forward)
            except (ValueError, OSError):
                continue  # not the main thread (or unsupported here): leave the disposition alone
            previous[sig] = handler  # recorded before forward is installed: reraise never sees SIG_DFL
        yield drain
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
        while pending:  # a signal recorded before the append, with no drain ever running (e.g. Popen
            os.kill(os.getpid(), pending.pop(0))  # raised): re-deliver it now, under the restored handler


def _kill_runner_group(pgid: int) -> None:
    """Kill the runner's process group; a group that is already gone is fine."""
    try:
        os.killpg(pgid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _run_in(cmd: list[str], cwd: Path, rundir: Path, tests: list[str], tmp: Path,
            shadowed: set[str], *, runner: _Runner | None = None) -> dict[str, Any]:
    from .ci_guard import _pycache_argv

    env = without_crash_hook(without_graft_env(os.environ.copy()))
    for key in (*_GIT_LOCATION_ENV, _PROBE_ENV):
        env.pop(key, None)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTEST_ADDOPTS="", PYTEST_PLUGINS="", PWD=str(cwd),
               TMPDIR=str(rundir / "tmp"), PYTHONPYCACHEPREFIX=str(rundir / "pycache"),
               GIT_CEILING_DIRECTORIES=str(tmp))
    pytest = is_pytest_command(cmd)
    probe_out, nonce = rundir / "probe.json", secrets.token_hex(16)
    argv = cmd
    if pytest:
        module = _PROBE_PREFIX + secrets.token_hex(8)
        source = _PROBE_SOURCE.replace("@NONCE@", repr(nonce)).replace("@ENV@", repr(_PROBE_ENV))
        (rundir / "probe" / f"{module}.py").write_text(source, encoding="utf-8")
        env[_PROBE_ENV] = str(probe_out)
        env["PYTHONPATH"] = os.pathsep.join(p for p in (str(rundir / "probe"), env.get("PYTHONPATH")) if p)
        # After the command's own options and `addopts`, so neither can move the node ids, drop the probe or
        # write a JUnit report outside the run directory.
        argv = with_pytest_flags(cmd, [f"--junitxml={rundir / 'report.xml'}", f"--rootdir={cwd}",
                                       "-p", "no:cacheprovider", "-p", module])
    argv = _pycache_argv(argv, str(rundir / "pycache"))
    # Popen's executable selects the file without rewriting argv[0]. Replacing
    # argv[0] with realpath would make Python ignore the selected pyvenv.cfg.
    executable = runner.path if runner else argv[0]
    if _PDEATHSIG:
        # debt-w13: the supervisor leads the run's session and group and dies with lcb (see its source
        # above). It is started with `-I` so a `sitecustomize` on PYTHONPATH never initialises *the
        # supervisor*, only the runner it starts, which inherits the environment untouched. The runner argv,
        # already carrying lcb's pytest flags and `-X pycache_prefix`, rides behind the supervisor's own
        # arguments unchanged.
        (rundir / "supervisor.py").write_text(_SUPERVISOR_SOURCE, encoding="utf-8")
        argv = [sys.executable, "-I", str(rundir / "supervisor.py"), str(os.getpid()),
                str(rundir / "supervisor.err"), executable, *argv]
        executable = sys.executable
    try:
        # Bounded capture: the runner writes to private temporary files, so neither stream is ever held whole.
        # Each stream's tail is a true suffix, so their concatenation cut to _OUTPUT_TAIL is the same tail a
        # full capture would have produced.
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            # The run leads its own session (debt-w6; on Linux through the debt-w13 supervisor, elsewhere the
            # runner itself), so its whole process group (a worker or a child a test left behind) can be
            # killed once it has returned; a worker that calls setsid itself escapes this (FOLLOWUPS, the
            # accepted line-268 limit). While it runs, a supervisor's SIGTERM/SIGHUP is forwarded to its
            # group (`_runner_signals`), and on Linux a SIGKILL of lcb itself is closed by the supervisor's
            # PR_SET_PDEATHSIG; the leader is reaped by `wait()` only after the group kill (see the waitid
            # note below).
            runner_pgid: list[int] = []  # the running runner's group, once its leader exists
            pending: list[int] = []  # SIGTERM/SIGHUP that arrived before the pgid was known
            reaped: list[bool] = []  # the leader is being reaped: its pgid may be recycled
            with _runner_signals(runner_pgid, pending, reaped) as drain:
                if runner:
                    runner.check(cmd)
                leader = subprocess.Popen(argv, executable=executable, cwd=str(cwd), env=env,
                                          stdout=out, stderr=err, start_new_session=True)
                runner_pgid.append(leader.pid)
                drain()  # a signal from the fork window is delivered now that the group is known
                owned = True
                denied = False
                try:
                    process_group.exited(leader.pid, block=True)
                except process_group.OwnershipLost:
                    owned = False
                    raise
                finally:
                    try:
                        if owned:
                            process_group.send(leader, signal.SIGKILL)
                    except process_group.GroupError:
                        denied = True
                        raise
                    finally:
                        # Disarm forwarding before the only reap, even on a denied sweep.
                        reaped.append(True)
                        runner_pgid.clear()
                        if denied:
                            process_group.abort_leader(leader)
                        elif owned:
                            returncode = leader.wait()
                if _PDEATHSIG and (rundir / "supervisor.err").is_file():
                    # debt-w13 review: the runner could not be started (the supervisor's Popen failed where
                    # lcb's own would have): re-raise the same OSError here, so the handling -- missing_binary
                    # for ENOENT, an ordinary OSError otherwise -- is exactly the one of the direct start.
                    try:
                        errno = int((rundir / "supervisor.err").read_text(encoding="utf-8") or "0")
                    except ValueError:
                        errno = 0
                    (rundir / "supervisor.err").unlink(missing_ok=True)
                    raise OSError(errno, os.strerror(errno) if errno else "the runner could not be started",
                                  cmd[0])
            out.seek(0)
            err.seek(0)
            output = _stream_tail(out) + _stream_tail(err)
            result: dict[str, Any] = {"exit_code": returncode, "tests_executed": 0, "failures": 0, "errors": 0,
                                      "failed_tests": [], "report_error": None,
                                      "output_tail": output[-_OUTPUT_TAIL:]}
            if pytest:
                _pytest_result(result, probe_out, nonce, tests)
            else:
                err.seek(0)
                _unittest_result(result, cmd, err, tests, shadowed)
    except FileNotFoundError as exc:
        raise LcbError(f"Test command not found: {cmd[0]}", EXIT_MISSING_BINARY, code="missing_binary",
                       details={"executable": cmd[0], "cmd": cmd}) from exc
    return result


def _missing(item: str, why: str) -> LcbError:
    return LcbError(f"--test {item}: {why}", EXIT_CLI_ERROR, code="missing_target", details={"path": item})


def _tests(root: Path, raw: list[str]) -> list[str]:
    """Repository-relative `--test` paths: regular files reached without a symlink or `..`, and test paths."""
    out: list[str] = []
    for item in raw:
        text = item.replace("\\", "/")
        full = Path(text) if Path(text).is_absolute() else root / text
        lexical = Path(os.path.normpath(full))
        try:
            rel = lexical.relative_to(root).as_posix()
        except ValueError:
            raise _missing(item, "outside the repository") from None
        if rel == "." or ".." in PurePosixPath(text).parts or rel.split("/")[0] == ".git":
            raise _missing(item, "not a file path inside the working tree")
        if os.path.realpath(full) != str(lexical) or not lexical.is_file() or lexical.is_symlink():
            raise _missing(item, "not a regular file reached without a symlink")
        if not is_test_path(rel):
            raise LcbError(f"{rel} is not a test path (git_ops.is_test_path)", EXIT_CLI_ERROR,
                           code="not_a_test_path", details={"path": rel})
        if rel not in out:
            out.append(rel)
    return out


def _within(path: str, roots: list[str]) -> bool:
    return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _role(name: str) -> str:
    low = name.lower()
    if low in _PYTEST_EXES:
        return "pytest"
    if low in ("uv", "uv.exe"):
        return "uv"
    return "python" if _PYTHON_EXE_RE.match(name) else ""


def _runner_error(cmd: list[str], program: str, why: str) -> LcbError:
    return LcbError(f"prove-test runs pytest or `python -m unittest` from outside the repository only; {program!r} "
                    f"{why}. Next: name the runner on PATH or by an absolute path outside the repository.",
                    EXIT_CLI_ERROR, code="unsupported_test_runner", details={"cmd": cmd, "program": program})


def _runner_identity(path: str) -> tuple[int, int, int, int, int]:
    info = os.stat(path)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@dataclasses.dataclass(frozen=True)
class _Runner:
    """Bind the run to one external launcher.

    A path and stat check catches persistent changes around the run. It does
    not lock the filesystem or freeze the interpreter's dependencies.
    """

    path: str
    identity: tuple[int, int, int, int, int]

    def check(self, cmd: list[str]) -> None:
        try:
            if os.path.realpath(cmd[0]) == self.path and _runner_identity(self.path) == self.identity:
                return
        except OSError:
            pass
        raise _runner_error(cmd, cmd[0], "changed during prove-test")


def _resolve_runner(cmd: list[str], roots: list[str]) -> tuple[list[str], str]:
    """`(cmd with its program as an absolute path, that path's real path)`, fixed before the snapshot becomes
    the working directory. A relative path (it would run a file of the snapshot) is refused; so is a program
    that resolves inside `roots`, and a link inside them whose target is not the same kind of runner."""
    seps = tuple(sep for sep in (os.sep, os.altsep, "/") if sep)
    uv = uv_run_command(cmd)
    if uv and not uv[1] and uv[0] < len(cmd) and any(sep in cmd[uv[0]] for sep in seps):
        raise _runner_error(cmd, cmd[uv[0]], "is a path `uv run` would resolve in the snapshot")
    program = cmd[0]
    if any(sep in program for sep in seps):
        if not os.path.isabs(program):
            raise _runner_error(cmd, program, "is a relative path, which runs a file of the snapshot")
        found: str | None = program
    else:
        found = shutil.which(program, path=os.environ.get("PATH", os.defpath))
        if found is None:
            raise LcbError(f"Test command not found: {program}", EXIT_MISSING_BINARY, code="missing_binary",
                           details={"executable": program, "cmd": cmd})
    lexical = os.path.normpath(os.path.abspath(found))
    real = os.path.realpath(lexical)
    if _within(real, roots):
        raise _runner_error(cmd, program, f"resolves to {real}, inside the repository")
    if _within(lexical, roots) and _role(os.path.basename(real)) != _role(os.path.basename(lexical)):
        raise _runner_error(cmd, program, f"is a link inside the repository to {real}, which is not that runner")
    return [lexical, *cmd[1:]], real


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def handle(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    cmd = list(args.cmd or [])
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        raise LcbError("Missing test command after `--`", EXIT_CLI_ERROR, code="missing_cmd")
    if not (is_pytest_command(cmd) or is_unittest_command(cmd)):
        raise LcbError("prove-test runs pytest or `python -m unittest` commands only", EXIT_CLI_ERROR,
                       code="unsupported_test_runner", details={"cmd": cmd})
    roots = sorted({str(root), os.path.realpath(root)})
    run_cmd, runner_real = _resolve_runner(cmd, roots)
    for rel, is_dir in ((".lcb", True), (RECEIPT_REL, False)):  # refuse before running; write_state_file re-checks
        path = root / rel
        if path.is_symlink() or (os.path.lexists(path) and not (path.is_dir() if is_dir else path.is_file())):
            raise LcbError(f"{rel} is a symlink or not a regular {'directory' if is_dir else 'file'}; lcb never "
                           "writes its state through one", EXIT_POLICY_FAIL, code="invalid_path",
                           details={"path": rel})
    tests = _tests(root, list(args.test or []))
    if not tests:
        raise LcbError("Name at least one --test file", EXIT_CLI_ERROR, code="missing_target")
    base_ref = str(args.base_ref)
    res = run_git(root, ["rev-parse", "--verify", "--quiet", f"{base_ref}^{{commit}}"])
    base_sha = res.stdout.strip()
    if base_ref.startswith("-") or res.returncode != 0 or not base_sha:
        raise LcbError(f"Cannot resolve --base-ref {base_ref!r} to a commit", EXIT_CLI_ERROR,
                       code="invalid_base_ref", details={"base_ref": base_ref})
    from .policy import policy_ref, read_policy_at, require_verify_command
    from .triage import read_active_scope

    ref = policy_ref(read_active_scope(root) or None)
    require_verify_command(cmd, read_policy_at(root, ref), ref)

    tmp = Path(tempfile.mkdtemp(prefix="lcb-prove-")).resolve()
    try:
        if tmp == root or root in tmp.parents:
            raise LcbError("TMPDIR is inside the repository; prove-test snapshots must live outside it. Next: set "
                           "TMPDIR to a directory outside the repository and rerun.", EXIT_CLI_ERROR,
                           code="invalid_tmpdir", details={"tmpdir": str(tmp)})
        if _within(runner_real, [str(tmp)]):
            raise _runner_error(cmd, cmd[0], f"resolves to {runner_real}, inside prove-test's snapshot directory")
        started = _now()
        head = head_sha(root)
        tree_hash = compute_tree_hash(root, exclude_lcb=True)
        cand_entries = _tree_entries(root, tree_hash)
        for rel in tests:  # an ignored file is not part of the tree the run sees
            if cand_entries.get(rel, "").split(" ", 1)[0] not in ("100644", "100755"):
                raise _missing(rel, "not a regular file in the working tree's content tree (ignored?)")
        # `.lcb/` is lcb's state, never code: the candidate tree leaves it out even when the base tracked it.
        changes = [rel for rel in _changed_paths(root, base_sha, tree_hash) if rel.split("/", 1)[0] != ".lcb"]
        keep = sorted({rel for rel in changes if is_test_path(rel)} | set(tests))
        non_test = sorted(rel for rel in changes if rel not in keep)
        base_tree = _base_tree(root, base_sha, cand_entries, keep, tmp)
        pytest = is_pytest_command(cmd)
        shadowed = set() if pytest else _shadowed_tests(tests, set(_tree_entries(root, base_tree)))
        try:
            runner = _Runner(runner_real, _runner_identity(runner_real))
        except FileNotFoundError as exc:
            raise LcbError(f"Test command not found: {cmd[0]}", EXIT_MISSING_BINARY, code="missing_binary",
                           details={"executable": cmd[0], "cmd": cmd}) from exc
        except OSError as exc:
            raise _runner_error(cmd, cmd[0], f"cannot be inspected ({exc.strerror})") from exc
        base = _run(run_cmd, root, base_tree, tests, tmp, shadowed, runner=runner)
        runner.check(run_cmd)
    finally:
        _remove_tree(tmp)
        if os.path.lexists(tmp) and not sys.exc_info()[0]:  # no receipt is written while lcb's own
            # temp tree survives; but an error already in flight keeps the lead (it is never masked)
            raise LcbError(f"prove-test could not remove its temporary directory {tmp}", EXIT_MISSING_BINARY,
                           code="prove_snapshot_failed", details={"path": str(tmp)})
    if base["failures"] or base["errors"]:
        reason = None
    else:
        reason = "base_passed" if base["tests_executed"] else "test_not_executed"
    receipt = {
        "schema_version": SCHEMA_VERSION, "verdict": "UNPROVEN" if reason else "PROVEN", "reason": reason,
        "tree_hash": tree_hash, "head_sha": head, "base_ref": base_ref, "base_sha": base_sha,
        "base_tree": base_tree, "tests": tests, "cmd": cmd, "runner": "pytest" if pytest else "unittest",
        "non_test_paths": non_test, "base": base, "started_at": started, "finished_at": _now(),
    }
    write_state_file(root, RECEIPT_REL, json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    ok = reason != "base_passed"
    json_emit({"ok": ok, "receipt_path": RECEIPT_REL, **receipt}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK if ok else EXIT_POLICY_FAIL


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--test", action="append", default=[], metavar="PATH",
                        help="Test file that must fail on the base code (repeatable)")
    parser.add_argument("--base-ref", default="HEAD", help="Commit whose non-test code is the base (default: HEAD)")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="pytest or unittest command (pass after --)")


def register_subparsers(subparsers: Any) -> None:
    """Register the `prove-test` command."""
    parser = subparsers.add_parser(
        "prove-test",
        help="Check that a test does not already pass on the base code; write .lcb/prove_receipt.json",
    )
    add_arguments(parser)
    parser.set_defaults(func=handle)
