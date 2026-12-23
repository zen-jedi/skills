"""lcb's model of a pytest run (stdlib only): which commands are pytest, where lcb's flags go, the
collection patterns of the base config, and the executed-test count from a JUnit XML report.

Stdout is never used for the count: code under test controls it (`-s -p no:terminal` plus a printed
summary line). The report path is fresh and lies outside the repository; a missing or malformed
report is an error the caller must treat as a failed run. The one exception, `unittest_tests_ran`, reads
`python -m unittest` output: a best-effort, fail-closed check, not a count the run cannot forge.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from .git_ops import EXIT_CLI_ERROR, LcbError, run_git
from .shell_commands import _PYTHON_EXE_RE

REPORT_NAME = "report.xml"


class JUnitReportError(Exception):
    """The report is missing or cannot be read as a pytest JUnit report."""


@contextmanager
def fresh_report_path(root: Path) -> Generator[Path, None, None]:
    """Yield a not-yet-existing report path in a new temporary directory outside `root`."""
    tmp = Path(tempfile.mkdtemp(prefix="lcb-junit-")).resolve()
    try:
        if tmp == root.resolve() or root.resolve() in tmp.parents:
            raise LcbError(
                f"Temporary directory {tmp} is inside the repository; the JUnit report must live outside it. "
                "Next: set TMPDIR to a directory outside the repository and rerun.",
                EXIT_CLI_ERROR,
                code="invalid_tmpdir",
                details={"tmpdir": str(tmp)},
            )
        yield tmp / REPORT_NAME
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def report_args(report: Path) -> list[str]:
    """`--junitxml=<report>` for `verify`; pytest keeps the last value, so the caller puts it after the
    command's own options (`with_pytest_flags`) and an earlier one is overridden."""
    return [f"--junitxml={report}"]


def _count_attr(suite: ET.Element, name: str) -> int:
    raw = suite.get(name)
    try:
        value = int(raw) if raw is not None else -1
    except ValueError:
        value = -1
    if value < 0:
        raise JUnitReportError(f"testsuite attribute {name!r} is missing or not a non-negative integer: {raw!r}")
    return value


def ci_report_args(report: Path, root: Path, probe_module: str) -> list[str]:
    """Flags appended to a CI pytest run so each test case can be mapped back to its file.

    Placed after the command's own pytest options (`with_pytest_flags`), so they override `addopts`
    from pytest config and the command itself: the report
    path, `xunit1` (adds the `file` attribute), no classname prefix, the repository as rootdir (node
    ids, file and classname are relative to it), and this run's probe plugin (`write_probe`).
    """
    return [
        f"--junitxml={report}",
        "-o",
        "junit_family=xunit1",
        "--junit-prefix=",
        f"--rootdir={root}",
        "-p",
        probe_module,
    ]


def _load_suites(report: Path) -> list[ET.Element]:
    if not report.is_file():
        raise JUnitReportError("no JUnit report was written")
    try:
        data = report.read_bytes()
    except OSError as exc:
        raise JUnitReportError(f"JUnit report cannot be read: {exc}") from exc
    # pytest never writes a DTD; refusing one rules out entity expansion before parsing.
    if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
        raise JUnitReportError("JUnit report contains a DTD")
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise JUnitReportError(f"JUnit report is not well-formed XML: {exc}") from exc
    if root.tag == "testsuite":
        suites = [root]
    elif root.tag == "testsuites":
        suites = root.findall("testsuite")
    else:
        raise JUnitReportError(f"unexpected JUnit root element <{root.tag}>")
    if not suites:
        raise JUnitReportError("JUnit report has no <testsuite>")
    return suites


def executed_tests(report: Path) -> int:
    """Test cases neither skipped nor xfail-not-run: sum of `tests - skipped` over all suites.

    pytest reports every xfail (run or not) as `<skipped type="pytest.xfail">`, so xfails are not
    counted; xpasses are.
    """
    total = 0
    for suite in _load_suites(report):
        tests, skipped = _count_attr(suite, "tests"), _count_attr(suite, "skipped")
        if skipped > tests:
            raise JUnitReportError(f"testsuite reports more skipped ({skipped}) than tests ({tests})")
        total += tests - skipped
    return total


