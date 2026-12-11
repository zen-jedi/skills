"""Unit tests for P0.U10: counting executed tests from a pytest JUnit report."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from lib.git_ops import LcbError
from lib.junit import (
    JUnitReportError,
    executed_tests,
    fresh_report_path,
    report_args,
    split_node_id,
    with_pytest_flags,
)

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


@pytest.mark.parametrize(
    ("node_id", "expected"),
    [
        # A `[` in the locked file name is kept whole; the parameters are cut at the first `[`
        # after the `::` (class and function names are identifiers, so that `[` opens them).
        ("tests/test_[gh].py::TestModel::test_user", ("tests/test_[gh].py", ("TestModel",), "test_user")),
        ("tests/test_[gh].py::test_f", ("tests/test_[gh].py", (), "test_f")),
        ("tests/test_[gh].py::test_g[p]", ("tests/test_[gh].py", (), "test_g")),
        ("tests/test_[gh].py::test_g[a::b[1]]", ("tests/test_[gh].py", (), "test_g")),
        # Parameter ids may hold `[`, `]` and `::`; only the part after the last `::`-separated
        # identifier is dropped.
        ("tests/test_app.py::TestX::test_m[a][b]", ("tests/test_app.py", ("TestX",), "test_m")),
        ("tests/test_app.py::TestX::test_m[a::b[1]]", ("tests/test_app.py", ("TestX",), "test_m")),
        ("tests/test_app.py", None),
        ("tests/test_app.py::", None),
        ("tests/test_[gh].py", None),
    ],
)
def test_split_node_id_keeps_bracketed_file_names(node_id: str, expected: tuple | None) -> None:
    assert split_node_id(node_id) == expected


def test_split_node_id_matches_real_pytest_node_ids(tmp_path: Path) -> None:
    """Oracle: pytest's own `--collect-only` node ids for a file named with `[` parse back to that file.

    A parametrized test whose ids hold `::` and nested `[` is included, so the cut cannot be at the
    first `[` of the whole node id (that one belongs to the file name).
    """
    fixture = tmp_path / "test_[gh].py"
    fixture.write_text(
        "import pytest\n\n\n"
        "@pytest.mark.parametrize(\n"
        "    \"pair\", [pytest.param((\"a\", \"b\"), id=\"a::b[x]\"), pytest.param((\"c\", \"d\"), id=\"c]d\")]\n"
        ")\n"
        "def test_pair(pair):\n"
        "    assert pair\n\n\n"
        "class TestModel:\n"
        "    @pytest.mark.parametrize(\"n\", [pytest.param(1, id=\"n::1\")])\n"
        "    def test_user(self, n):\n"
        "        assert n\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k not in ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # No path argument: pytest refuses one that itself holds `[]` ("path cannot contain []
    # parametrization"), but collects the file by directory with its name in every node id.
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    node_ids = [line for line in proc.stdout.splitlines() if line.startswith("test_") and "::" in line]
    assert len(node_ids) == 3, proc.stdout
    parsed = {split_node_id(nid) for nid in node_ids}
    assert parsed == {
        ("test_[gh].py", (), "test_pair"),
        ("test_[gh].py", ("TestModel",), "test_user"),
    }
