"""`prove-test`: show that a brownfield test fails on the base code and passes on the change (P11.U3).

The candidate is the working tree's content tree (`compute_tree_hash`, `.lcb` excluded). The base snapshot is
`--base-ref`'s tree with every changed test path (`is_test_path`, plus each `--test` file) taken from the
candidate, so only non-test code goes back to the base. Both snapshots are materialised with git plumbing
(`read-tree` + `checkout-index` into a private index and a temporary directory outside the repository): no hook
runs, no `git worktree` entry is made, and the repository's index and working tree are never written. Only
`.lcb/prove_receipt.json` is written. `.lcb/` is left out of both snapshots, even where `--base-ref` tracks it.
Each run gets its own run directory (snapshot, outputs, TMPDIR) under an otherwise empty temporary directory,
removed before the next run starts, so the two runs see the same layout around their snapshot.

The runner (the command's program, and the program `uv run` wraps) is never a path into the snapshot: a
relative path is refused, a bare name is resolved on PATH before the snapshot becomes the working directory,
and a program that resolves inside the repository is refused (`unsupported_test_runner`). Both launches
use the selected external executable. Python still receives the original venv path as argv[0].

pytest counts come from an lcb-owned JUnit report whose naming flags lcb forces after the command's own options
(as `verify` does); which node ran, which failed and how comes from a probe plugin with a per-run module name
and nonce, so a test that rewrites its JUnit `file`, `classname` or `name` cannot move a failure into a named
file. unittest counts are read from its summary lines (best-effort, fail-closed, folded piecewise out of
file-backed streams so a chatty run cannot exhaust memory) and credited to a `--test` file
only when every target the command names is that one file and no package or extension module in a snapshot
shadows its module name; each reported error's kind comes from a nonce-guarded `sitecustomize` probe that
records the exception class `TestResult.addError` was handed (the same exception-object rule as pytest) and
first loads the sitecustomize the run would have had without it — ordinary module resolution minus the
probe's own directory, so a caller's existing initialization still runs unchanged; a run that cannot load
the probe (`-I`/`-E`/`-S` ignore `PYTHONPATH` or skip `site`) falls back to its runner stream's traceback
exception lines, as before the probe.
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
from types import SimpleNamespace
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
    JUnitReportError,
    _load_suites,
    _python_m_pytest_args,
    is_pytest_command,
    is_unittest_command,
    uv_run_command,
    with_pytest_flags,
)
from .shell_commands import _PYTHON_EXE_RE

RECEIPT_REL = ".lcb/prove_receipt.json"
SCHEMA_VERSION = "1.0"
# How much of each captured runner stream is kept (characters, after newline normalisation): the receipt's
# `output_tail` is the last this many characters of stdout-then-stderr, so each lane keeps only the last this
# many characters of each stream as it reads them (piecewise, for the summary counts too), never a whole
# stream in memory.
_OUTPUT_TAIL = 2000
# unittest fallback only (no probe output: `python -I`/`-E`/`-S -m unittest` never loads the sitecustomize probe
# below): an exception line of a traceback in its runner's stream (stderr), never a word in a message. With the
# probe, both runners classify from the exception objects themselves.
_IMPORT_RE = re.compile(r"^(?:ImportError|ModuleNotFoundError)\b", re.MULTILINE)
_SYNTAX_RE = re.compile(r"^(?:SyntaxError|IndentationError|TabError)\b", re.MULTILINE)
# unittest's result line: "OK", "OK (skipped=1)", "FAILED (failures=1, errors=2)", "NO TESTS RAN".
_UNITTEST_RESULT_RE = re.compile(r"^(OK|FAILED|NO TESTS RAN)(?: \(([^)\n]*)\))?\s*$", re.MULTILINE)
_UNITTEST_RAN_RE = re.compile(r"^Ran (\d+) tests? in \d+(?:\.\d+)?s\s*$", re.MULTILINE)
_UNITTEST_VALUE_OPTS = ("-k", "--durations")
# Git variables that would point a `git` the tests start at the repository instead of the snapshot.
_GIT_LOCATION_ENV = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                     "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX")
_PROBE_PREFIX = "lcb_prove_probe_"
_PROBE_ENV = "LCB_PROVE_PROBE_OUT"
# pytest's own reports per node id: each phase's outcome and whether it failed on an import or a syntax error.
# That is decided from the exception objects, never from output text: an `ImportError` (or subclass) or a
# `SyntaxError` (or subclass) in the raised exception's displayed chain (`__cause__`, else `__context__` unless
# suppressed, and exception-group members). A collection error is pytest's `CollectError`, raised from the real
# import's exception. A doctest failure carries its exceptions as data, not as a chain: doctest's
# `UnexpectedException.exc_info[1]` and the members of pytest's `MultipleDoctestFailures.failures` are walked too.
# Both types are bound when the probe loads (before any test runs, so a test that later replaces
# `sys.modules["doctest"]` cannot drop them). Anything the walk cannot read fails closed as `unknown` (a test
# error, never an assertion): either type missing, an `exc_info` that is not a tuple holding an exception, or
# `failures` that is not a non-empty list or tuple of exceptions. A failed report whose call carries no
# exception metadata at all (`excinfo` absent or None) is likewise unreadable and fails closed as `unknown`.
# The kind rides on the report itself, so it survives pytest-xdist's report transport. The
# nonce lives in the source, never in argv or the environment; the output path is popped from the environment
# on import.
_PROBE_SOURCE = '''"""lcb prove-test probe: per node id, each phase's outcome and how it failed."""
import builtins
import json
import os