def executed_cases(report: Path) -> set[tuple[str, str, str]]:
    """`(file, classname, name)` of every test case without a `<skipped>` child (`file` needs `xunit1`).

    A test can rewrite all three with the stock `record_xml_attribute` fixture, so these only
    corroborate the probe (`read_probe`); they never prove on their own that a test ran.
    """
    cases: set[tuple[str, str, str]] = set()
    for suite in _load_suites(report):
        for case in suite.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            file = (case.get("file") or "").replace("\\", "/")
            cases.add((file, case.get("classname") or "", case.get("name") or ""))
    return cases


def node_id_for(rel: str, classes: tuple[str, ...], func: str) -> str:
    """pytest's node id for test `func` in nested classes `classes` of module file `rel` (no params)."""
    return "::".join((rel, *classes, func))


def split_node_id(node_id: str) -> tuple[str, tuple[str, ...], str] | None:
    """`(file, classes, function)` of a pytest node id, parameters dropped; None without a `::` part.

    The file part is everything before the first `::`, taken whole: a `[` in a locked file name
    (`tests/test_[gh].py`) is legal and must survive. Parameters are cut at the first `[` after
    that `::` instead: class and function names are identifiers, so any `[` there opens the
    parameter list, whose ids may themselves hold `[`, `]` or `::`. A file name containing `::`
    cannot be told apart from the separator and stays unsupported (the file falls back to the
    one-executed-test rule).
    """
    file, sep, rest = node_id.partition("::")
    if not sep or not file or not rest:
        return None
    names = rest.partition("[")[0].split("::")
    if not all(names):
        return None
    return file, tuple(names[:-1]), names[-1]


def node_id_is(node_id: str, base: str) -> bool:
    """True when `node_id` is `base` or one of its parametrized instances (`base[...]`)."""
    return node_id == base or node_id.startswith(base + "[")


def case_is_test(case: tuple[str, str, str], rel: str, classes: tuple[str, ...], func: str) -> bool:
    """True when a JUnit `case` reports test `func` of `classes` in `rel` (pytest's xunit1 naming)."""
    file, classname, name = case
    module = rel[: -len(".py")] if rel.endswith(".py") else rel
    expected_class = ".".join((module.replace("/", "."), *classes))
    return file == rel and classname == expected_class and node_id_is(name, func)


