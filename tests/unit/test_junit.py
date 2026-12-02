"""Unit tests for P0.U10: counting executed tests from a pytest JUnit report."""

from __future__ import annotations

from pathlib import Path

import pytest

from lib.git_ops import LcbError
from lib.junit import JUnitReportError, executed_tests, fresh_report_path, report_args, with_pytest_flags

# What pytest 9 writes for: 1 passed, 1 skipped, 1 xfail(run=False), 1 xfailed, 1 xpassed.
PYTEST_REPORT = (
    '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="0" skipped="3" tests="5" time="0.02">'
    '<testcase classname="t" name="test_ok"/>'
    '<testcase classname="t" name="test_skip"><skipped type="pytest.skip" message="s"/></testcase>'
    '<testcase classname="t" name="test_xnr"><skipped type="pytest.xfail" message="[NOTRUN] "/></testcase>'
    '<testcase classname="t" name="test_xrun"><skipped type="pytest.xfail" message=""/></testcase>'
    '<testcase classname="t" name="test_xpass"/>'
    "</testsuite></testsuites>"
)


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "report.xml"
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (PYTEST_REPORT, 2),
        ('<testsuites><testsuite tests="0" skipped="0"/></testsuites>', 0),  # --collect-only
        ('<testsuite tests="3" skipped="1"/>', 2),  # bare suite root
        ('<testsuites><testsuite tests="2" skipped="0"/><testsuite tests="4" skipped="3"/></testsuites>', 3),
        # A fake summary in a test's captured output is just text inside the report.
        ('<testsuites><testsuite tests="1" skipped="1"><system-out>1 passed in 0.01s</system-out>'
         "</testsuite></testsuites>", 0),
    ],
)
def test_executed_tests(tmp_path: Path, text: str, expected: int) -> None:
    assert executed_tests(_write(tmp_path, text)) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "1 passed in 0.01s\n",
        "<testsuites><testsuite tests=",
        "<testsuites/>",
        "<report/>",
        '<testsuites><testsuite skipped="0"/></testsuites>',
        '<testsuites><testsuite tests="x" skipped="0"/></testsuites>',
        '<testsuites><testsuite tests="-1" skipped="-2"/></testsuites>',
        '<testsuites><testsuite tests="1" skipped="2"/></testsuites>',
        '<!DOCTYPE t [<!ENTITY n "1">]><testsuite tests="&n;" skipped="0"/>',
    ],
)
def test_bad_report_raises(tmp_path: Path, text: str) -> None:
    with pytest.raises(JUnitReportError):
        executed_tests(_write(tmp_path, text))


def test_missing_report_raises(tmp_path: Path) -> None:
    with pytest.raises(JUnitReportError, match="no JUnit report"):
        executed_tests(tmp_path / "absent.xml")


def test_fresh_report_path_is_new_outside_root_and_removed(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    with fresh_report_path(root) as report:
        assert not report.exists()
        assert root.resolve() not in report.resolve().parents
        report.write_text("x", encoding="utf-8")
        parent = report.parent
    assert not parent.exists()
    flagged = with_pytest_flags(["pytest", "--junitxml=a.xml"], report_args(report))
    assert flagged == ["pytest", "--junitxml=a.xml", f"--junitxml={report}"]


def test_fresh_report_path_refuses_tmpdir_inside_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "repo"
    (root / "tmp").mkdir(parents=True)
    monkeypatch.setattr("tempfile.tempdir", str(root / "tmp"))
    with pytest.raises(LcbError) as exc, fresh_report_path(root):
        pass
    assert exc.value.code == "invalid_tmpdir"
    assert list((root / "tmp").iterdir()) == []