import pytest

_NONCE = @NONCE@
_OUT = os.environ.pop(@ENV@, "")
_ATTR = "lcb_prove_kind"
_GROUP = getattr(builtins, "BaseExceptionGroup", None)
_tests = {}
_collect = []


def _bind(module, name):
    try:
        found = getattr(__import__(module, fromlist=[name]), name)
    except Exception:
        return None
    return found if isinstance(found, type) else None


# Bound once, at load: a test cannot swap them out of `sys.modules` before the walk. None fails closed.
_UNEXPECTED = _bind("doctest", "UnexpectedException")
_MULTIPLE = _bind("_pytest.doctest", "MultipleDoctestFailures")


def _exc_kind(exc):
    found, todo, seen = set(), [exc], set()
    if _UNEXPECTED is None or _MULTIPLE is None:
        found.add("unknown")
    while todo:
        cur = todo.pop()
        if not isinstance(cur, BaseException) or id(cur) in seen:
            continue
        seen.add(id(cur))
        if isinstance(cur, ImportError):
            found.add("import")
        elif isinstance(cur, SyntaxError):
            found.add("syntax")
        if cur.__cause__ is not None:
            todo.append(cur.__cause__)
        elif not cur.__suppress_context__:
            todo.append(cur.__context__)
        if _GROUP is not None and isinstance(cur, _GROUP):
            todo.extend(cur.exceptions)
        if _UNEXPECTED is not None and isinstance(cur, _UNEXPECTED):
            info = getattr(cur, "exc_info", None)
            if isinstance(info, tuple) and len(info) > 1 and isinstance(info[1], BaseException):
                todo.append(info[1])
            else:
                found.add("unknown")
        elif _MULTIPLE is not None and isinstance(cur, _MULTIPLE):
            failures = getattr(cur, "failures", None)
            if (isinstance(failures, (list, tuple)) and failures
                    and all(isinstance(f, BaseException) for f in failures)):
                todo.extend(failures)
            else:
                found.add("unknown")
    for kind in ("import", "syntax", "unknown"):
        if kind in found:
            return kind
    return ""


def _call_kind(call):
    # A failed report with no exception metadata is not evidence of a failed assertion: the kind is
    # unreadable, so it fails closed as `unknown` (a test error, never the proof). The same holds for
    # metadata whose value is missing, None or not an exception at all.
    excinfo = getattr(call, "excinfo", None)
    value = getattr(excinfo, "value", None) if excinfo is not None else None
    if not isinstance(value, BaseException):
        return "unknown"
    return _exc_kind(value)


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report is not None and report.failed:
        setattr(report, _ATTR, _call_kind(call))


def pytest_exception_interact(node, call, report):
    # A collection error: called before `pytest_collectreport` (runtest reports are tagged in makereport).
    if isinstance(report, pytest.CollectReport):
        setattr(report, _ATTR, _call_kind(call))


def _kind(report):
    # Only the tags lcb's own probe writes are valid; "" is an explicitly recorded ordinary failure, and
    # anything else (an absent attribute included) is unreadable and fails closed as `unknown`.
    kind = getattr(report, _ATTR, None)
    return kind if kind in ("", "import", "syntax", "unknown") else "unknown"


def pytest_runtest_logreport(report):
    phases = _tests.setdefault(report.nodeid, {})
    seen = phases.get(report.when)
    if seen is None or seen[0] != "failed":
        phases[report.when] = [report.outcome, _kind(report) if report.failed else ""]


def pytest_collectreport(report):
    if report.failed:
        _collect.append([report.nodeid, _kind(report)])