PROBE_PREFIX = "lcb_ci_probe_"
# The nonce is part of the module source, never in the environment or argv: code that only shadows
# the module name (a repo-root module, `pythonpath` in pytest config) cannot know it.
_PROBE_SOURCE = '''"""lcb CI probe: reported/executed node ids, deselected ones, ordinary items."""
import json
import os

import pytest

_NONCE = @NONCE@
_OUT = @OUT@
_LOCKED = frozenset(@LOCKED@)  # absolute paths of this run's locked test files; empty: tracking is off
_reported = set()
_executed = set()
_deselected = set()
_ordinary = set()
_inventory_errors = []  # {"file": locked path, "nodeid": collector, "why": diagnostic}
# Locked-file child collectors a collection report exposed and pytest has not collected itself;
# holding the objects keeps them alive, and a set needs no id() bookkeeping.
_pending = set()


def _locked_path(node):
    """The locked file `node` itself sits in, or None (a child of a locked module shares its path)."""
    path = getattr(node, "path", None)
    return os.fspath(path) if path is not None and os.fspath(path) in _LOCKED else None


def _note_children(rep):
    """Record the locked-file children a collection report of a locked collector exposed.

    Ordinary `pytest.Function` children are expected ordinary items the moment they appear:
    pytest's node selection may discard a collected sibling (`FILE::Cls::test_a` drops
    `Cls::test_b` of the same class) without ever reporting or deselecting it. Child
    collectors go to `_pending` until pytest collects them itself.
    """
    children = getattr(rep, "result", None)
    if not isinstance(children, list):
        return
    for child in children:
        if _locked_path(child) is None:
            continue
        if isinstance(child, pytest.Function):
            _ordinary.add(child.nodeid)
        elif isinstance(child, pytest.Collector):
            _pending.add(child)


@pytest.hookimpl(wrapper=True)
def pytest_make_collect_report(collector):
    # Every collector pytest collects passes here before node selection prunes branches, so the
    # children its report exposes are known even when pytest never descends into them. Only
    # collectors that themselves sit in a locked file are tracked: a directory report mentioning
    # a locked module does not make its unrelated siblings interesting.
    rep = yield
    if _LOCKED and _locked_path(collector) is not None:
        _pending.discard(collector)
        if rep is not None:
            _note_children(rep)
    return rep


def pytest_runtest_logreport(report):
    _reported.add(report.nodeid)
    if report.when == "call" and not report.skipped:
        _executed.add(report.nodeid)


def pytest_deselected(items):
    # Collection is over; `-k`/`--deselect` and every `pytest_collection_modifyitems` hook that
    # reports its leftovers through the hook land here, before the run starts, in the controller
    # process (xdist workers only run tests, never deselect them).
    _deselected.update(item.nodeid for item in items)
    for item in items:
        if isinstance(item, pytest.Function):
            _ordinary.add(item.nodeid)


def pytest_collection_finish(session):
    # Every collected ordinary item (`pytest.Function`, unittest tests included) whether it runs,
    # is deselected, or is skipped by a marker: a doctest item can never stand in for the ordinary
    # tests of a locked file, and this never depends on the deselection hook firing.
    for item in session.items:
        if isinstance(item, pytest.Function):
            _ordinary.add(item.nodeid)
    if _LOCKED:
        _inventory_omitted_branches()


def _inventory_omitted_branches():
    # A locked-file collector pytest's node selection pruned never got a report of its own, so
    # walking it through the same public hook (`pytest_make_collect_report`, our wrapper above
    # recording its deeper children) collects nothing twice and runs no test: only collection
    # happens, and only in branches pytest chose not to enter.
    while _pending:
        col = _pending.pop()
        try:
            rep = col.ihook.pytest_make_collect_report(collector=col)
        except Exception as exc:
            _inventory_errors.append({"file": _locked_path(col) or "", "nodeid": col.nodeid,
                                      "why": f"collection raised {exc!r}"})
            continue
        if getattr(rep, "outcome", None) != "passed":
            why = getattr(rep, "longreprtext", None) or f"report outcome {getattr(rep, 'outcome', None)!r}"
            _inventory_errors.append({"file": _locked_path(col) or "", "nodeid": col.nodeid,
                                      "why": str(why)[:400]})


def pytest_sessionfinish(session):
    # One JSON line per pytest process, appended: under pytest-xdist the controller aggregates the
    # reports but each worker deselects during its own collection, so no single process sees both.
    if _OUT:
        with open(_OUT, "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"nonce": _NONCE, "reported": sorted(_reported),
                                 "executed": sorted(_executed), "deselected": sorted(_deselected),
                                 "ordinary": sorted(_ordinary),
                                 "inventory_errors": [
                                     {"file": e["file"], "nodeid": e["nodeid"], "why": e["why"]}
                                     for e in _inventory_errors]})
                     + chr(10))
'''

@dataclass(frozen=True)
class Probe:
    """One run's probe: the module name to load with `-p`, where it writes, and the nonce it echoes."""

    module: str
    out: Path
    nonce: str


def write_probe(directory: Path, locked_files: tuple[str, ...] = ()) -> Probe:
    """Write a probe plugin with a random module name and nonce into `directory` (put it on PYTHONPATH).

    Node ids come from pytest's own reports, which a test fixture cannot rewrite the way it can
    rewrite JUnit attributes. A random name per run means no module in the change can be imported
    in its place; code inside the pytest process can still find and imitate it. The probe also
    records what pytest deselected after collection (`pytest_deselected`) and every collected
    ordinary item (`pytest_collection_finish`, `pytest.Function`, unittest tests included): each
    such node id is typed evidence, so a locked file whose tests static analysis cannot fully
    enumerate can be checked test-by-test instead of by the one-executed-test fallback, and a
    doctest item alone can never stand in for the file's ordinary tests.

    `locked_files` (absolute paths of this run's locked test files) additionally lets the probe
    inventory branches of those files pytest's node selection pruned before collecting them: it
    tracks the locked-file child collectors collection reports expose plus their ordinary items,
    then walks the never-visited ones through the same public hook, recording their ordinary items
    as expected (`ordinary`), never as reported or executed, and never collecting one twice. A
    branch that cannot be collected is returned as `inventory_errors`, which the caller treats as
    a failure, not as an absent test. With no `locked_files` the probe behaves exactly as before.
    """
    module = PROBE_PREFIX + secrets.token_hex(8)
    nonce = secrets.token_hex(16)
    source = (
        _PROBE_SOURCE.replace("@NONCE@", repr(nonce))
        .replace("@OUT@", repr(str(directory / "probe.json")))
        .replace("@LOCKED@", repr(tuple(os.fspath(p) for p in locked_files)))
    )
    (directory / f"{module}.py").write_text(source, encoding="utf-8")
    return Probe(module, directory / "probe.json", nonce)


