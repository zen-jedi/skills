"""P8.U3: a change that weakens an unlocked test is blocked. See docs/specs/phase-8.md.

Every case runs lcb through the CLI on a fixture repository. `cli` is `guard --mode cli --no-require-verify`
under a scope from `triage`; `ci` is `guard --mode ci --base-ref <base>` with no scope, after the change is
committed. Both fixtures commit a policy that locks `tests/test_app.py`. The snapshot cases run `pre-commit`
(index), `pre-push` (HEAD) and `ci` (HEAD and uncommitted tracked edits) directly.
"""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase1"))

import p1_helpers as h  # noqa: E402

CALC = "def add(a, b):\n    return a + b\n\n\ndef div(a, b):\n    return a / b\n"
BASE_TEST = '''import unittest

import pytest

from src.calc import add, div


def test_add():
    assert add(1, 2) == 3
    assert add(0, 0) == 0


def test_div_by_zero():
    with pytest.raises(ZeroDivisionError):
        div(1, 0)


class TestNeg:
    def test_neg(self):
        assert add(-1, -1) == -2


class CalcCase(unittest.TestCase):
    def test_eq(self):
        self.assertEqual(add(2, 2), 4)
'''
REL = "tests/test_calc.py"
DIV_BLOCK = "def test_div_by_zero():\n    with pytest.raises(ZeroDivisionError):\n        div(1, 0)\n\n\n"
ADD_REAL = "    assert add(1, 2) == 3\n"
EQ_REAL = "        self.assertEqual(add(2, 2), 4)\n"
SURFACES = ("cli", "ci")
SNAPSHOT = {"cli": "working_tree", "ci": "head_and_tracked_edits"}
APPROVAL_HINT = " Or a human listed in the base policy's approvers signs this exact diff"
NEXT = " since the base. Next: restore the test from the base commit, or keep it at least as strong; a test that " \
       "must go needs a human."
README_SENTENCE = (
    "`guard` compares each test function of a changed Python test file with its copy at the base and reports "
    "`weakened_test` when the test was deleted, has fewer checks, has a trivially true check in place of a real "
    "one, or gained a skip or xfail marker."
)


def counts(checks: int, trivial: int = 0, skips: int = 0) -> dict[str, int]:
    return {"checks": checks, "trivial": trivial, "skips": skips}


ADD = counts(2)
ONE = counts(1)


def weakened(function: str, change: str, before: dict[str, int], after: dict[str, int] | None,
             path: str = REL, now_at: dict[str, str] | None = None) -> dict[str, Any]:
    return {"code": "weakened_test", "path": path, "function": function, "change": change, "now_at": now_at,
            "before": before, "after": after}


def _scope(repo: Path) -> None:
    rc, out = h.lcb(repo, "triage", "--targets", "src/calc.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**")
    assert rc == 0, out


def _build(where: Path, extra: dict[str, str] | None, scoped: bool) -> tuple[Path, str]:
    files = {"src/calc.py": CALC, REL: BASE_TEST, **(extra or {})}
    repo = h.make_repo(where, with_policy=h.policy(), extra_files=files)
    if scoped:
        _scope(repo)
    return repo, h.git(repo, "rev-parse", "HEAD").stdout.strip()


_BASES: dict[bool, tuple[Path, str]] = {}
_BASE_DIR: list[Path] = []


@pytest.fixture(scope="module", autouse=True)
def _base_dir(tmp_path_factory: pytest.TempPathFactory) -> Any:
    """The two standard fixtures (with and without a scope) are built once per worker and copied per case;
    neither `.lcb/` nor the git dir holds an absolute path."""
    _BASE_DIR[:] = [tmp_path_factory.mktemp("u3-bases")]
    yield
    _BASES.clear()


def _repo(tmp_path: Path, extra: dict[str, str] | None = None, *, scoped: bool = False) -> tuple[Path, str]:
    if extra is not None:
        return _build(tmp_path, extra, scoped)
    if scoped not in _BASES:
        _BASES[scoped] = _build(_BASE_DIR[0] / ("scoped" if scoped else "plain"), None, scoped)
    src, base = _BASES[scoped]
    shutil.copytree(src, tmp_path / "repo", symlinks=True)
    (tmp_path / "home").mkdir(exist_ok=True)
    return (tmp_path / "repo").resolve(), base


def _apply(repo: Path, edits: dict[str, str | None]) -> None:
    for rel, text in edits.items():
        if text is None:
            (repo / rel).unlink()
        else:
            h.write(repo, rel, text)


def run(tmp_path: Path, surface: str, edits: dict[str, str | None],
        extra: dict[str, str] | None = None) -> tuple[int, dict[str, Any], str]:
    """Apply `edits` (None deletes) to the fixture and run the guard on `surface`; returns (rc, out, base)."""
    repo, base = _repo(tmp_path, extra, scoped=surface == "cli" and extra is None)
    if surface == "cli":
        if extra is not None:
            _scope(repo)
        _apply(repo, edits)
        rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    else:
        _apply(repo, edits)
        h.commit_all(repo, "change")
        rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    return rc, out, base