def pytest_sessionfinish(session):
    if _OUT:
        with open(_OUT, "w", encoding="utf-8") as fh:
            json.dump({"nonce": _NONCE, "tests": _tests, "collect_errors": _collect}, fh)
'''

# unittest's own probe: `site` imports `sitecustomize` from PYTHONPATH before the runner (or any test) runs, so
# every error the result reports is classified from the exception object `TestResult.addError` was handed — an
# ImportError subclass is "import", a SyntaxError subclass "syntax", anything else "" — the same rule as the
# pytest probe, never a word in a message. A kind it cannot read is "unknown" (a test error, never the proof).
# The nonce lives in the source and the output path is popped from the environment on import, so neither argv
# nor the environment names them. The probe first loads the sitecustomize the process would have had without
# it — the first one ordinary module resolution finds on sys.path minus the probe's own directory, so a
# caller's existing sitecustomize (on PYTHONPATH, in site-packages or the stdlib) still runs, unchanged and in
# full — and a process the tests start inherits PYTHONPATH but sees no output path, so it initializes exactly
# as before and only skips the recording. `python -I`/`-E -m unittest` ignores PYTHONPATH and `-S` skips `site`
# entirely, so those runs write nothing and the caller falls back to the runner-stream classification (as
# before this probe).
_UNITTEST_PROBE_SOURCE = '''"""lcb prove-test unittest probe: every reported error, classified by its own exception."""
import atexit
import importlib.machinery
import importlib.util
import json
import os
import sys

import unittest

_NONCE = @NONCE@
_OUT = os.environ.pop(@ENV@, "")
_kinds = []
_orig_add_error = unittest.TestResult.addError
_here = os.path.dirname(os.path.abspath(__file__))


def _kind(err):
    # The exception object decides, never a word in its (possibly multi-line) message.
    try:
        exc = err[1] if isinstance(err, tuple) and len(err) > 1 else None
        if not isinstance(exc, BaseException):
            return "unknown"
    except Exception:
        return "unknown"
    if isinstance(exc, ImportError):
        return "import"
    if isinstance(exc, SyntaxError):
        return "syntax"
    return ""


def _add_error(self, test, err):
    _kinds.append(_kind(err))
    return _orig_add_error(self, test, err)


def _write():
    with open(_OUT, "w", encoding="utf-8") as fh:
        json.dump({"nonce": _NONCE, "kinds": _kinds}, fh)


# The sitecustomize this process would have had — the first one ordinary module resolution finds on sys.path
# without this probe's own directory — runs first, unchanged and in full: lcb's probe must not take its place.
# `site` itself would print a failing sitecustomize's error and go on; so does the probe.
try:
    _spec = importlib.machinery.PathFinder.find_spec(
        "sitecustomize", [p for p in sys.path
                           if p != _here and os.path.abspath(p or os.getcwd()) != _here])
except Exception:
    _spec = None
if _spec is not None and _spec.loader is not None:
    try:
        _spec.loader.exec_module(importlib.util.module_from_spec(_spec))
    except Exception as exc:
        sys.stderr.write("Error in sitecustomize; set PYTHONVERBOSE for traceback:\\n%s: %s\\n"
                         % (exc.__class__.__name__, exc))