def _read_probe_records(probe: Probe) -> list[dict[str, Any]]:
    """Every nonce-valid JSON record the probe's output holds (one per pytest process)."""
    try:
        lines = probe.out.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise JUnitReportError(f"lcb's pytest probe left no usable output ({exc})") from exc
    # One line per pytest process (plain runs write one; pytest-xdist writes one per worker plus the
    # controller); every line must carry this run's nonce.
    records: list[dict[str, Any]] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise JUnitReportError(f"lcb's pytest probe output is malformed ({exc})") from exc
        if not isinstance(data, dict):
            raise JUnitReportError("lcb's pytest probe output is not an object")
        if data.get("nonce") != probe.nonce:
            raise JUnitReportError("lcb's pytest probe output lacks this run's nonce (written by other code)")
        records.append(data)
    if not records:
        raise JUnitReportError("lcb's pytest probe left no usable output (empty)")
    return records


def read_probe(
    probe: Probe, errors: dict[str, list[dict[str, str]]] | None = None
) -> tuple[set[str], set[str], set[str], set[str]]:
    """`(reported, executed, deselected, ordinary)` node ids from the probe's output;
    JUnitReportError when missing, malformed or written without this run's nonce.

    Each JSON record is read and validated once. A record without `deselected` (pre-TD-16
    output) is an error; `inventory_errors` is optional (its absence reads as no error), and
    with `errors` given its validated `{file: [{nodeid, why}, ...]}` entries are added there
    keyed by the file path the probe recorded.
    """
    records = _read_probe_records(probe)
    out: list[set[str]] = []
    for key in ("reported", "executed", "deselected", "ordinary"):
        union: set[str] = set()
        for data in records:
            val = data.get(key)
            if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
                raise JUnitReportError(f"lcb's pytest probe output has no list of strings {key!r}")
            union |= set(val)
        out.append(union)
    if errors is not None:
        for data in records:
            val = data.get("inventory_errors", [])
            if not isinstance(val, list):
                raise JUnitReportError("lcb's pytest probe output has no list of objects 'inventory_errors'")
            for entry in val:
                if not isinstance(entry, dict) or not all(
                    isinstance(entry.get(k), str) for k in ("file", "nodeid", "why")
                ):
                    raise JUnitReportError("lcb's pytest probe output has a malformed 'inventory_errors' entry")
                errors.setdefault(entry["file"], []).append(
                    {"file": entry["file"], "nodeid": entry["nodeid"], "why": entry["why"]}
                )
    return out[0], out[1], out[2], out[3]


# `python -<flags>m <module>`: flags that take no argument may be bundled before `m`.
_PYTHON_BUNDLED_M_RE = re.compile(r"^-[bBdEhiIOPqRsSuvx]*m(.*)$")
_PYTEST_EXES = ("pytest", "py.test", "pytest.exe", "py.test.exe")

