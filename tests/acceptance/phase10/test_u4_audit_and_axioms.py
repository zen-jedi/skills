"""P10.U4: pure-AST assumption footprint (`#print axioms`) via `lcb ground --assumptions`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))

import p1_helpers as h  # noqa: E402

CALC = "def add(a, b):\n    return a + b\n"
BASE_PYTEST = """\
from src.calc import add


def test_add():
    assert add(1, 2) == 3
    assert add(0, 0) == 0
"""


def _setup_repo(tmp_path: Path, files: dict[str, str]) -> tuple[Path, str]:
    repo = h.make_repo(tmp_path, with_policy=h.policy(), extra_files={"src/calc.py": CALC, **files})
    return repo, h.git(repo, "rev-parse", "HEAD").stdout.strip()


# --- #print axioms: pure-AST static assumption_footprint via `lcb ground --assumptions` ---------------------


def _ground_schema() -> dict[str, Any]:
    return json.loads((h.LCB_ROOT / "schemas" / "ground_result.schema.json").read_text(encoding="utf-8"))


def test_ground_assumptions_clean_tests_ignore_strings_comments_and_never_execute(tmp_path: Path) -> None:
    clean_test = '''\
import unittest
from pathlib import Path
import pytest

# Side effect if anyone executes or imports this file:
Path("executed.marker").write_text("ran", encoding="utf-8")
raise SystemExit(99)

# Comments mentioning mocks/skips must be ignored:
# from unittest import mock as m; m.patch("x"); MagicMock(); AsyncMock()
# monkeypatch.setattr(x, "y", 1); @pytest.mark.skip; @unittest.expectedFailure


def test_clean_literals():
    note = "unittest.mock.patch MagicMock AsyncMock monkeypatch.setenv @pytest.mark.skip pytest.xfail"
    """@pytest.mark.skipif(True, reason='docstring')"""
    assert len(note) > 0


class CleanCase(unittest.TestCase):
    def test_plain(self):
        self.assertEqual(1 + 1, 2)
'''
    repo, _ = _setup_repo(tmp_path, {"tests/test_clean.py": clean_test})
    rc, out = h.lcb(repo, "ground", "--assumptions", "tests/test_clean.py")
    assert rc == 0 and out["ok"] is True, out
    jsonschema.validate(out, _ground_schema())
    assert not (repo / "executed.marker").exists(), "AST scan must never execute subject code"
    fp = out["assumption_footprint"]
    assert fp == {
        "schema_version": "1.0",
        "scanned_files": ["tests/test_clean.py"],
        "not_scanned": [],
        "counts": {"mock": 0, "monkeypatch": 0, "skip": 0, "xfail": 0},
        "total": 0,
        "occurrences": [],
    }, fp


def test_ground_assumptions_detects_all_categories_aliases_decorators_and_fixtures_without_blocking(
    tmp_path: Path,
) -> None:
    rich_test = """\
import unittest
import unittest.mock
from unittest import mock as m
from unittest.mock import AsyncMock, MagicMock, patch as p

import pytest
from pytest import mark as pm

pytestmark = [pytest.mark.xfail(reason="module")]


@p.object(object, "__str__")
@m.patch("os.getcwd")
def test_mocks_and_monkeypatch(monkeypatch):
    monkeypatch.setenv("LCB_DEMO", "1")
    monkeypatch.setattr("os.name", "posix")
    a = MagicMock()
    b = AsyncMock()
    c = unittest.mock.patch("os.getpid")
    d = m.patch.object(object, "__repr__")
    with pytest.MonkeyPatch.context():
        pass
    assert a and b and c and d


@pytest.mark.skip(reason="not now")
@pytest.mark.skipif(True, reason="cond")
@pm.skip
def test_pytest_skips():
    pytest.skip("runtime skip")
    pytest.importorskip("missing_mod")


@pytest.mark.xfail(reason="known")
@pytest.mark.parametrize("v", [pytest.param(1, marks=pytest.mark.xfail)])
def test_pytest_xfail(v):
    pytest.xfail("runtime xfail")
    assert v == 1