if _OUT:
    unittest.TestResult.addError = _add_error
    atexit.register(_write)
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
        import ctypes  # late: prove_test is imported by worktree.py and lcb.py, so a CPython without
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

    `tmp` holds nothing else while the run lasts: the private index is gone before it starts, and `_run`
    removes each run directory before the next one is made, so both runs see the same layout."""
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


def _junit_counts(report: Path) -> tuple[int, int, int]:
    """`(executed, failures, errors)` from lcb's JUnit report: a skipped case or a collection error is not
    executed."""
    executed = failures = errors = 0
    for suite in _load_suites(report):
        for case in suite.iter("testcase"):
            failed = case.findall("failure")
            errored = case.findall("error")
            failures += len(failed)
            errors += len(errored)
            collection = any((node.get("message") or "").startswith("collection failure") for node in errored)
            if case.find("skipped") is None and not collection:
                executed += 1
    return executed, failures, errors


def _read_probe(out: Path, nonce: str, shape: dict[str, type]) -> dict[str, Any]:
    try:
        data = json.loads(out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JUnitReportError(f"lcb's prove-test probe left no usable output ({exc})") from exc
    if not isinstance(data, dict) or data.get("nonce") != nonce:
        raise JUnitReportError("lcb's prove-test probe output lacks this run's nonce (written by other code)")
    if any(not isinstance(data.get(key), typ) for key, typ in shape.items()):
        raise JUnitReportError("lcb's prove-test probe output is malformed")
    return data


def _kind(tag: str, when: str) -> str:
    """The probe's tag for one failed phase: `import`, `syntax`, `unknown` (a failure the probe could not read,
    so a test error, never the proof) or empty (a plain failure: an assertion in the call phase)."""
    if tag == "import":
        return "import_error"
    if tag == "syntax":
        return "syntax_error"
    return "assertion" if when == "call" and not tag else "test_error"


def _pytest_result(result: dict[str, Any], report: Path, probe: dict[str, Any] | None, tests: list[str]) -> None:
    """Fill `result` from the JUnit report (counts) and the probe (which node ran, which failed and how)."""
    try:
        if probe is None:
            raise JUnitReportError(result["report_error"] or "no probe output")
        executed, failures, errors = _junit_counts(report)
    except JUnitReportError as exc:
        result["report_error"] = str(exc)
        result["_kinds"].append("no_report")
        return
    result.update(tests_executed=executed, failures=failures, errors=errors)
    for nodeid, phases in sorted(probe["tests"].items()):
        file = str(nodeid).split("::", 1)[0]
        if not isinstance(phases, dict):
            result["_kinds"].append("test_error")
            continue
        call = phases.get("call")
        if isinstance(call, list) and call[:1] in (["passed"], ["failed"]) and file in result["executed_per_test"]:
            result["executed_per_test"][file] += 1
        for when, entry in sorted(phases.items()):
            if not isinstance(entry, list) or entry[:1] != ["failed"]:
                continue
            # A failed phase whose serialized kind is missing or invalid is unreadable evidence: a test error,
            # never silently discarded and never an assertion. A well-formed entry is [outcome, tag].
            tag = str(entry[1]) if len(entry) == 2 else "unknown"
            kind = _kind(tag, str(when))
            result["_kinds"].append(kind)
            if kind == "assertion" and file in tests:
                result["_in_tests"] += 1
                result["failed_tests"].append(str(nodeid))
    for entry in probe["collect_errors"]:
        tag = str(entry[1]) if isinstance(entry, list) and len(entry) == 2 else ""
        result["_kinds"].append(_kind(tag, "collect"))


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


def _shadowed_tests(tests: list[str], *trees: set[str]) -> set[str]:
    """`--test` files whose dotted module name (what `python -m unittest` imports, from the snapshot root)
    loads something else in one of `trees`: a package `<module>/__init__.*` or an extension module beside the
    file wins over it, and a module file `<dir>.py` / `.pyc` / extension wins over a parent directory that is
    not a regular package."""
    out: set[str] = set()
    for paths in trees:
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


def _unittest_error_kind(probe: dict[str, Any] | None, err_stats: _UnittestStreamStats) -> str:
    """`import_error`, `syntax_error` or `test_error` for a unittest run that reported errors.

    The probe's record of each error's own exception class decides (an ImportError subclass is an import error,
    a SyntaxError subclass a syntax error, anything else — including a kind the probe could not read — a test
    error), so a real `ValueError` whose multi-line message has a line starting `SyntaxError` is a test error.
    Without a usable probe the run falls back to its runner stream's traceback exception lines (the stderr
    stats' anchored-exception-prefix flags), as before the probe; that path stays best-effort, and errors are
    UNPROVEN either way.
    """
    if probe is not None:
        kinds = probe.get("kinds")
        if isinstance(kinds, list):
            if "import" in kinds:
                return "import_error"
            if "syntax" in kinds:
                return "syntax_error"
            return "test_error"
    return ("import_error" if err_stats.import_error else
            "syntax_error" if err_stats.syntax_error else "test_error")


def _unittest_result(result: dict[str, Any], cmd: list[str], out_stats: _UnittestStreamStats,
                     err_stats: _UnittestStreamStats, tests: list[str], shadowed: set[str],
                     probe: dict[str, Any] | None = None) -> None:
    """Fill `result` from unittest's summary lines, folded piecewise out of both captured streams: the verdict
    count, the failure/error maxima and the error kind come from stderr alone (its runner's stream; a test's
    `print` goes to stdout), while the executed count is the smallest credited "Ran N tests" on either stream
    minus the largest skipped and expected-failure counts on either (`unittest_tests_ran`'s rule, unchanged).
    The run controls that output, so anything ambiguous (no summary, more than one, or a summary-shaped line
    the piecewise read could not verify whole) fails closed. `probe` (the sitecustomize record of every error's
    own exception class) decides an error's kind; without it the traceback exception lines of the same stream
    do, as before. unittest does not say which file ran what, so the run is credited to a `--test` file (its
    executed count and failures) only when every target the command names is that one file and the file is what
    its module name imports (`shadowed`); with two named files, neither is credited."""
    result["failures"] = max(err_stats.failures, err_stats.unexpected_successes)
    result["errors"] = err_stats.errors
    ran = [s.ran_min for s in (out_stats, err_stats) if s.ran_min is not None]
    result["tests_executed"] = max(0, (min(ran) if ran else 0) - max(out_stats.skipped, err_stats.skipped)
                                   - max(out_stats.expected_failures, err_stats.expected_failures))
    if out_stats.ambiguous or err_stats.ambiguous:
        # A summary-shaped line too long to verify whole (or a count too wide to be one): nothing from that
        # stream may be credited, so the run fails closed rather than guess what the line said.
        result["report_error"] = result["report_error"] or "unittest printed a summary line too long to read whole"
        result["_kinds"].append("test_error")
    if err_stats.verdict_lines != 1 or err_stats.ran_lines != 1:
        result["report_error"] = result["report_error"] or (
            f"unittest printed {err_stats.ran_lines} 'Ran N tests' and {err_stats.verdict_lines} result lines")
        result["_kinds"].append("no_report" if not err_stats.verdict_lines or not err_stats.ran_lines
                                else "test_error")
    elif err_stats.first_verdict == "FAILED" and not (result["failures"] or result["errors"]):
        result["_kinds"].append("test_error")
    if result["errors"]:
        result["_kinds"].append(_unittest_error_kind(probe, err_stats))
    targets = _unittest_targets(cmd) or []
    mapped = {_unittest_target_file(t, tests) for t in targets}
    credited = next(iter(mapped)) if len(mapped) == 1 and None not in mapped else None
    if credited is None and len(mapped - {None}) > 1:
        result["report_error"] = result["report_error"] or (
            "unittest does not name files; name one --test file per unittest run")
    elif credited in shadowed:
        result["report_error"] = result["report_error"] or (
            f"{credited} is not what unittest imports: a package or module in the snapshot shadows its name")
        credited = None
    if result["failures"]:
        result["_kinds"].append("assertion")
        if credited is not None:
            result["_in_tests"] = result["failures"]
    for rel in tests:
        result["executed_per_test"][rel] = result["tests_executed"] if rel == credited else 0


def _run(cmd: list[str], root: Path, tree: str, tests: list[str], tmp: Path, shadowed: set[str],
         *, runner: _Runner | None = None) -> dict[str, Any]:
    """Check `tree` out, run `cmd` in it and record what it executed and how it failed; the run directory
    is gone again when this returns (a run that leaves it behind fails the proof)."""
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


# unittest's summary lines, read from a file-backed capture stream one fixed-size `readline` piece at a time:
# a line longer than one piece is never held whole (only its first piece is, which is long enough for every
# anchored exception prefix and every summary token — both sit at a line's start), so no runner output can grow
# this process's memory. An ordinary long log line then simply never reaches the summary counts. A long line
# that begins with a summary token could be a genuine one padded with unbounded trailing whitespace (both
# regexes accept `\s*` to the end), which a piecewise read cannot verify, so it flags the stream `ambiguous`
# instead of being credited or buffered. No real runner prints a count this wide; more digits are overflow, again
# ambiguous rather than a number a forged line spells.
_SUMMARY_LINE_PIECE = 8192
_SUMMARY_TOKENS = ("Ran ", "OK", "FAILED", "NO TESTS RAN")
_MAX_COUNT_DIGITS = 18
_VERDICT_KEYS = ("skipped", "expected failures", "failures", "errors", "unexpected successes")


@dataclasses.dataclass
class _UnittestStreamStats:
    """One captured stream's unittest summary lines, read piecewise. stdout and stderr are read separately
    (each with its own stats); the caller combines them. `ambiguous` marks a summary-shaped line that could not
    be verified whole, or a count too wide to be one, so nothing from this stream may be credited."""

    ran_lines: int = 0
    ran_min: int | None = None  # the smallest "Ran N tests" count; None when no Ran line was credited
    verdict_lines: int = 0
    first_verdict: str | None = None
    skipped: int = 0
    expected_failures: int = 0
    failures: int = 0
    errors: int = 0
    unexpected_successes: int = 0
    import_error: bool = False  # a line truly anchored "ImportError"/"ModuleNotFoundError", never a word in one
    syntax_error: bool = False
    ambiguous: bool = False


def _count_digits(digits: str) -> int | None:
    """The integer a summary line's count spells, or None when it is too wide to be a real count or not
    spelled in plain ASCII decimal digits at all (a forged line can spell thousands of digits, or Unicode
    digits `str.isdigit` accepts that no real runner prints — `int` refuses superscripts and circled digits,
    and would carry Arabic-Indic ones as a number — so it is ambiguous overflow, never a number to credit)."""
    if len(digits) > _MAX_COUNT_DIGITS or not (digits.isascii() and digits.isdigit()):
        return None
    return int(digits)


def _mark_exception_prefixes(stats: _UnittestStreamStats, line: str) -> None:
    if _IMPORT_RE.search(line):
        stats.import_error = True
    if _SYNTAX_RE.search(line):
        stats.syntax_error = True


def _summary_line(stats: _UnittestStreamStats, line: str) -> None:
    """Fold one complete, held line into `stats`, reusing the runner's own summary grammar (no new one)."""
    _mark_exception_prefixes(stats, line)
    ran = _UNITTEST_RAN_RE.match(line)
    if ran is not None:
        count = _count_digits(ran.group(1))
        if count is None:
            stats.ambiguous = True
        else:
            stats.ran_lines += 1
            stats.ran_min = count if stats.ran_min is None else min(stats.ran_min, count)
    verdict = _UNITTEST_RESULT_RE.match(line)
    if verdict is None:
        return
    stats.verdict_lines += 1
    if stats.first_verdict is None:
        stats.first_verdict = verdict.group(1)
    for part in (verdict.group(2) or "").split(","):
        key, _, val = part.strip().partition("=")
        if key not in _VERDICT_KEYS or not val.isdigit():
            continue
        count = _count_digits(val)
        if count is None:
            stats.ambiguous = True
        elif key == "skipped":
            stats.skipped = max(stats.skipped, count)
        elif key == "expected failures":
            stats.expected_failures = max(stats.expected_failures, count)
        elif key == "failures":
            stats.failures = max(stats.failures, count)
        elif key == "errors":
            stats.errors = max(stats.errors, count)
        else:
            stats.unexpected_successes = max(stats.unexpected_successes, count)


def _unittest_stream_stats(stream: Any) -> _UnittestStreamStats:
    """Read a captured runner stream (a binary file positioned at its start) as UTF-8 text with undecodable
    bytes replaced and CRLF and lone CR normalised to LF, one `readline` piece at a time (the same decoding
    `subprocess.run(text=True)` would have returned), and fold each line into `_UnittestStreamStats`.

    A line longer than one piece is never held whole: its first piece is kept — enough for the anchored
    exception prefixes and every summary token — and the rest is drained without being retained, so a runner
    that prints without bound cannot grow this process's memory. Only when such a line begins with a summary
    token does it matter at all: it is flagged `ambiguous` and never credited; every other long line is an
    ordinary log line and simply never reaches the summary counts."""
    stats = _UnittestStreamStats()
    text = io.TextIOWrapper(stream, encoding="utf-8", errors="replace", newline=None)
    try:
        while True:
            piece = text.readline(_SUMMARY_LINE_PIECE)
            if not piece:
                break
            if len(piece) < _SUMMARY_LINE_PIECE or piece.endswith("\n"):
                _summary_line(stats, piece[:-1] if piece.endswith("\n") else piece)
                continue
            _mark_exception_prefixes(stats, piece)
            if piece.startswith(_SUMMARY_TOKENS):
                stats.ambiguous = True
            while True:  # drain the rest of the long line, piece by piece, without retaining it
                rest = text.readline(_SUMMARY_LINE_PIECE)
                if not rest or len(rest) < _SUMMARY_LINE_PIECE or rest.endswith("\n"):
                    break
    finally:
        text.detach()  # the caller owns the underlying file
    return stats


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
    report = rundir / "report.xml"
    probe_out, nonce = rundir / "probe.json", secrets.token_hex(16)
    argv = cmd
    if pytest:
        module = _PROBE_PREFIX + secrets.token_hex(8)
        source = _PROBE_SOURCE.replace("@NONCE@", repr(nonce)).replace("@ENV@", repr(_PROBE_ENV))
        (rundir / "probe" / f"{module}.py").write_text(source, encoding="utf-8")
    else:
        # unittest has no flags to append, so the probe rides on PYTHONPATH as sitecustomize.py; the snapshot's
        # own root comes first on sys.path, so a sitecustomize.py there wins and the run simply has no probe.
        source = _UNITTEST_PROBE_SOURCE.replace("@NONCE@", repr(nonce)).replace("@ENV@", repr(_PROBE_ENV))
        (rundir / "probe" / "sitecustomize.py").write_text(source, encoding="utf-8")
    env[_PROBE_ENV] = str(probe_out)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(rundir / "probe"), env.get("PYTHONPATH")) if p)
    if pytest:
        # After the command's own options and `addopts`, so neither can rename a case or drop the probe.
        argv = with_pytest_flags(cmd, [f"--junitxml={report}", "-o", "junit_family=xunit1", "--junit-prefix=",
                                       f"--rootdir={cwd}", "-p", "no:cacheprovider", "-p", module])
    argv = _pycache_argv(argv, str(rundir / "pycache"))
    # Popen's executable selects the file without rewriting argv[0]. Replacing
    # argv[0] with realpath would make Python ignore the selected pyvenv.cfg.
    executable = runner.path if runner else argv[0]
    if _PDEATHSIG:
        # debt-w13: the supervisor leads the run's session and group and dies with lcb (see its source
        # above). It is started with `-I` so the probe directory on PYTHONPATH (whose sitecustomize is the
        # unittest lane's probe) never initialises *the supervisor*, only the runner it starts, which
        # inherits the environment untouched. The runner argv, already carrying lcb's pytest flags and
        # `-X pycache_prefix`, rides behind the supervisor's own arguments unchanged.
        (rundir / "supervisor.py").write_text(_SUPERVISOR_SOURCE, encoding="utf-8")
        argv = [sys.executable, "-I", str(rundir / "supervisor.py"), str(os.getpid()),
                str(rundir / "supervisor.err"), executable, *argv]
        executable = sys.executable
    try:
        # Bounded capture (both lanes): the runner writes to private temporary files, so neither stream is ever
        # held whole. The pytest lane keeps only each stream's last _OUTPUT_TAIL characters, read in fixed-size
        # chunks (no second pass: it has no summary lines to count); the unittest lane first reads its summary
        # lines one fixed-size piece at a time, then rewinds for the same tails. The receipt's tail is still the
        # last _OUTPUT_TAIL characters of stdout-then-stderr: each stream's tail is a true suffix, so their
        # concatenation cut to _OUTPUT_TAIL is the same tail a full capture would have produced.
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
                proc = SimpleNamespace(returncode=returncode)
            if pytest:
                out.seek(0)
                err.seek(0)
                output = _stream_tail(out) + _stream_tail(err)
            else:
                out.seek(0)
                err.seek(0)
                out_stats, err_stats = _unittest_stream_stats(out), _unittest_stream_stats(err)
                out.seek(0)
                err.seek(0)
                output = _stream_tail(out) + _stream_tail(err)
    except FileNotFoundError as exc:
        raise LcbError(f"Test command not found: {cmd[0]}", EXIT_MISSING_BINARY, code="missing_binary",
                       details={"executable": cmd[0], "cmd": cmd}) from exc
    result: dict[str, Any] = {"exit_code": proc.returncode, "tests_executed": 0, "failures": 0, "errors": 0,
                              "failed_tests": [], "executed_per_test": dict.fromkeys(tests, 0),
                              "report_error": None, "output_tail": output[-_OUTPUT_TAIL:], "_kinds": [], "_in_tests": 0}
    if pytest:
        probe = None
        try:
            probe = _read_probe(probe_out, nonce, {"tests": dict, "collect_errors": list})
        except JUnitReportError as exc:
            result["report_error"] = str(exc)
        _pytest_result(result, report, probe, tests)
    else:
        # No probe output (`-I`/`-E`/`-S` never load sitecustomize, `os._exit` skips atexit) is not a report
        # error: the counts still come from the summary lines, and the error kind falls back to them.
        try:
            probe = _read_probe(probe_out, nonce, {"kinds": list})
        except JUnitReportError:
            probe = None
        _unittest_result(result, cmd, out_stats, err_stats, tests, shadowed, probe)
    return result