# `uv` options, from `uv run --help` (uv 0.13.10) plus the hidden ones it accepts. Any other option makes
# a `uv` command unrecognised (CI then reports `locked_tests_not_run`, never a pytest run it cannot place).
# Global options may also come before `run`; the run options only after it.
_UV_GLOBAL_FLAGS = frozenset(
    "--quiet --verbose --no-cache --system-certs --no-system-certs --native-tls --no-native-tls --offline "
    "--no-offline --no-progress --no-config --managed-python --no-managed-python --no-python-downloads "
    "--allow-python-downloads --preview --no-preview --no-color --isolated --show-settings --help --version".split()
)
_UV_GLOBAL_VALUES = frozenset(
    "--color --allow-insecure-host --trusted-host --directory --project --config-file --cache-dir "
    "--python-preference --python-fetch --preview-features".split()
)
_UV_RUN_FLAGS = _UV_GLOBAL_FLAGS | frozenset(
    "--all-extras --no-all-extras --dev --no-dev --only-dev --no-default-groups --all-groups --module "
    "--no-editable --editable --exact --inexact --no-exact --no-env-file --active --no-active --no-sync "
    "--locked --no-locked --frozen --no-frozen --all-packages --no-project --no-index --upgrade --no-upgrade "
    "--no-sources --reinstall --no-reinstall --compile-bytecode --no-compile-bytecode --no-build-isolation "
    "--build-isolation --no-build --build --no-binary --binary --require-build-hashes "
    "--no-require-build-hashes --refresh --no-refresh --script --gui-script".split()
)
_UV_RUN_VALUES = _UV_GLOBAL_VALUES | frozenset(
    "--extra --no-extra --group --no-group --only-group --no-editable-package --env-file --with --with-editable "
    "--with-requirements --package --python-platform --index --default-index --index-url --extra-index-url "
    "--find-links --index-strategy --keyring-provider --upgrade-package --upgrade-group --resolution "
    "--prerelease --prerelease-package --fork-strategy --exclude-newer --exclude-newer-package "
    "--no-sources-package --reinstall-package --link-mode --config-setting --config-settings-package "
    "--no-build-isolation-package --no-build-package --no-binary-package --refresh-package --python".split()
)
_UV_GLOBAL_SHORT_FLAGS, _UV_RUN_SHORT_FLAGS = "qvnhV", "qvnhmsU"
_UV_RUN_SHORT_VALUES = "wifPCp"  # -w/--with, -i, -f, -P, -C, -p/--python
# The command is a script file, not an executable: never pytest.
_UV_SCRIPT_OPTS = ("--script", "--gui-script", "-s")


def uv_run_command(argv: list[str]) -> tuple[int, bool] | None:
    """`(index of <command>, module mode)` for `uv [global opts] run [opts] [--] <command> ...`, else None.

    Module mode is `-m`/`--module`: `<command>` is then a module run as `python -m <command>`. Values
    are skipped in every form uv takes (`--with x`, `--with=x`, `-p 3.12`, `-p3.12`, `-p=3.12`, `-qp 3.12`).
    Everything from `<command>` on, `--` included, belongs to the command.
    """
    if not argv or Path(argv[0]).name.lower() not in ("uv", "uv.exe"):
        return None
    in_run = module = False
    i = 1
    while i < len(argv):
        arg = argv[i]
        if not arg.startswith("-") or arg == "-":
            if in_run:
                return i, module
            if arg != "run":
                return None  # another subcommand (`uv pip`, `uv tool run`)
            in_run = True
            i += 1
            continue
        if arg == "--":
            return (i + 1, module) if in_run and i + 1 < len(argv) else None
        flags, values = (_UV_RUN_FLAGS, _UV_RUN_VALUES) if in_run else (_UV_GLOBAL_FLAGS, _UV_GLOBAL_VALUES)
        if arg.startswith("--"):
            name, eq, _ = arg.partition("=")
            if name in values:
                i += 1 if eq else 2
                continue
            if eq or name not in flags or name in _UV_SCRIPT_OPTS:
                return None
            module = module or name == "--module"
            i += 1
            continue
        short_flags = _UV_RUN_SHORT_FLAGS if in_run else _UV_GLOBAL_SHORT_FLAGS
        short_values = _UV_RUN_SHORT_VALUES if in_run else ""
        for j, ch in enumerate(arg[1:], start=1):
            if ch in short_values:
                i += 1 if j + 1 < len(arg) else 2  # `-p3.12` / `-p=3.12` carry the value
                break
            if ch not in short_flags or ch == "s":
                return None
            module = module or ch == "m"
        else:
            i += 1
    return None


def _python_m_pytest_args(argv: list[str], python: int, module: str = "pytest") -> int | None:
    """Index of `module`'s first argument in `<python> [-flags] -m <module> ...` at `python`, else None."""
    i = python + 1
    while i < len(argv):
        arg = argv[i]
        bundled = _PYTHON_BUNDLED_M_RE.match(arg)
        if bundled:
            if bundled.group(1):
                return i + 1 if bundled.group(1) == module else None
            return i + 2 if i + 1 < len(argv) and argv[i + 1] == module else None
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            continue
        if not arg.startswith("-") or arg == "-" or arg.startswith("-c"):
            return None
        i += 1
    return None