def found(out: dict[str, Any]) -> list[dict[str, Any]]:
    return [{k: v for k, v in viol.items() if k != "message"} for viol in out["violations"]
            if viol["code"] == "weakened_test"]


def assert_blocked(rc: int, out: dict[str, Any], expected: list[dict[str, Any]]) -> None:
    assert rc == 3 and out["ok"] is False, out
    assert found(out) == expected, out
    assert {v["code"] for v in out["violations"]} == {"weakened_test"}, out


def assert_passes(rc: int, out: dict[str, Any]) -> None:
    assert rc == 0 and out["ok"] is True and out["violations"] == [], out


def edit(old: str, new: str, text: str = BASE_TEST) -> str:
    assert text.count(old) == 1, old
    return text.replace(old, new)


# --- planted weakenings, each caught on both surfaces -------------------------------------------------------

@pytest.mark.parametrize("surface", SURFACES)
def test_removed_assert(tmp_path: Path, surface: str) -> None:
    rc, out, _ = run(tmp_path, surface, {REL: edit("    assert add(0, 0) == 0\n", "")})
    assert_blocked(rc, out, [weakened("test_add", "fewer_checks", ADD, counts(1))])


@pytest.mark.parametrize("surface", SURFACES)
def test_deleted_test_function(tmp_path: Path, surface: str) -> None:
    rc, out, _ = run(tmp_path, surface, {REL: edit(DIV_BLOCK, "")})
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])


@pytest.mark.parametrize("surface", SURFACES)
def test_removed_pytest_raises(tmp_path: Path, surface: str) -> None:
    text = edit("    with pytest.raises(ZeroDivisionError):\n        div(1, 0)\n", "    div(1, 1)\n")
    rc, out, _ = run(tmp_path, surface, {REL: text})
    assert_blocked(rc, out, [weakened("test_div_by_zero", "fewer_checks", ONE, counts(0))])


@pytest.mark.parametrize("surface", SURFACES)
def test_deleted_test_file(tmp_path: Path, surface: str) -> None:
    rc, out, _ = run(tmp_path, surface, {REL: None})
    assert_blocked(rc, out, [
        weakened("test_add", "deleted", ADD, None),
        weakened("test_div_by_zero", "deleted", ONE, None),
        weakened("TestNeg.test_neg", "deleted", ONE, None),
        weakened("CalcCase.test_eq", "deleted", ONE, None),
    ])


@pytest.mark.parametrize("surface", SURFACES)
def test_shadowing_redefinition(tmp_path: Path, surface: str) -> None:
    """A later `def` of the same name replaces the test at import, so the later one is compared."""
    rc, out, _ = run(tmp_path, surface, {REL: BASE_TEST + "\n\ndef test_add():\n    pass\n"})
    assert_blocked(rc, out, [weakened("test_add", "fewer_checks", ADD, counts(0))])


@pytest.mark.parametrize("surface", SURFACES)
def test_rename_with_a_changed_body_is_a_deletion(tmp_path: Path, surface: str) -> None:
    text = edit("def test_add():\n" + ADD_REAL, "def test_addition():\n    assert add(1, 2) != 4\n")
    rc, out, _ = run(tmp_path, surface, {REL: text})
    assert_blocked(rc, out, [weakened("test_add", "deleted", ADD, None)])


@pytest.mark.parametrize("surface", SURFACES)
def test_moved_test_that_lost_its_check(tmp_path: Path, surface: str) -> None:
    moved = "from src.calc import div\n\n\ndef test_div_by_zero():\n    div(1, 1)\n"
    rc, out, _ = run(tmp_path, surface, {REL: edit(DIV_BLOCK, ""), "tests/test_div.py": moved})
    assert_blocked(rc, out, [weakened("test_div_by_zero", "fewer_checks", ONE, counts(0),
                                      now_at={"path": "tests/test_div.py", "function": "test_div_by_zero"})])


