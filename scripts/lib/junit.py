"""Count executed tests from a JUnit XML report that lcb asks pytest to write (stdlib only).

Stdout is never used for the count: code under test controls it (`-s -p no:terminal` plus a printed
summary line). The report path is fresh and lies outside the repository; a missing or malformed
report is an error the caller must treat as a failed run.
"""

from __future__ import annotations

import json
import secrets
import shutil
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .git_ops import EXIT_CLI_ERROR, LcbError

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


def with_report(argv: list[str], report: Path) -> list[str]:
    """Append `--junitxml=<report>`; pytest keeps the last value, so an earlier one is overridden."""
    return [*argv, f"--junitxml={report}"]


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

    Appended last, so they override `addopts` from pytest config and the command itself: the report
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
    """`(file, classes, function)` of a pytest node id, parameters dropped; None without a `::` part."""
    head = node_id.partition("[")[0]
    parts = head.split("::")
    if len(parts) < 2 or not all(parts):
        return None
    return parts[0], tuple(parts[1:-1]), parts[-1]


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
PROBE_ENV = "LCB_CI_PROBE_OUT"
# The nonce is part of the module source, never in the environment or argv: code that only shadows
# the module name (a repo-root module, `pythonpath` in pytest config) cannot know it.
_PROBE_SOURCE = '''"""lcb CI probe: the node ids pytest reported, and those whose call phase ran (not skipped)."""
import json
import os

_NONCE = @NONCE@
_OUT = os.environ.pop(@ENV@, "")
_reported = set()
_executed = set()


def pytest_runtest_logreport(report):
    _reported.add(report.nodeid)
    if report.when == "call" and not report.skipped:
        _executed.add(report.nodeid)


def pytest_sessionfinish(session):
    if _OUT:
        with open(_OUT, "w", encoding="utf-8") as fh:
            json.dump({"nonce": _NONCE, "reported": sorted(_reported), "executed": sorted(_executed)}, fh)
'''


@dataclass(frozen=True)
class Probe:
    """One run's probe: the module name to load with `-p`, where it writes, and the nonce it echoes."""

    module: str
    out: Path
    nonce: str


def write_probe(directory: Path) -> Probe:
    """Write a probe plugin with a random module name and nonce into `directory` (put it on PYTHONPATH).

    Node ids come from pytest's own reports, which a test fixture cannot rewrite the way it can
    rewrite JUnit attributes. A random name per run means no module in the change can be imported
    in its place; code inside the pytest process can still find and imitate it.
    """
    module = PROBE_PREFIX + secrets.token_hex(8)
    nonce = secrets.token_hex(16)
    source = _PROBE_SOURCE.replace("@NONCE@", repr(nonce)).replace("@ENV@", repr(PROBE_ENV))
    (directory / f"{module}.py").write_text(source, encoding="utf-8")
    return Probe(module, directory / "probe.json", nonce)


def read_probe(probe: Probe) -> tuple[set[str], set[str]]:
    """`(reported, executed)` node ids from the probe's output; JUnitReportError when missing, malformed
    or written without this run's nonce."""
    try:
        data = json.loads(probe.out.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise JUnitReportError(f"lcb's pytest probe left no usable output ({exc})") from exc
    if not isinstance(data, dict):
        raise JUnitReportError("lcb's pytest probe output is not an object")
    if data.get("nonce") != probe.nonce:
        raise JUnitReportError("lcb's pytest probe output lacks this run's nonce (written by other code)")
    out: list[set[str]] = []
    for key in ("reported", "executed"):
        val = data.get(key)
        if not isinstance(val, list) or not all(isinstance(x, str) for x in val):
            raise JUnitReportError(f"lcb's pytest probe output has no list of strings {key!r}")
        out.append(set(val))
    return out[0], out[1]