def pytest_runner(argv: list[str]) -> tuple[int | None, int | None]:
    """`(python, pytest_args)` of a command, `uv run` unwrapped: the index of the Python executable lcb
    may pass `-X` to, and the index where pytest's own arguments start (None when it is not pytest)."""
    start, module = uv_run_command(argv) or (0, False)
    if start >= len(argv):
        return None, None
    if module:  # `uv run -m pytest ...`: uv starts the interpreter itself
        return None, (start + 1 if argv[start] == "pytest" else None)
    exe = Path(argv[start]).name
    if exe.lower() in _PYTEST_EXES:
        return None, start + 1
    if not _PYTHON_EXE_RE.match(exe):
        return None, None
    return start, _python_m_pytest_args(argv, start)


def with_pytest_flags(argv: list[str], flags: list[str]) -> list[str]:
    """`argv` with lcb's `flags` in its pytest part: after the command's own options, before a `--` that
    ends pytest's options (after it they would be paths), never among `uv`'s or Python's options."""
    start = pytest_runner(argv)[1]
    if start is None:
        raise ValueError(f"not a pytest command: {argv}")
    at = next((k for k in range(start, len(argv)) if argv[k] == "--"), len(argv))
    return [*argv[:at], *flags, *argv[at:]]


def is_pytest_command(argv: list[str]) -> bool:
    """True for `pytest ...`, `py.test ...` and `<python> [-flags] -m pytest ...`, each also under
    `uv run [uv options]`, and for `uv run [uv options] -m pytest ...`."""
    return pytest_runner(argv)[1] is not None


def is_unittest_command(argv: list[str]) -> bool:
    """True for `<python> [-flags] -m unittest ...` (any interpreter path), also under `uv run [uv options]`,
    and for `uv run [uv options] -m unittest ...`."""
    start, module = uv_run_command(argv) or (0, False)
    if start >= len(argv):
        return False
    if module:
        return argv[start] == "unittest"
    if not _PYTHON_EXE_RE.match(Path(argv[start]).name):
        return False
    return _python_m_pytest_args(argv, start, "unittest") is not None


# unittest's closing summary line (`TextTestResult.printErrors` + `TextTestRunner.run`): "Ran 1 test in 0.000s".
_UNITTEST_RAN_RE = re.compile(r"^Ran (\d+) tests? in \d+(?:\.\d+)?s\s*$", re.MULTILINE)
# Its result line after that: "OK", "FAILED (failures=1)", "OK (skipped=2, expected failures=1)".
_UNITTEST_RESULT_RE = re.compile(r"^(?:OK|FAILED|NO TESTS RAN) \(([^)\n]*)\)\s*$", re.MULTILINE)


def _unittest_not_executed(text: str) -> tuple[int, int]:
    """The largest `skipped=` and `expected failures=` values on any unittest result line in `text`."""
    skipped = expected = 0
    for inner in _UNITTEST_RESULT_RE.findall(text):
        for part in inner.split(","):
            key, _, val = part.strip().partition("=")
            if val.isdigit():
                if key == "skipped":
                    skipped = max(skipped, int(val))
                elif key == "expected failures":
                    expected = max(expected, int(val))
    return skipped, expected


def unittest_tests_ran(argv: list[str], stdout: str, stderr: str) -> int | None:
    """Tests a `python -m unittest` run executed: the smallest `Ran N tests in ...s` count on stdout and
    stderr alike, minus the largest `skipped=` and the largest `expected failures=` values on any of its
    result lines (`OK (...)` / `FAILED (...)`), floored at 0 (pytest's `tests - skipped` rule, where xfail
    counts as skipped). None when `argv` is not unittest or no `Ran N tests` line was printed (callers
    treat that as no executed test when the run exits 0).

    Python 3.12+ exits 5 when no test ran; 3.11 prints "Ran 0 tests ... OK" and exits 0, and every Python
    exits 0 when all tests are skipped ("Ran 2 tests ... OK (skipped=2)"). Unlike pytest's count (a JUnit
    report lcb owns, never stdout), this reads output the code under test controls, so it is a best-effort,
    fail-closed check: each extra or fake line can only lower the count (a "Ran 0" wins over a fake nonzero
    one printed by an `atexit` hook or a swapped `sys.stderr`; a larger fake `skipped=` subtracts more), and
    a missing summary is no count. Code in the run can still hide the real summary and print a fake nonzero
    one, so the count is not one the run cannot forge.
    """
    if not is_unittest_command(argv):
        return None
    found = _UNITTEST_RAN_RE.findall(stdout or "") + _UNITTEST_RAN_RE.findall(stderr or "")
    if not found:
        return None
    out_skipped, out_expected = _unittest_not_executed(stdout or "")
    err_skipped, err_expected = _unittest_not_executed(stderr or "")
    ran = min(int(n) for n in found)
    return max(0, ran - max(out_skipped, err_skipped) - max(out_expected, err_expected))