def _base_reason(base: dict[str, Any]) -> str | None:
    kinds = base.pop("_kinds")
    in_tests = base.pop("_in_tests")
    for kind, reason in (("import_error", "base_import_error"), ("syntax_error", "base_syntax_error")):
        if kind in kinds:
            base["classification"] = kind
            return reason
    if base["tests_executed"] == 0 or "no_report" in kinds:
        base["classification"] = "no_tests"
        return "base_no_tests"
    if "test_error" in kinds or base["errors"]:  # a setup, teardown or collection error, not the test failing
        base["classification"] = "test_error"
        return "base_test_error"
    if base["exit_code"] == 0:
        base["classification"] = "passed"
        return "base_passed"
    if base["exit_code"] != 1:  # both runners exit 1 for failed tests; not a crash, an interrupt or an internal error
        base["classification"] = "test_error"
        return "base_test_error"
    if not in_tests:
        base["classification"] = "failure_outside_tests"
        return "base_failure_outside_tests"
    base["classification"] = "assertion_failure"
    return None


def _candidate_reason(cand: dict[str, Any]) -> str | None:
    kinds = cand.pop("_kinds")
    cand.pop("_in_tests")
    if cand["tests_executed"] == 0 or "no_report" in kinds:
        cand["classification"] = "no_tests"
        return "candidate_no_tests"
    if cand["exit_code"] != 0 or cand["failures"] or cand["errors"] or kinds:
        cand["classification"] = "failed"
        return "candidate_failed"
    if any(n == 0 for n in cand["executed_per_test"].values()):
        cand["classification"] = "test_not_executed"
        return "test_not_executed"
    cand["classification"] = "passed"
    return None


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
    """Bind both snapshots to one external launcher.

    A path and stat check catches persistent changes across runs. It does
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
        tree_hash = compute_tree_hash(root, exclude_lcb=True)
        cand_entries = _tree_entries(root, tree_hash)
        for rel in tests:  # an ignored file is not part of the candidate the runs see
            if cand_entries.get(rel, "").split(" ", 1)[0] not in ("100644", "100755"):
                raise _missing(rel, "not a regular file in the working tree's content tree (ignored?)")
        # `.lcb/` is lcb's state, never code: the candidate tree leaves it out even when the base tracked it.
        changes = [rel for rel in _changed_paths(root, base_sha, tree_hash) if rel.split("/", 1)[0] != ".lcb"]
        keep = sorted({rel for rel in changes if is_test_path(rel)} | set(tests))
        non_test = sorted(rel for rel in changes if rel not in keep)
        receipt: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION, "verdict": "UNPROVEN", "reason": None, "tree_hash": tree_hash,
            "head_sha": head_sha(root), "base_ref": base_ref, "base_sha": base_sha, "base_tree": None,
            "tests": tests, "cmd": cmd, "runner": "pytest" if is_pytest_command(cmd) else "unittest",
            "non_test_paths": non_test, "base": None, "candidate": None, "started_at": started, "finished_at": None,
        }
        if not non_test:
            receipt["reason"] = "no_non_test_change"
        else:
            base_tree = _base_tree(root, base_sha, cand_entries, keep, tmp)
            receipt["base_tree"] = base_tree
            shadowed: set[str] = set()
            if receipt["runner"] == "unittest":
                shadowed = _shadowed_tests(tests, set(cand_entries), set(_tree_entries(root, base_tree)))
            # One run directory at a time: the candidate's is removed before the base snapshot is checked out.
            try:
                runner = _Runner(runner_real, _runner_identity(runner_real))
            except FileNotFoundError as exc:
                raise LcbError(f"Test command not found: {cmd[0]}", EXIT_MISSING_BINARY, code="missing_binary",
                               details={"executable": cmd[0], "cmd": cmd}) from exc
            except OSError as exc:
                raise _runner_error(cmd, cmd[0], f"cannot be inspected ({exc.strerror})") from exc
            cand = _run(run_cmd, root, tree_hash, tests, tmp, shadowed, runner=runner)
            base = _run(run_cmd, root, base_tree, tests, tmp, shadowed, runner=runner)
            runner.check(run_cmd)
            cand_reason, base_reason = _candidate_reason(cand), _base_reason(base)
            receipt.update(candidate=cand, base=base, reason=cand_reason or base_reason)
    finally:
        _remove_tree(tmp)
        if os.path.lexists(tmp) and not sys.exc_info()[0]:  # no receipt may claim a proof while lcb's own
            # temp tree survives; but an error already in flight keeps the lead (it is never masked)
            raise LcbError(f"prove-test could not remove its temporary directory {tmp}", EXIT_MISSING_BINARY,
                           code="prove_snapshot_failed", details={"path": str(tmp)})
    if receipt["reason"] is None:
        receipt["verdict"] = "PROVEN"
    receipt["finished_at"] = _now()
    write_state_file(root, RECEIPT_REL, json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    proven = receipt["verdict"] == "PROVEN"
    json_emit({"ok": proven, "receipt_path": RECEIPT_REL, **receipt}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK if proven else EXIT_POLICY_FAIL


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--test", action="append", default=[], metavar="PATH",
                        help="Test file that must fail on the base code and pass on the change (repeatable)")
    parser.add_argument("--base-ref", default="HEAD", help="Commit whose non-test code is the base (default: HEAD)")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="pytest or unittest command (pass after --)")
