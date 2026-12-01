"""Count executed tests from a JUnit XML report that lcb asks pytest to write (stdlib only).

Stdout is never used for the count: code under test controls it (`-s -p no:terminal` plus a printed
summary line). The report path is fresh and lies outside the repository; a missing or malformed
report is an error the caller must treat as a failed run.
"""

from __future__ import annotations

import shutil
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Generator
from contextlib import contextmanager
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


def ci_report_args(report: Path, root: Path) -> list[str]:
    """Flags appended to a CI pytest run so each test case can be mapped back to its file.

    Appended last, so they override `addopts` from pytest config and the command itself: the report
    path, `xunit1` (adds the `file` attribute), no classname prefix, and the repository as rootdir
    (file and classname are relative to it).
    """
    return [f"--junitxml={report}", "-o", "junit_family=xunit1", "--junit-prefix=", f"--rootdir={root}"]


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


def executed_cases(report: Path) -> set[tuple[str, str]]:
    """`(file, classname)` of every test case without a `<skipped>` child (needs an `xunit1` report).

    `file` is where the test function is defined, `classname` comes from the node id; both are
    relative to pytest's rootdir. Collection errors have an empty classname.
    """
    cases: set[tuple[str, str]] = set()
    for suite in _load_suites(report):
        for case in suite.iter("testcase"):
            if case.find("skipped") is not None:
                continue
            file = (case.get("file") or "").replace("\\", "/")
            cases.add((file, case.get("classname") or ""))
    return cases


def case_runs_file(case: tuple[str, str], rel: str) -> bool:
    """True when an executed `case` is a test from `rel`: defined there and collected from it.

    Requiring both stops a test imported into another module (right file, wrong classname) and a
    module named `tests.test_app.py` (right classname, wrong file) from standing in for `rel`.
    """
    file, classname = case
    module = rel[: -len(".py")].replace("/", ".") if rel.endswith(".py") else rel.replace("/", ".")
    return file == rel and (classname == module or classname.startswith(module + "."))