# pytest's defaults for the settings that decide which files, classes and functions it collects.
PYTEST_COLLECT_DEFAULTS: dict[str, tuple[str, ...]] = {
    "python_files": ("test_*.py", "*_test.py"),
    "python_classes": ("Test",),
    "python_functions": ("test",),
}
# The files pytest takes its configuration from, in its precedence order (pytest 9, `CONFIG_LOADERS_BY_NAME`).
_PYTEST_CONFIG_NAMES = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml", "tox.ini",
                        "setup.cfg")


class PytestConfigError(Exception):
    """The base commit's pytest configuration cannot be read the way pytest reads it."""


def _parse_pytest_ini(text: str, name: str) -> dict[str, dict[str, str]]:
    """Sections of an INI file the way pytest's `iniconfig` reads them: `#`/`;` comments on their own
    lines only, `=` or `:` between name and value, indented lines continue a value (joined with newlines),
    duplicate sections or names are errors."""
    sections: dict[str, dict[str, list[str]]] = {}
    section: str | None = None
    value: list[str] | None = None
    for lineno, raw in enumerate(text.removeprefix("﻿").splitlines(True), start=1):
        line = "" if raw.lstrip()[:1] in "#;" else raw.rstrip()
        if not line:
            continue
        if line[0] == "[":
            head = line
            for ch in "#;":
                head = head.split(ch)[0].rstrip()
            if head[-1] == "]":
                section, value = head[1:-1], None
                if not section or section in sections:
                    raise PytestConfigError(f"{name}:{lineno}: empty or duplicate section [{section}]")
                sections[section] = {}
                continue
            more = line.strip()
        elif not line[0].isspace():
            key, sep, rest = line.partition("=")
            if not sep or ":" in key:
                key, sep, rest = line.partition(":")
                if not sep:
                    raise PytestConfigError(f"{name}:{lineno}: unexpected line {line!r}")
            key = key.strip()
            if section is None or key in sections[section]:
                raise PytestConfigError(f"{name}:{lineno}: {key!r} outside a section or set twice")
            value = [rest.strip()] if rest.strip() else []
            sections[section][key] = value
            continue
        else:
            more = line.strip()
        if value is None:
            raise PytestConfigError(f"{name}:{lineno}: unexpected value continuation")
        value.append(more)
    return {sec: {k: "\n".join(v) for k, v in items.items()} for sec, items in sections.items()}


def _parse_toml(text: str, name: str) -> dict[str, Any]:
    try:
        import tomllib
    except ImportError as exc:  # Python 3.10
        raise PytestConfigError(f"{name}: reading TOML needs Python 3.11 or newer (tomllib)") from exc
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise PytestConfigError(f"{name}: {exc}") from exc


def _pytest_config_values(name: str, text: str) -> tuple[dict[str, Any], bool] | None:
    """`(settings, toml_mode)` pytest takes from config file `name`, or None when it holds no pytest
    configuration and pytest looks further. `pytest.toml`/`.pytest.toml`/`pytest.ini`/`.pytest.ini` count
    even when empty; errors pytest raises on the file are `PytestConfigError`."""
    if name in ("pytest.toml", ".pytest.toml"):
        doc = _parse_toml(text, name)
        if "pytest" in doc:
            if not isinstance(doc["pytest"], dict):
                raise PytestConfigError(f"{name}: [pytest] is not a table")
            return dict(doc["pytest"]), True
        if any(not isinstance(v, dict) for v in doc.values()):
            raise PytestConfigError(f"{name}: pytest configuration must be under a [pytest] table")
        return {}, True
    if name == "pyproject.toml":
        tool = _parse_toml(text, name).get("tool", {})
        tool_pytest = tool.get("pytest", {}) if isinstance(tool, dict) else None
        if not isinstance(tool_pytest, dict):
            raise PytestConfigError(f"{name}: [tool] or [tool.pytest] is not a table")
        native = {k: v for k, v in tool_pytest.items() if k != "ini_options"}
        ini = tool_pytest.get("ini_options")
        if native and ini:
            raise PytestConfigError(f"{name}: both [tool.pytest] and [tool.pytest.ini_options]")
        if native:
            return native, True
        if ini is None:
            return None
        if not isinstance(ini, dict):
            raise PytestConfigError(f"{name}: [tool.pytest.ini_options] is not a table")
        return {k: v if isinstance(v, list) else str(v) for k, v in ini.items()}, False
    sections = _parse_pytest_ini(text, name)
    if name in ("pytest.ini", ".pytest.ini"):
        return sections.get("pytest", {}), False
    if name == "tox.ini":
        return (sections["pytest"], False) if "pytest" in sections else None
    if "tool:pytest" in sections:  # setup.cfg
        return sections["tool:pytest"], False
    if "pytest" in sections:
        raise PytestConfigError(f"{name}: [pytest] in setup.cfg is no longer supported by pytest")
    return None