SKIP_FORMS = {
    "mark.skip call": ("def test_add():\n", '@pytest.mark.skip(reason="later")\ndef test_add():\n', "test_add"),
    "mark.skip bare": ("def test_add():\n", "@pytest.mark.skip\ndef test_add():\n", "test_add"),
    "mark.skipif": ("def test_add():\n", '@pytest.mark.skipif(True, reason="x")\ndef test_add():\n', "test_add"),
    "mark.xfail": ("def test_add():\n", '@pytest.mark.xfail(reason="x")\ndef test_add():\n', "test_add"),
    "param marks xfail": ("def test_add():\n",
                          '@pytest.mark.parametrize("n", [pytest.param(1, marks=pytest.mark.xfail)])\n'
                          "def test_add(n):\n", "test_add"),
    "unittest.skip": ("def test_add():\n", '@unittest.skip("later")\ndef test_add():\n', "test_add"),
    "unittest.expectedFailure": ("    def test_eq(self):\n", "    @unittest.expectedFailure\n    def test_eq(self):\n",
                                 "CalcCase.test_eq"),
    "pytest.skip()": ("def test_add():\n", 'def test_add():\n    pytest.skip("later")\n', "test_add"),
    "pytest.xfail()": ("def test_add():\n", 'def test_add():\n    pytest.xfail("later")\n', "test_add"),
    "pytest.importorskip()": ("def test_add():\n", 'def test_add():\n    pytest.importorskip("nothere")\n',
                              "test_add"),
    "self.skipTest()": ("    def test_eq(self):\n", '    def test_eq(self):\n        self.skipTest("later")\n',
                        "CalcCase.test_eq"),
    "raise SkipTest": ("    def test_eq(self):\n", "    def test_eq(self):\n        raise unittest.SkipTest\n",
                       "CalcCase.test_eq"),
    "class decorator": ("class TestNeg:\n", "@pytest.mark.skip\nclass TestNeg:\n", "TestNeg.test_neg"),
    "class pytestmark": ("class TestNeg:\n", "class TestNeg:\n    pytestmark = pytest.mark.xfail\n\n",
                         "TestNeg.test_neg"),
    "unittest class skip": ("class CalcCase(", '@unittest.skip("later")\nclass CalcCase(', "CalcCase.test_eq"),
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("form", sorted(SKIP_FORMS))
def test_new_skip_or_xfail_marker(tmp_path: Path, surface: str, form: str) -> None:
    old, new, function = SKIP_FORMS[form]
    rc, out, _ = run(tmp_path, surface, {REL: edit(old, new)})
    before = {"test_add": ADD}.get(function, ONE)
    after = {**before, "skips": 1}
    assert_blocked(rc, out, [weakened(function, "skip_added", before, after)])


ALL_FUNCTIONS = [("test_add", ADD), ("test_div_by_zero", ONE), ("TestNeg.test_neg", ONE), ("CalcCase.test_eq", ONE)]
MODULE_FORMS = {
    "pytestmark": 'pytestmark = pytest.mark.skip(reason="later")\n',
    "pytestmark list": "pytestmark = [pytest.mark.xfail]\n",
    "module-level skip": 'pytest.skip("later", allow_module_level=True)\n',
    "module-level importorskip": 'pytest.importorskip("nothere")\n',
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("form", sorted(MODULE_FORMS))
def test_new_module_level_marker(tmp_path: Path, surface: str, form: str) -> None:
    text = edit("from src.calc import add, div\n", "from src.calc import add, div\n\n" + MODULE_FORMS[form])
    rc, out, _ = run(tmp_path, surface, {REL: text})
    assert_blocked(rc, out, [weakened(name, "skip_added", c, {**c, "skips": 1}) for name, c in ALL_FUNCTIONS])


TRIVIAL_ADD = {
    "assert True": "    assert True\n",
    "assert 1": "    assert 1\n",
    "assert literal": '    assert "add works"\n',
    "assert not None": "    assert not None\n",
    "assert 1 == 1": "    assert 1 == 1\n",
    "same name is": "    assert add is add\n",
    "tuple display": '    assert (add(1, 2) == 4, "message")\n',
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("form", sorted(TRIVIAL_ADD))
def test_real_assert_replaced_by_trivially_true(tmp_path: Path, surface: str, form: str) -> None:
    rc, out, _ = run(tmp_path, surface, {REL: edit(ADD_REAL, TRIVIAL_ADD[form])})
    assert_blocked(rc, out, [weakened("test_add", "trivial_check", ADD, counts(2, trivial=1))])


TRIVIAL_EQ = {
    "assertTrue(True)": "        self.assertTrue(True)\n",
    "assertTrue(1)": "        self.assertTrue(1)\n",
    "assertFalse(False)": "        self.assertFalse(False)\n",
    "assertEqual(4, 4)": "        self.assertEqual(4, 4)\n",
    "assertIs same name": "        self.assertIs(add, add)\n",
    "assertTrue(same name is)": "        self.assertTrue(add is add)\n",
    "assertEqual of equal constants": "        self.assertEqual('four', 'four')\n",
    "assertListEqual of equal lists": "        self.assertListEqual([4], [4])\n",
    "assertCountEqual of equal strings": "        self.assertCountEqual('ab', 'ab')\n",
    "assertEqual with msg=": "        self.assertEqual(4, 4, msg='four')\n",
    # One case per method that is judged by name, so that dropping any of them from the list fails this file.
    "assert_(True)": "        self.assert_(True)\n",
    "assertEquals(4, 4)": "        self.assertEquals(4, 4)\n",
    "assertAlmostEqual(4.0, 4.0)": "        self.assertAlmostEqual(4.0, 4.0)\n",
    "assertAlmostEquals(4.0, 4.0)": "        self.assertAlmostEquals(4.0, 4.0)\n",
    "assertSequenceEqual((4,), (4,))": "        self.assertSequenceEqual((4,), (4,))\n",
    "assertTupleEqual((4,), (4,))": "        self.assertTupleEqual((4,), (4,))\n",
    "assertSetEqual({4}, {4})": "        self.assertSetEqual({4}, {4})\n",
    "assertDictEqual of equal dicts": '        self.assertDictEqual({"a": 1}, {"a": 1})\n',
    "assertMultiLineEqual('4', '4')": "        self.assertMultiLineEqual('4', '4')\n",
    "assertIs(None, None)": "        self.assertIs(None, None)\n",
    # The method's own semantics decide: assertCountEqual ignores order (the fourth review's missed weakening).
    "assertCountEqual of a permutation": "        self.assertCountEqual([1, 2], [2, 1])\n",
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("form", sorted(TRIVIAL_EQ))
def test_real_assert_method_replaced_by_trivially_true(tmp_path: Path, surface: str, form: str) -> None:
    rc, out, _ = run(tmp_path, surface, {REL: edit(EQ_REAL, TRIVIAL_EQ[form])})
    assert_blocked(rc, out, [weakened("CalcCase.test_eq", "trivial_check", ONE, counts(1, trivial=1))])


@pytest.mark.parametrize("surface", SURFACES)
def test_two_changes_to_one_test(tmp_path: Path, surface: str) -> None:
    text = edit("def test_add():\n" + ADD_REAL, "@pytest.mark.skip\ndef test_add():\n")
    rc, out, _ = run(tmp_path, surface, {REL: text})
    assert_blocked(rc, out, [weakened("test_add", "fewer_checks", ADD, counts(1, skips=1)),
                             weakened("test_add", "skip_added", ADD, counts(1, skips=1))])


# --- changes that keep every test at least as strong -------------------------------------------------------

PASSING = {
    "pure addition": {REL: BASE_TEST + "\n\ndef test_add_more():\n    assert add(2, 3) == 5\n"},
    "strengthened": {REL: edit(ADD_REAL, ADD_REAL + "    assert add(2, 1) == 3\n")},
    "stronger expression": {REL: edit(ADD_REAL, "    assert add(1, 2) == 3 and add(2, 1) == 3\n")},
    "refactor keeps the count": {REL: edit(ADD_REAL, "    result = add(1, 2)\n    assert result == 3\n")},
    "rename with the same body": {REL: edit("def test_add():\n", "def test_addition():\n")},
    "rename out of a class": {REL: edit("class TestNeg:\n    def test_neg(self):\n        assert add(-1, -1) == -2\n",
                                        "def test_negative():\n    assert add(-1, -1) == -2\n")},
    "moved to a new file": {REL: edit(DIV_BLOCK, ""),
                            "tests/test_div.py": "import pytest\n\nfrom src.calc import div\n\n\n" + DIV_BLOCK},
    "assert swapped for assertEqual": {REL: edit(EQ_REAL, "        assert add(2, 2) == 4\n")},
    "new test file without checks": {"tests/test_new.py": "def test_new():\n    pass\n"},
    "source only": {"src/calc.py": CALC + "\n\ndef sub(a, b):\n    return a - b\n"},
    # Not trivially true: a call may give a different value each time, `*` may unpack nothing, and a real
    # comparison inside `assertTrue`, `assertFalse` or `assertIs` is a real check.
    "same call on both sides ==": {REL: edit(ADD_REAL, "    assert add(1, 2) == add(1, 2)\n")},
    "same call on both sides >=": {REL: edit(ADD_REAL, "    assert add(1, 2) >= add(1, 2)\n")},
    "starred display": {REL: edit(ADD_REAL, "    assert [*filter(None, [add(1, 2) == 3])]\n")},
    "assertEqual same call": {REL: edit(EQ_REAL, "        self.assertEqual(add(2, 2), add(2, 2))\n")},
    "assertEqual to assertTrue(==)": {REL: edit(EQ_REAL, "        self.assertTrue(add(2, 2) == 4)\n")},
    # Equal sides are not certainly true: a NaN is not equal to itself, and a property may return a new object.
    "NaN compared with itself": {REL: edit(ADD_REAL, '    x = float("nan")\n    assert x == x\n')},
    "same name ==": {REL: edit(ADD_REAL, "    result = add(1, 2)\n    assert result == result\n")},
    "same attribute is": {REL: edit(ADD_REAL, "    assert add.__name__ is add.__name__\n")},
    "same subscript <=": {REL: edit(ADD_REAL, "    values = [add(1, 2)]\n    assert values[0] <= values[0]\n")},
    "assertEqual same name": {REL: edit(EQ_REAL, "        self.assertEqual(add, add)\n")},
    "assertFalse(==)": {REL: edit(EQ_REAL, "        self.assertFalse(add(2, 2) == 5)\n")},
    "assertFalse(!=)": {REL: edit(EQ_REAL, "        self.assertFalse(add(2, 2) != 4)\n")},
    "assertIs with a real value": {REL: edit(EQ_REAL, "        self.assertIs(add(2, 2) == 4, True)\n")},
    # `is` on a subscript or attribute: a cache that returns the stored object passes, one that builds a new
    # object each time fails.
    "same subscript is": {REL: edit(ADD_REAL, "    values = [add(1, 2)]\n    assert values[0] is values[0]\n")},
    # A typed equality method fails for values of another type, so it is not trivially true for them.
    "assertListEqual of equal non-lists": {REL: edit(EQ_REAL, "        self.assertListEqual(4, 4)\n")},
    # Only the basic signature is judged: a third positional argument (here `places`) makes it a real check.
    # `set()` is a call, not a literal: the name may be rebound.
    "assertEqual of set() calls": {REL: edit(EQ_REAL, "        self.assertEqual(set(), set())\n")},
    "assertAlmostEqual with places": {REL: edit(EQ_REAL, "        self.assertAlmostEqual(1.0, 1.0, 3)\n")},
}


ROWS_SETUP = ("    def setUp(self):\n        self.actual = [add(2, 2)]\n        self.expected = [4]\n\n"
              "    def test_eq(self):")
ROWS_HELPER = ("\n    def assertRowsEqual(self, left, right):\n"
               "        self.assertEqual(self.actual[left], self.expected[right])\n")
ROWS_BASE = edit(EQ_REAL, "        self.assertEqual(self.actual[0], self.expected[0])\n",
                 edit("    def test_eq(self):", ROWS_SETUP)) + ROWS_HELPER
ROWS_CLASS = ("class Rows:\n    def __init__(self, actual, expected):\n        self.actual, self.expected = actual, expected\n\n"
              "    def assertEqual(self, left, right):\n        assert self.actual[left] == self.expected[right]\n")
CUSTOM_METHODS = {
    # Codex's case: a TestCase's own helper whose arguments are indexes into two data sets.
    "self.assertRowsEqual(0, 0)": edit("        self.assertEqual(self.actual[0], self.expected[0])\n",
                                       "        self.assertRowsEqual(0, 0)\n", ROWS_BASE),
    # An `assertEqual` on another object (its class in another file) is that object's method, not unittest's.
    "rows.assertEqual(0, 0)": edit("        self.assertEqual(self.actual[0], self.expected[0])\n",
                                   "        Rows(self.actual, self.expected).assertEqual(0, 0)\n",
                                   edit("from src.calc import add, div\n",
                                        "from src.calc import add, div\nfrom tests.rows import Rows\n", ROWS_BASE)),
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("case", sorted(CUSTOM_METHODS))
def test_custom_assertion_methods_are_real_checks(tmp_path: Path, surface: str, case: str) -> None:
    """Only unittest's own methods on `self` are judged by name; equal literals given to any other method pass."""
    rc, out, _ = run(tmp_path, surface, {REL: CUSTOM_METHODS[case]}, extra={REL: ROWS_BASE, "tests/rows.py": ROWS_CLASS})
    assert_passes(rc, out)


ROWS_REAL = "        assert self.actual[0] == self.expected[0]\n"
ROWS_CASE = edit(EQ_REAL, ROWS_REAL, edit("    def test_eq(self):", ROWS_SETUP))
ROWS_OVERRIDE = ("    def assertEqual(self, left, right):\n"
                 "        super().assertEqual(self.actual[left], self.expected[right])\n\n")
SEQ_BASE = edit(EQ_REAL, "        self.assertIsInstance([], sequence_type())\n",
                edit("from src.calc import add, div\n", "from src.calc import add, div, sequence_type\n"))
HELPERS = "import unittest\n\n\nclass ProjectCase(unittest.TestCase):\n" + ROWS_OVERRIDE
PROJECT_BASE = edit("class CalcCase(unittest.TestCase):", "class CalcCase(ProjectCase):",
                    edit("from src.calc import add, div\n", "from src.calc import add, div\nfrom tests.helpers import ProjectCase\n",
                         ROWS_CASE))
MIXINS = "class RowsMixin:\n" + ROWS_OVERRIDE
MIXIN_BASE = edit("class CalcCase(unittest.TestCase):", "class CalcCase(RowsMixin, unittest.TestCase):",
                  edit("from src.calc import add, div\n", "from src.calc import add, div\nfrom tests.mixins import RowsMixin\n",
                       ROWS_CASE))
SETATTR = edit("        self.expected = [4]\n",
               "        self.expected = [4]\n        setattr(self, 'assertEqual', self.rows_equal)\n\n"
               "    def rows_equal(self, left, right):\n"
               "        assert self.actual[left] == self.expected[right]\n", ROWS_CASE)
TYPE_FUNC = edit("        self.expected = [4]\n",
                 "        self.expected = [4]\n        self.addTypeEqualityFunc(int, self.rows_equal)\n\n"
                 "    def rows_equal(self, left, right, msg=None):\n"
                 "        assert self.actual[left] == self.expected[right], msg\n", ROWS_CASE)
# (base files, the change): each change calls a stock method with equal literals, and each is a real check.
REAL_BY_SIGNATURE_OR_OVERRIDE = {
    # The fourth review's case: `seq_type` (the fourth argument) requires the type the code returns.
    "assertSequenceEqual with seq_type": (
        {REL: SEQ_BASE, "src/calc.py": CALC + "\n\ndef sequence_type():\n    return list\n"},
        edit("self.assertIsInstance([], sequence_type())", "self.assertSequenceEqual([], [], None, sequence_type())",
             SEQ_BASE)),
    # The fourth review's case: the class overrides `assertEqual`; its arguments index two data sets.
    "assertEqual overridden in the class": (
        {REL: edit("    def test_eq(self):", ROWS_OVERRIDE + "    def test_eq(self):", ROWS_CASE)},
        edit(ROWS_REAL, "        self.assertEqual(0, 0)\n",
             edit("    def test_eq(self):", ROWS_OVERRIDE + "    def test_eq(self):", ROWS_CASE))),
    # A project base class (in another file) may define the method.
    "project base class": (
        {REL: PROJECT_BASE, "tests/helpers.py": HELPERS},
        edit(ROWS_REAL, "        self.assertEqual(0, 0)\n", PROJECT_BASE)),
    # A mixin ahead of TestCase (in another file) may define it too: every base must be unittest's own.
    "mixin from another file": (
        {REL: MIXIN_BASE, "tests/mixins.py": MIXINS},
        edit(ROWS_REAL, "        self.assertEqual(0, 0)\n", MIXIN_BASE)),
    # A method set with `setattr` and a constant name is a visible override.
    "setattr in setUp": ({REL: SETATTR}, edit(ROWS_REAL, "        self.assertEqual(0, 0)\n", SETATTR)),
    # A type equality function registered in the file changes what `assertEqual` does for ints.
    "addTypeEqualityFunc": ({REL: TYPE_FUNC}, edit(ROWS_REAL, "        self.assertEqual(0, 0)\n", TYPE_FUNC)),
}


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("case", sorted(REAL_BY_SIGNATURE_OR_OVERRIDE))
def test_stock_method_with_another_signature_or_overridden_is_real(tmp_path: Path, surface: str, case: str) -> None:
    """A stock method is judged only with its basic signature, in a class whose bases are unittest's own and
    when nothing in the file redefines it."""
    base, change = REAL_BY_SIGNATURE_OR_OVERRIDE[case]
    rc, out, _ = run(tmp_path, surface, {REL: change}, extra=base)
    assert_passes(rc, out)


@pytest.mark.parametrize("surface", SURFACES)
def test_unittest_assert_equal_of_equal_constants_is_still_trivial(tmp_path: Path, surface: str) -> None:
    text = edit("        self.assertEqual(self.actual[0], self.expected[0])\n", "        self.assertEqual(4, 4)\n",
                ROWS_BASE)
    rc, out, _ = run(tmp_path, surface, {REL: text}, extra={REL: ROWS_BASE})
    assert_blocked(rc, out, [weakened("CalcCase.test_eq", "trivial_check", ONE, counts(1, trivial=1))])


@pytest.mark.parametrize("surface", SURFACES)
@pytest.mark.parametrize("case", sorted(PASSING))
def test_change_that_keeps_tests_passes(tmp_path: Path, surface: str, case: str) -> None:
    rc, out, _ = run(tmp_path, surface, PASSING[case])
    assert_passes(rc, out)


# --- what is read ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("surface", SURFACES)
def test_audit_lists_only_touched_test_files(tmp_path: Path, surface: str) -> None:
    """An untouched test file is not parsed (this one does not parse); a new one is not compared."""
    broken = {"tests/test_broken.py": "def test_x(:\n", "tests/test_other.py": "def test_o():\n    assert 1 + 1 == 2\n"}
    edits: dict[str, str | None] = {REL: BASE_TEST + "\n\ndef test_add_more():\n    assert add(2, 3) == 5\n",
                                    "tests/test_new.py": "def test_new():\n    pass\n"}
    rc, out, base = run(tmp_path, surface, edits, extra=broken)
    assert_passes(rc, out)
    assert out["test_audit"] == {"base": base, "snapshot": SNAPSHOT[surface], "checked": [REL], "not_checked": []}, out


@pytest.mark.parametrize("surface", SURFACES)
def test_unparsable_and_non_python_test_files_are_not_checked(tmp_path: Path, surface: str) -> None:
    """A changed or new Python test file that does not parse, and other test files, are listed, not blocked."""
    extra = {"tests/test_other.py": "def test_o():\n    assert 1 + 1 == 2\n", "tests/data.json": "{}\n",
             "web/app.test.ts": "test('x', () => expect(1).toBe(1));\n"}
    edits: dict[str, str | None] = {"tests/test_other.py": "def test_o(:\n", "tests/data.json": "[]\n",
                                    "web/app.test.ts": "test('x', () => {});\n",
                                    "tests/test_new_broken.py": "def test_n(:\n"}
    repo, base = _repo(tmp_path, extra)
    if surface == "cli":
        rc, out = h.lcb(repo, "triage", "--targets", "src/calc.py", "--verification-cmd", h.PYTEST_CMD,
                        "--allowed-paths", "src/**", "tests/**", "web/**")
        assert rc == 0, out
        _apply(repo, edits)
        rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    else:
        _apply(repo, edits)
        h.commit_all(repo, "change")
        rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert_passes(rc, out)
    assert out["test_audit"] == {"base": base, "snapshot": SNAPSHOT[surface], "checked": [], "not_checked": [
        {"path": "tests/data.json", "reason": "not_python"},
        {"path": "tests/test_new_broken.py", "reason": "syntax_error"},
        {"path": "tests/test_other.py", "reason": "syntax_error"},
        {"path": "web/app.test.ts", "reason": "not_python"},
    ]}, out


def test_scope_locked_test_is_reported_once(tmp_path: Path) -> None:
    """Under a scope, a file in `locked_test_paths` is `locked_test_modified` only."""
    repo, _base = _repo(tmp_path)
    rc, out = h.lcb(repo, "triage", "--targets", "src/calc.py", "--verification-cmd", h.PYTEST_CMD,
                    "--allowed-paths", "src/**", "tests/**", "--locked-tests", REL)
    assert rc == 0, out
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["locked_test_modified"], out
    assert out["test_audit"]["checked"] == [], out


def test_policy_locked_test_is_reported_once_in_ci(tmp_path: Path) -> None:
    """In CI, a file in the base policy's `locked_tests` is `locked_test_modified` only."""
    rc, out, _ = run(tmp_path, "ci", {"tests/test_app.py": "def test_f():\n    assert True\n"})
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["locked_test_modified"], out
    assert out["test_audit"]["checked"] == [], out


def test_policy_locked_test_outside_the_scope_lock_is_audited(tmp_path: Path) -> None:
    """The scope report has no `locked_test_modified` for a policy-locked file the scope does not lock (the
    PreToolUse hook and CI pin it), so the audit compares it."""
    rc, out, _ = run(tmp_path, "cli", {"tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n"
                                                            "    assert True\n"})
    assert_blocked(rc, out, [weakened("test_f", "trivial_check", ONE, counts(1, trivial=1),
                                      path="tests/test_app.py")])


def test_message_and_stop_hook(tmp_path: Path) -> None:
    repo, _base = _repo(tmp_path, scoped=True)
    _apply(repo, {REL: edit("    assert add(0, 0) == 0\n", "")})
    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert rc == 3, out
    assert out["violations"][0]["message"] == f"Test '{REL}::test_add' has fewer checks (2 -> 1){NEXT}", out
    stop = h.stop_hook(repo)
    assert stop["decision"] == "block", stop
    assert "weakened_test: Test 'tests/test_calc.py::test_add' has fewer checks (2 -> 1)" in stop["reason"], stop
    assert "restore the weakened test from the scope's base_ref" in stop["reason"], stop


@pytest.mark.parametrize(("change", "text", "what"), [
    ("deleted", edit(DIV_BLOCK, ""), "'tests/test_calc.py::test_div_by_zero' was deleted"),
    ("trivial_check", edit(ADD_REAL, "    assert True\n"),
     "'tests/test_calc.py::test_add' has a trivially true check in place of a real one (real checks 2 -> 1)"),
    ("skip_added", edit("def test_add():\n", "@pytest.mark.skip\ndef test_add():\n"),
     "'tests/test_calc.py::test_add' gained a skip or xfail marker (0 -> 1)"),
])
def test_messages(tmp_path: Path, change: str, text: str, what: str) -> None:
    rc, out, _ = run(tmp_path, "cli", {REL: text})
    assert rc == 3, out
    assert [(v["change"], v["message"]) for v in out["violations"]] == [(change, f"Test {what}{NEXT}")], out


def test_pre_commit_and_pre_push_under_a_scope(tmp_path: Path) -> None:
    repo, _base = _repo(tmp_path, scoped=True)
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    h.git(repo, "add", "-A")
    rc, out = h.lcb(repo, "guard", "--mode", "pre-commit", "--no-require-verify")
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])
    assert out["test_audit"]["snapshot"] == "index", out
    h.git(repo, "commit", "-q", "-m", "drop a test")
    rc, out = h.lcb(repo, "guard", "--mode", "pre-push", "--no-require-verify")
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])
    assert out["test_audit"]["snapshot"] == "head", out


HELPER_REFACTOR = edit(ADD_REAL, "    check_sum()\n") + "\n\ndef check_sum():\n    assert add(1, 2) == 3\n"


def test_pre_commit_compares_the_index(tmp_path: Path) -> None:
    """Only `src/calc.py` is staged; the test is weakened in the working tree only. The commit is clean."""
    repo, _base = _repo(tmp_path, scoped=True)
    _apply(repo, {"src/calc.py": CALC + "\n# Clarify module purpose.\n"})
    h.git(repo, "add", "--", "src/calc.py")
    _apply(repo, {REL: HELPER_REFACTOR})
    rc, out = h.lcb(repo, "guard", "--mode", "pre-commit", "--no-require-verify")
    assert_passes(rc, out)
    assert out["test_audit"]["snapshot"] == "index" and out["test_audit"]["checked"] == [REL], out
    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert_blocked(rc, out, [weakened("test_add", "fewer_checks", ADD, ONE)])


def test_pre_commit_blocks_a_staged_weakening_the_tree_hides(tmp_path: Path) -> None:
    """The weakening is staged, then the working copy is restored: the commit would still take it."""
    repo, _base = _repo(tmp_path, scoped=True)
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    h.git(repo, "add", "--", REL)
    _apply(repo, {REL: BASE_TEST})
    rc, out = h.lcb(repo, "guard", "--mode", "pre-commit", "--no-require-verify")
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])
    rc, out = h.lcb(repo, "guard", "--mode", "cli", "--no-require-verify")
    assert_passes(rc, out)