class SkipCase(unittest.TestCase):
    @unittest.skip("ut skip")
    @unittest.skipIf(True, "ut skipif")
    @unittest.skipUnless(False, "ut skipunless")
    def test_ut_skips(self):
        self.skipTest("method skip")
        raise unittest.SkipTest("raised skip")

    @unittest.expectedFailure
    def test_ut_xfail(self):
        self.assertEqual(1, 2)
"""
    repo, _ = _setup_repo(tmp_path, {"tests/test_axioms.py": rich_test})
    rc, out = h.lcb(repo, "ground", "--assumptions")
    assert rc == 0 and out["ok"] is True, "assumption_footprint is informational and must not block"
    jsonschema.validate(out, _ground_schema())

    fp = out["assumption_footprint"]
    assert "tests/test_axioms.py" in fp["scanned_files"], fp
    occ = [item for item in fp["occurrences"] if item["path"] == "tests/test_axioms.py"]
    assert fp["total"] == len(fp["occurrences"]) and len(occ) > 0
    assert occ == sorted(occ, key=lambda x: (x["path"], x["line"], x["category"], x["symbol"]))
    assert {item["category"] for item in occ} == {"mock", "monkeypatch", "skip", "xfail"}
    for cat in ("mock", "monkeypatch", "skip", "xfail"):
        assert fp["counts"][cat] == sum(1 for item in fp["occurrences"] if item["category"] == cat)
        assert fp["counts"][cat] > 0, (cat, fp)

    by_line_cat = {(item["line"], item["category"]) for item in occ}
    # Spot-check exact line numbers across every category and alias form:
    assert (2, "mock") in by_line_cat  # import unittest.mock
    assert (3, "mock") in by_line_cat  # from unittest import mock as m
    assert (12, "mock") in by_line_cat  # @p.object(...)
    assert (13, "mock") in by_line_cat  # @m.patch(...)
    assert (14, "monkeypatch") in by_line_cat  # monkeypatch fixture param
    assert (15, "monkeypatch") in by_line_cat  # monkeypatch.setenv
    assert (16, "monkeypatch") in by_line_cat  # monkeypatch.setattr
    assert (17, "mock") in by_line_cat  # MagicMock()
    assert (18, "mock") in by_line_cat  # AsyncMock()
    assert (19, "mock") in by_line_cat  # unittest.mock.patch
    assert (20, "mock") in by_line_cat  # m.patch.object
    assert (21, "monkeypatch") in by_line_cat  # pytest.MonkeyPatch.context
    assert (9, "xfail") in by_line_cat  # pytestmark = [pytest.mark.xfail]
    assert (26, "skip") in by_line_cat  # @pytest.mark.skip
    assert (27, "skip") in by_line_cat  # @pytest.mark.skipif
    assert (28, "skip") in by_line_cat  # @pm.skip (aliased mark)
    assert (30, "skip") in by_line_cat  # pytest.skip(...)
    assert (31, "skip") in by_line_cat  # pytest.importorskip(...)
    assert (34, "xfail") in by_line_cat  # @pytest.mark.xfail
    assert (35, "xfail") in by_line_cat  # pytest.param(..., marks=pytest.mark.xfail)
    assert (37, "xfail") in by_line_cat  # pytest.xfail(...)
    assert (42, "skip") in by_line_cat  # @unittest.skip
    assert (43, "skip") in by_line_cat  # @unittest.skipIf
    assert (44, "skip") in by_line_cat  # @unittest.skipUnless
    assert (46, "skip") in by_line_cat  # self.skipTest
    assert (47, "skip") in by_line_cat  # raise unittest.SkipTest
    assert (49, "xfail") in by_line_cat  # @unittest.expectedFailure


def test_ground_assumptions_explicit_paths_errors_and_default_omission(tmp_path: Path) -> None:
    files = {
        "tests/test_one.py": "def test_a(monkeypatch):\n    monkeypatch.setenv('A', '1')\n",
        "tests/test_two.py": "import pytest\n\n@pytest.mark.xfail\ndef test_b():\n    assert False\n",
        "tests/test_broken.py": "def test_bad(:\n",
    }
    repo, _ = _setup_repo(tmp_path, files)

    # Without --assumptions, ground payload stays backwards-compatible (omits assumption_footprint).
    rc_plain, out_plain = h.lcb(repo, "ground", "--citations", "src/calc.py:add")
    assert rc_plain == 0 and "assumption_footprint" not in out_plain, out_plain

    # Explicit single file scans only that file.
    rc_one, out_one = h.lcb(repo, "ground", "--assumptions", "tests/test_one.py")
    assert rc_one == 0 and out_one["assumption_footprint"]["scanned_files"] == ["tests/test_one.py"]
    assert out_one["assumption_footprint"]["counts"] == {"mock": 0, "monkeypatch": 2, "skip": 0, "xfail": 0}

    # Broken syntax file is listed in not_scanned without failing the scan.
    rc_dir, out_dir = h.lcb(repo, "ground", "--assumptions", "tests")
    assert rc_dir == 0 and out_dir["ok"] is True
    assert {"path": "tests/test_broken.py", "reason": "syntax_error"} in out_dir["assumption_footprint"]["not_scanned"]

    # Missing target -> exit 2 missing_target; traversal -> exit 3 path_escapes_repo.
    rc_miss, out_miss = h.lcb(repo, "ground", "--assumptions", "tests/no_such.py")
    assert rc_miss == 2 and out_miss["code"] == "missing_target", out_miss
    outside = tmp_path / "outside.py"
    outside.write_text("import unittest.mock\n", encoding="utf-8")
    rc_esc, out_esc = h.lcb(repo, "ground", "--assumptions", "../outside.py")
    assert rc_esc == 3 and out_esc["code"] == "path_escapes_repo", out_esc


def test_ground_assumptions_refuses_in_repo_symlink_pointing_outside(tmp_path: Path) -> None:
    outside = tmp_path / "outside_secret.py"
    outside.write_text("import unittest.mock\nfrom unittest.mock import MagicMock\nMagicMock()\n", encoding="utf-8")
    outside_dir = tmp_path / "outside_dir"
    outside_dir.mkdir()
    (outside_dir / "test_outside.py").write_text("import pytest\npytest.xfail('leak')\n", encoding="utf-8")

    repo, _ = _setup_repo(tmp_path, {"tests/test_plain.py": BASE_PYTEST})
    (repo / "tests" / "test_escape_link.py").symlink_to(outside)
    (repo / "tests" / "escape_dir").symlink_to(outside_dir)

    # Explicit in-repo symlink pointing outside repo must fail closed with path_escapes_repo.
    rc_file, out_file = h.lcb(repo, "ground", "--assumptions", "tests/test_escape_link.py")
    assert rc_file == 3 and out_file["code"] == "path_escapes_repo", out_file

    rc_dir_link, out_dir_link = h.lcb(repo, "ground", "--assumptions", "tests/escape_dir")
    assert rc_dir_link == 3 and out_dir_link["code"] == "path_escapes_repo", out_dir_link

    # Scanning the parent directory must skip symlinks without following them outside the repo.
    rc_dir, out_dir = h.lcb(repo, "ground", "--assumptions", "tests")
    assert rc_dir == 0 and out_dir["ok"] is True, out_dir
    jsonschema.validate(out_dir, _ground_schema())
    fp = out_dir["assumption_footprint"]
    assert "tests/test_plain.py" in fp["scanned_files"], fp
    assert "tests/test_escape_link.py" not in fp["scanned_files"], fp
    assert all("outside" not in p for p in fp["scanned_files"]), fp
    assert fp["total"] == 0 and fp["occurrences"] == [], fp
    assert {"path": "tests/test_escape_link.py", "reason": "symlink"} in fp["not_scanned"], fp
    assert {"path": "tests/escape_dir", "reason": "symlink"} in fp["not_scanned"], fp


def test_ground_assumptions_does_not_follow_in_repo_symlink(tmp_path: Path) -> None:
    real_test = (
        "from unittest.mock import MagicMock\n\n\n"
        "def test_real():\n"
        "    assert MagicMock()\n"
    )
    repo, _ = _setup_repo(tmp_path, {"tests/test_real.py": real_test})
    (repo / "tests" / "test_alias.py").symlink_to("test_real.py")
    (repo / "tests" / "dir_link").symlink_to(".")

    # Explicit in-repo file symlink is recorded in not_scanned and never followed.
    rc_link, out_link = h.lcb(repo, "ground", "--assumptions", "tests/test_alias.py")
    assert rc_link == 0 and out_link["ok"] is True, out_link
    jsonschema.validate(out_link, _ground_schema())
    fp_link = out_link["assumption_footprint"]
    assert fp_link["scanned_files"] == [], fp_link
    assert fp_link["total"] == 0 and fp_link["occurrences"] == [], fp_link
    assert fp_link["not_scanned"] == [{"path": "tests/test_alias.py", "reason": "symlink"}], fp_link

    # Explicit path traversing an in-repo directory symlink is also never followed.
    rc_sub, out_sub = h.lcb(repo, "ground", "--assumptions", "tests/dir_link/test_real.py")
    assert rc_sub == 0 and out_sub["ok"] is True, out_sub
    fp_sub = out_sub["assumption_footprint"]
    assert fp_sub["scanned_files"] == [], fp_sub
    assert fp_sub["total"] == 0 and fp_sub["occurrences"] == [], fp_sub
    assert fp_sub["not_scanned"] == [{"path": "tests/dir_link/test_real.py", "reason": "symlink"}], fp_sub

    # Directory scan scans only regular files once and records symlinks in not_scanned.
    rc_dir, out_dir = h.lcb(repo, "ground", "--assumptions", "tests")
    assert rc_dir == 0 and out_dir["ok"] is True, out_dir
    fp_dir = out_dir["assumption_footprint"]
    assert "tests/test_real.py" in fp_dir["scanned_files"], fp_dir
    assert "tests/test_alias.py" not in fp_dir["scanned_files"], fp_dir
    assert all("dir_link" not in p for p in fp_dir["scanned_files"]), fp_dir
    assert fp_dir["counts"] == {"mock": 2, "monkeypatch": 0, "skip": 0, "xfail": 0}, fp_dir
    assert {"path": "tests/test_alias.py", "reason": "symlink"} in fp_dir["not_scanned"], fp_dir
    assert {"path": "tests/dir_link", "reason": "symlink"} in fp_dir["not_scanned"], fp_dir


def test_ground_assumptions_default_scan_handles_tracked_symlinked_test_files_safely(tmp_path: Path) -> None:
    outside = tmp_path / "outside_tracked.py"
    outside.write_text(
        "import pytest\n\n@pytest.mark.xfail(reason='outside')\ndef test_ext():\n    assert False\n",
        encoding="utf-8",
    )
    mock_test = "import unittest.mock\n\n\ndef test_mock():\n    assert True\n"
    repo, _ = _setup_repo(tmp_path, {"tests/test_plain.py": BASE_PYTEST, "tests/test_with_mock.py": mock_test})
    (repo / "tests" / "test_tracked_in_link.py").symlink_to("test_with_mock.py")
    (repo / "tests" / "test_tracked_out_link.py").symlink_to(outside)
    h.commit_all(repo, "track symlinked test files")

    ls_out = h.git(repo, "ls-files", "-s", "tests/test_tracked_in_link.py", "tests/test_tracked_out_link.py").stdout
    assert ls_out.count("120000 ") == 2, ls_out

    # Default repository-wide scan must not crash, must not follow either symlink, and must never read outside.
    rc, out = h.lcb(repo, "ground", "--assumptions")
    assert rc == 0 and out["ok"] is True, out
    jsonschema.validate(out, _ground_schema())
    fp = out["assumption_footprint"]
    assert {"tests/test_plain.py", "tests/test_with_mock.py"}.issubset(fp["scanned_files"]), fp
    assert "tests/test_tracked_in_link.py" not in fp["scanned_files"], fp
    assert "tests/test_tracked_out_link.py" not in fp["scanned_files"], fp
    assert fp["counts"] == {"mock": 1, "monkeypatch": 0, "skip": 0, "xfail": 0}, fp
    assert all(
        item["path"] not in {"tests/test_tracked_in_link.py", "tests/test_tracked_out_link.py"}
        for item in fp["occurrences"]
    ), fp
    assert {"path": "tests/test_tracked_in_link.py", "reason": "symlink"} in fp["not_scanned"], fp
    assert {"path": "tests/test_tracked_out_link.py", "reason": "symlink"} in fp["not_scanned"], fp