def _pytest_args_setting(value: Any, toml_mode: bool, key: str, name: str) -> tuple[str, ...]:
    """A pytest `args` setting as `config.getini` returns it: an INI string split with `shlex`, a list as is."""
    if isinstance(value, str) and not toml_mode:
        try:
            items: Any = shlex.split(value)
        except ValueError as exc:
            raise PytestConfigError(f"{name}: {key}: {exc}") from exc
    else:
        items = value
    if not isinstance(items, list) or not all(isinstance(item, str) for item in items):
        raise PytestConfigError(f"{name}: {key} is not a list of strings: {value!r}")
    return tuple(items)


def base_pytest_patterns(root: Path, base_sha: str) -> dict[str, tuple[str, ...]]:
    """`python_files`, `python_classes` and `python_functions` from the base commit's pytest configuration
    at the repository root: the first of `_PYTEST_CONFIG_NAMES` that pytest would take, unset keys and no
    configuration at all giving pytest's defaults. A config name that is a symlink is refused (pytest would
    follow it); a directory or submodule of that name is skipped, as pytest skips it."""
    listing = run_git(root, ["ls-tree", "-z", base_sha, "--", *_PYTEST_CONFIG_NAMES])
    if listing.returncode != 0:
        raise PytestConfigError(f"git ls-tree failed: {listing.stderr.strip()}")
    entries: dict[str, tuple[str, str]] = {}
    for record in listing.stdout.split("\0"):
        meta, _, path = record.partition("\t")
        if path:
            mode, kind, _sha = meta.split()
            entries[path] = (mode, kind)
    for name in _PYTEST_CONFIG_NAMES:
        mode, kind = entries.get(name, ("", ""))
        if kind != "blob":
            continue
        if mode == "120000":
            raise PytestConfigError(f"{name} is a symlink at the base commit")
        blob = run_git(root, ["cat-file", "blob", f"{base_sha}:{name}"])
        if blob.returncode != 0:
            raise PytestConfigError(f"cannot read {name} at the base commit: {blob.stderr.strip()}")
        found = _pytest_config_values(name, blob.stdout)
        if found is not None:
            values, toml_mode = found
            return {
                key: _pytest_args_setting(values[key], toml_mode, key, name) if key in values else default
                for key, default in PYTEST_COLLECT_DEFAULTS.items()
            }
    return dict(PYTEST_COLLECT_DEFAULTS)


def pytest_file_matches(path: Path, patterns: tuple[str, ...]) -> bool:
    """pytest's `fnmatch_ex` over `python_files`: a pattern without a separator matches the file's base
    name; one with a separator matches the absolute path (a relative one with `*/` put in front)."""
    for pattern in patterns:
        if sys.platform.startswith("win") and os.sep not in pattern and "/" in pattern:
            pattern = pattern.replace("/", os.sep)
        if os.sep not in pattern:
            name = path.name
        else:
            name = str(path)
            if path.is_absolute() and not os.path.isabs(pattern):
                pattern = f"*{os.sep}{pattern}"
        if fnmatch(name, pattern):
            return True
    return False


def pytest_name_matches(name: str, options: tuple[str, ...]) -> bool:
    """pytest's `python_classes`/`python_functions` test: an option is a name prefix, or a glob when it
    holds `*`, `?` or `[`."""
    return any(
        name.startswith(opt) or (any(ch in opt for ch in "*?[") and fnmatch(name, opt)) for opt in options
    )