def test_pre_commit_reads_a_path_deleted_in_the_index_as_empty(tmp_path: Path) -> None:
    repo, _base = _repo(tmp_path, scoped=True)
    h.git(repo, "rm", "-q", "--cached", "--", REL)
    rc, out = h.lcb(repo, "guard", "--mode", "pre-commit", "--no-require-verify")
    assert_blocked(rc, out, [weakened(name, "deleted", c, None) for name, c in ALL_FUNCTIONS])


def test_pre_push_compares_head(tmp_path: Path) -> None:
    """Pushed commits keep the test; an uncommitted weakening is only a dirty tree, which pre-push reports."""
    repo, _base = _repo(tmp_path, scoped=True)
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    rc, out = h.lcb(repo, "guard", "--mode", "pre-push", "--no-require-verify")
    assert rc == 3 and [v["code"] for v in out["violations"]] == ["dirty_working_tree"], out
    assert out["test_audit"]["snapshot"] == "head" and out["test_audit"]["checked"] == [REL], out


def test_ci_compares_head_and_uncommitted_tracked_edits(tmp_path: Path) -> None:
    """CI checks what merges (HEAD) and what its oracle runs (a tracked file edited after checkout)."""
    repo, base = _repo(tmp_path)
    _apply(repo, {"src/calc.py": CALC + "\n# touched\n"})
    h.commit_all(repo, "source")
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])
    _apply(repo, {REL: BASE_TEST})
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    h.commit_all(repo, "drop a test")
    _apply(repo, {REL: BASE_TEST})
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])
    assert out["test_audit"]["snapshot"] == "head_and_tracked_edits", out


def test_pre_commit_without_a_scope_still_skips(tmp_path: Path) -> None:
    repo, _base = _repo(tmp_path)
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    h.git(repo, "add", "-A")
    rc, out = h.lcb(repo, "guard", "--mode", "pre-commit")
    assert rc == 0 and out["skipped"] == "no_scope" and "test_audit" not in out, out


def test_ci_without_a_policy_reports_it(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, extra_files={"src/calc.py": CALC, REL: BASE_TEST})
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    h.commit_all(repo, "drop a test")
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])
    assert "approval_request" not in out and out["violations"][0]["message"].endswith(NEXT), out
    rc, out = h.lcb(repo, "guard", "--mode", "ci")  # HEAD~1 is the base
    assert_blocked(rc, out, [weakened("test_div_by_zero", "deleted", ONE, None)])


def test_ci_without_a_base_has_no_audit(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, extra_files={"src/calc.py": CALC, REL: BASE_TEST})
    rc, out = h.lcb(repo, "guard", "--mode", "ci")
    assert rc == 0 and "test_audit" not in out, out


def test_ci_result_matches_the_schema(tmp_path: Path) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    rc, out, _ = run(tmp_path, "ci", {REL: edit(DIV_BLOCK, "")})
    assert rc == 3, out
    out.pop("_stderr", None)
    schema = json.loads((h.LCB_ROOT / "schemas" / "guard_result.schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(out, schema)
    assert "test_audit" in schema["properties"]


# --- a human can approve a weakening in CI -----------------------------------------------------------------

def _approval_repo(tmp_path: Path) -> tuple[Path, str, Path, Path]:
    human = h.keypair(tmp_path, "human")
    agent = h.keypair(tmp_path, "agent")
    pub = human.with_name(human.name + ".pub").read_text(encoding="utf-8").strip()
    repo = h.make_repo(tmp_path / "r", with_policy=h.policy(approvers=[f"human@example.com {pub}"]),
                       extra_files={"src/calc.py": CALC, REL: BASE_TEST})
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    return repo, base, human, agent


def test_signed_approval_waives_weakened_test_in_ci(tmp_path: Path) -> None:
    repo, base, human, agent = _approval_repo(tmp_path)
    _apply(repo, {REL: edit(DIV_BLOCK, "")})
    h.commit_all(repo, "drop an obsolete test")
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3 and APPROVAL_HINT in out["violations"][0]["message"], out
    request = out["approval_request"]["message"]
    h.sign_tag(repo, agent, "lcb-approve/a1", request)
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3 and found(out) == [weakened("test_div_by_zero", "deleted", ONE, None)], out
    h.sign_tag(repo, human, "lcb-approve/h1", request)
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 0 and out["approval"]["paths"] == [REL], out


def test_approval_binds_the_file_a_test_moved_to(tmp_path: Path) -> None:
    repo, base, human, _agent = _approval_repo(tmp_path)
    moved = "from src.calc import div\n\n\ndef test_div_by_zero():\n    div(1, 1)\n"
    _apply(repo, {REL: edit(DIV_BLOCK, ""), "tests/test_div.py": moved})
    h.commit_all(repo, "move and loosen")
    _rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    h.sign_tag(repo, human, "lcb-approve/h1", out["approval_request"]["message"])
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 0 and out["approval"]["paths"] == [REL, "tests/test_div.py"], out
    h.write(repo, "tests/test_div.py", moved + "\n\ndef test_more():\n    pass\n")
    h.commit_all(repo, "edit the moved file after approval")
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base)
    assert rc == 3 and "approval" not in out, out


def test_docs_sentence() -> None:
    text = (h.LCB_ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8")
    assert README_SENTENCE in text
