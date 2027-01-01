"""Adversarial edges of `lcb.py prove-test` (`scripts/lib/prove_test.py`, P11.U3): do the named test files
already pass on the old code?

Forged JUnit attribution, a conftest that rewrites the exit status, every kind of base failure, fake unittest
summaries, unittest targets that never credit the named file, base runs that crash, probe-disabling commands, a
stale tracked `.pyc`, `--test` paths that leave the working tree, runners taken from the repository or snapshot
and `.lcb/` on the base. Each test pins the exit code and the exact `code` (refusals) or `reason` (receipts);
none pins prose.
"""

from __future__ import annotations

import json
import os
import py_compile
import shutil
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import LCB_ENTRYPOINT, git_run, init_git_repo
from lib.git_ops import EXIT_MISSING_BINARY, LcbError

PY = sys.executable
BUGGY = "def add(a, b):\n    return a - b\n"
FIXED = "def add(a, b):\n    return a + b\n"
# unittest-style, so both runners collect it.
OLD_TEST = (
    "import unittest\n\nfrom calc import add\n\n\nclass Old(unittest.TestCase):\n"
    "    def test_zero(self):\n        self.assertEqual(add(0, 0), 0)\n"
)
REGRESSION = "from calc import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
UNIT_REGRESSION = (
    "import unittest\n\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
    "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n"
)
PYTEST = [PY, "-m", "pytest", "-q"]
UNITTEST = [PY, "-m", "unittest"]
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


def _repo(tmp_path: Path, extra: dict[str, str] | None = None) -> Path:
    """Base commit: buggy `calc.py` and a passing `tests/test_old.py` (plus `extra`)."""
    return init_git_repo(tmp_path / "repo", files={"calc.py": BUGGY, "tests/test_old.py": OLD_TEST, **(extra or {})})


def _write(repo: Path, rel: str, text: str) -> Path:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _commit(repo: Path, message: str) -> None:
    git_run(repo, "add", "-A")
    git_run(repo, "commit", "-q", "-m", message)


def _prove(repo: Path, tmp_path: Path, tests: list[str], cmd: list[str], *extra: str,
           env: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    """Run `prove-test` with a private TMPDIR that must be empty again afterwards."""
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    run_env = _env(tmp_path, TMPDIR=str(tmpdir), **(env or {}))
    args = ["--repo", str(repo), "prove-test", *[a for t in tests for a in ("--test", t)], *extra, "--", *cmd]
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


def _unproven(repo: Path, tmp_path: Path, tests: list[str], cmd: list[str], reason: str, *extra: str,
              env: dict[str, str] | None = None) -> dict[str, Any]:
    """`base_passed` is a refusal; `test_not_executed` is a note with exit 0. Return the base run."""
    code, out = _prove(repo, tmp_path, tests, cmd, *extra, env=env)
    receipt = _receipt(repo, out)
    refused = reason == "base_passed"
    assert (code, out["ok"], receipt["verdict"], receipt["reason"]) == (
        3 if refused else 0, not refused, "UNPROVEN", reason), receipt
    base = receipt["base"]
    assert (base["failures"], base["errors"], base["failed_tests"]) == (0, 0, []), base
    assert (base["tests_executed"] > 0) is refused, base
    return base


def _proven(repo: Path, tmp_path: Path, tests: list[str], cmd: list[str], *,
            env: dict[str, str] | None = None) -> dict[str, Any]:
    code, out = _prove(repo, tmp_path, tests, cmd, env=env)
    receipt = _receipt(repo, out)
    assert (code, out["ok"], receipt["verdict"], receipt["reason"]) == (0, True, "PROVEN", None), receipt
    return receipt


def _counts(base: dict[str, Any]) -> tuple[int, int, int]:
    return base["tests_executed"], base["failures"], base["errors"]


def _refused(repo: Path, tmp_path: Path, tests: list[str], cmd: list[str], rc: int, code: str, *extra: str,
             env: dict[str, str] | None = None) -> None:
    got, out = _prove(repo, tmp_path, tests, cmd, *extra, env=env)
    assert (got, out.get("ok"), out.get("code")) == (rc, False, code), out
    assert not (repo / ".lcb" / "prove_receipt.json").is_file()


# --- pytest: forged attribution and exit status -----------------------------------------------------------


def test_junit_record_xml_attribute_cannot_move_a_failure_into_the_named_file(tmp_path: Path) -> None:
    """A failing test elsewhere rewrites its JUnit `file`/`classname` to the named file; the probe attributes
    it by node id, so the named file still passes on the base."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, "def test_add():\n    assert True\n")
    _write(repo, "tests/test_other.py",
           "from calc import add\n\n\ndef test_add(record_xml_attribute):\n"
           f"    record_xml_attribute('file', {TEST!r})\n"
           "    record_xml_attribute('classname', 'tests.test_add')\n"
           "    assert add(1, 2) == 3\n")
    base = _unproven(repo, tmp_path, [TEST], [*PYTEST, TEST, "tests/test_other.py"], "base_passed")
    assert (base["exit_code"], base["tests_executed"]) == (1, 1)


def test_junit_record_xml_attribute_cannot_move_a_failure_out_of_the_named_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST,
           "from calc import add\n\n\ndef test_add(record_xml_attribute):\n"
           "    record_xml_attribute('file', 'tests/test_old.py')\n"
           "    record_xml_attribute('classname', 'tests.test_old')\n"
           "    record_xml_attribute('name', 'test_zero')\n"
           "    assert add(1, 2) == 3\n")
    base = _proven(repo, tmp_path, [TEST], [*PYTEST, TEST, "tests/test_old.py"])["base"]
    assert _counts(base) == (1, 1, 0) and base["failed_tests"] == [f"{TEST}::test_add"]


def test_conftest_forcing_exit_0_does_not_hide_a_failing_base(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, "tests/conftest.py", "def pytest_sessionfinish(session, exitstatus):\n    session.exitstatus = 0\n")
    _write(repo, TEST, REGRESSION)
    base = _proven(repo, tmp_path, [TEST], [*PYTEST, TEST])["base"]
    assert base["exit_code"] == 0 and _counts(base) == (1, 1, 0)


# --- pytest: any failure of a named file on the base is the answer ----------------------------------------

_MUL = "def test_mul():\n    {body}\n    assert mul(2, 3) == 6\n"
# case -> (base calc.py, test file, (executed, failures, errors), the one failed node id)
BASE_FAILURES = {
    "assertion": (BUGGY, REGRESSION, (1, 1, 0), f"{TEST}::test_add"),
    "raised_exception": (
        "def add(a, b):\n    raise RuntimeError('old code')\n", REGRESSION, (1, 1, 0), f"{TEST}::test_add"),
    # Only a fixture fails: an error in setup or teardown.
    "setup": (
        BUGGY, "import pytest\n\nfrom calc import add\n\n\n@pytest.fixture\ndef total():\n"
        "    assert add(1, 2) == 3\n    return 3\n\n\ndef test_add(total):\n    assert total == 3\n",
        (0, 0, 1), f"{TEST}::test_add"),
    "teardown": (
        BUGGY, "import pytest\n\nfrom calc import add\n\n\n@pytest.fixture\ndef total():\n    yield\n"
        "    assert add(1, 2) == 3\n\n\ndef test_add(total):\n    pass\n",
        (1, 0, 1), f"{TEST}::test_add"),
    # The named file cannot be collected: a collection error belongs to its file.
    "import_error_on_collection": (
        BUGGY, "from calc import mul\n\n\n" + _MUL.format(body="pass"), (0, 0, 1), TEST),
    "syntax_error_on_collection": ("def add(a, b):\nreturn a - b\n", REGRESSION, (0, 0, 1), TEST),
    # The same errors inside the test.
    "import_error_in_call": (BUGGY, _MUL.format(body="from calc import mul"), (1, 1, 0), f"{TEST}::test_mul"),
    "syntax_error_in_call": (
        "def add(a, b) return a - b\n", _MUL.format(body="from calc import mul"), (1, 1, 0), f"{TEST}::test_mul"),
    # A strict xfail that passes on the base is a failure pytest reports without an exception.
    "strict_xpass": (
        BUGGY, "import calc\nimport pytest\n\n\n@pytest.mark.xfail(not hasattr(calc, 'mul'), reason='-', strict=True)\n"
        "def test_add():\n    assert calc.add(0, 0) == 0\n", (1, 1, 0), f"{TEST}::test_add"),
}


@pytest.mark.parametrize("case", sorted(BASE_FAILURES))
def test_any_base_failure_of_the_named_file_is_proven(tmp_path: Path, case: str) -> None:
    base_calc, source, counts, failed = BASE_FAILURES[case]
    repo = _repo(tmp_path)
    if base_calc != BUGGY:
        _write(repo, "calc.py", base_calc)
        _commit(repo, "base calc")
    _write(repo, "calc.py", FIXED + "\n\ndef mul(a, b):\n    return a * b\n")
    _write(repo, TEST, source)
    base = _proven(repo, tmp_path, [TEST], [*PYTEST, TEST])["base"]
    assert _counts(base) == counts and base["failed_tests"] == [failed], base


@pytest.mark.parametrize("case", ["assertion", "import_error_on_collection"])
def test_base_failures_reach_the_receipt_under_xdist(tmp_path: Path, case: str) -> None:
    """A pytest-xdist worker's reports reach the probe in the controller."""
    pytest.importorskip("xdist")
    _calc, source, counts, failed = BASE_FAILURES[case]
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED + "\n\ndef mul(a, b):\n    return a * b\n")
    _write(repo, TEST, source)
    base = _proven(repo, tmp_path, [TEST], [*PYTEST, "-n", "2", TEST])["base"]
    assert _counts(base) == counts and base["failed_tests"] == [failed], base


def test_a_base_doctest_failure_belongs_to_its_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, '"""\n>>> from calc import add\n>>> add(1, 2)\n3\n"""\n')
    base = _proven(repo, tmp_path, [TEST], [*PYTEST, "--doctest-modules", TEST])["base"]
    assert _counts(base) == (1, 1, 0) and base["failed_tests"][0].startswith(f"{TEST}::"), base


def test_a_collection_error_in_another_file_does_not_matter(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED + "\n\ndef mul(a, b):\n    return a * b\n")
    _write(repo, TEST, "def test_add():\n    assert True\n")
    _write(repo, "tests/test_other.py", "from calc import mul\n")
    base = _unproven(repo, tmp_path, [TEST],
                     [*PYTEST, "--continue-on-collection-errors", TEST, "tests/test_other.py"], "base_passed")
    assert base["exit_code"] == 1


def test_a_base_run_that_dies_before_its_report_is_not_executed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, "import os\n\nfrom calc import add\n\n\ndef test_add():\n    if add(1, 2) != 3:\n"
                       "        os._exit(1)\n")
    base = _unproven(repo, tmp_path, [TEST], [*PYTEST, TEST], "test_not_executed")
    assert base["exit_code"] == 1 and "probe" in base["report_error"]


@pytest.mark.parametrize("data", [
    "", "[]", '{"nonce": "other", "ran": [], "failures": [], "errors": []}', '{"nonce": "n", "ran": []}',
    '{"nonce": "n", "ran": [], "failures": null, "errors": []}', '{"nonce": "n", "ran": [1], "failures": [], "errors": []}',
])
def test_probe_output_that_cannot_be_read_counts_as_nothing(tmp_path: Path, data: str) -> None:
    from lib.prove_test import _pytest_result

    probe = tmp_path / "probe.json"
    probe.write_text(data, encoding="utf-8")
    result: dict[str, Any] = {"tests_executed": 0}
    _pytest_result(result, probe, "n", [TEST])
    assert result["tests_executed"] == 0 and "probe" in result.pop("report_error")
    assert list(result) == ["tests_executed"]


@pytest.mark.parametrize(
    "cmd",
    [
        pytest.param([*PYTEST, "-p", "no:junitxml", TEST], id="no_junitxml"),
        pytest.param([PY, "-I", "-m", "pytest", "-q", TEST], id="python_isolated"),
    ],
)
def test_commands_that_disable_the_report_or_the_probe_are_not_executed(tmp_path: Path, cmd: list[str]) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    base = _unproven(repo, tmp_path, [TEST], cmd, "test_not_executed")
    assert base["exit_code"] != 0 and base["report_error"]


# --- unittest: summary lines ------------------------------------------------------------------------------


def test_unittest_fake_summary_on_stderr_is_not_executed(tmp_path: Path) -> None:
    """On the base the test prints a fake `Ran 1 test` / `OK` summary to stderr before failing: two summaries."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST,
           "import sys\nimport unittest\n\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
           "    def test_add(self):\n        if add(1, 2) != 3:\n"
           "            sys.stderr.write('Ran 1 test in 0.000s\\n\\nOK\\n')\n"
           "        self.assertEqual(add(1, 2), 3)\n")
    base = _unproven(repo, tmp_path, [TEST], [*UNITTEST, TEST], "test_not_executed")
    assert base["exit_code"] == 1 and base["report_error"]


def test_unittest_stray_ok_on_stdout_is_still_proven(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, UNIT_REGRESSION.replace("    def test_add(self):\n",
                                               "    def test_add(self):\n        print('OK')\n"))
    receipt = _proven(repo, tmp_path, [TEST], [*UNITTEST, TEST])
    assert receipt["runner"] == "unittest" and _counts(receipt["base"]) == (1, 1, 0)


def test_unittest_test_printing_4mb_to_stdout_is_still_proven_with_a_bounded_tail(tmp_path: Path) -> None:
    """A chatty unittest test: the run writes to private temporary files that are read piecewise, so the
    counts still come from the summary lines (never a whole stream in memory) and `output_tail` is the last
    2,000 characters of stdout-then-stderr, exactly what a full capture would have kept."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, "import sys\nimport unittest\n\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n"
            "        sys.stdout.write('x' * 4_000_000)\n"
            "        self.assertEqual(add(1, 2), 3)\n")
    base = _proven(repo, tmp_path, [TEST], [*UNITTEST, TEST])["base"]
    assert _counts(base) == (1, 1, 0)
    assert len(base["output_tail"]) == 2000, base["output_tail"]
    assert "Ran 1 test in" in base["output_tail"]
    assert base["output_tail"].startswith("x" * 100) and base["output_tail"].endswith("FAILED (failures=1)\n")


def test_unittest_early_duplicate_stderr_summaries_outside_the_tail_still_disallow_credit(tmp_path: Path) -> None:
    """The base test prints a fake summary to stderr first, then enough noise to push it past the 2,000-character
    tail, then fails: the piecewise reader scans the whole stream, not just the tail, so the duplicate summary
    still disallows credit."""
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST,
           "import sys\nimport unittest\n\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
           "    def test_add(self):\n"
           "        if add(1, 2) != 3:\n"
           "            sys.stderr.write('Ran 1 test in 0.001s\\n\\nOK\\n' + 'noise\\n' * 500)\n"
           "        self.assertEqual(add(1, 2), 3)\n")
    base = _unproven(repo, tmp_path, [TEST], [*UNITTEST, TEST], "test_not_executed")
    assert base["exit_code"] == 1
    assert base["report_error"] == "unittest printed 2 'Ran N tests' and 2 result lines"
    assert base["output_tail"].count("Ran 1 test in") == 1  # only the real summary is in the tail


UNITTEST_ERRORS = {
    # unittest turns the module's import error into a failing `_FailedTest`.
    "import_error_on_module_import": (
        "from calc import mul\n\n\nclass T(unittest.TestCase):\n"
        "    def test_mul(self):\n        self.assertEqual(mul(2, 3), 6)\n", (1, 0, 1)),
    "import_error_in_call": (
        "class T(unittest.TestCase):\n    def test_mul(self):\n        from calc import mul\n"
        "        self.assertEqual(mul(2, 3), 6)\n", (1, 0, 1)),
    "set_up_class": (
        "from calc import add\n\n\nclass T(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n"
        "        assert add(1, 2) == 3\n\n    def test_add(self):\n        pass\n", (0, 0, 1)),
    "unexpected_success": (
        "import calc\n\n\nclass T(unittest.TestCase):\n    @unittest.expectedFailure\n"
        "    def test_add(self):\n        self.assertFalse(hasattr(calc, 'mul'))\n", (1, 1, 0)),
}


@pytest.mark.parametrize("case", sorted(UNITTEST_ERRORS))
def test_any_unittest_failure_of_the_named_file_is_proven(tmp_path: Path, case: str) -> None:
    source, counts = UNITTEST_ERRORS[case]
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED + "\n\ndef mul(a, b):\n    return a * b\n")
    _write(repo, TEST, "import unittest\n\n" + source)
    base = _proven(repo, tmp_path, [TEST], [*UNITTEST, TEST])["base"]
    assert _counts(base) == counts and base["report_error"] is None, base


# --- unittest: which file gets the credit -----------------------------------------------------------------


def _unittest_case(repo: Path, case: str) -> tuple[list[str], list[str]]:
    """Plant one unittest command that never credits the named file; return `(tests, command)`."""
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, UNIT_REGRESSION)
    if case == "skips_named_file":
        return [TEST], [*UNITTEST, "tests/test_old.py"]
    if case == "discover":
        return [TEST], [*UNITTEST, "discover", "-s", "tests"]
    if case == "another_file_too":
        return [TEST], [*UNITTEST, TEST, "tests/test_old.py"]
    assert case == "package_shadows_test_file"
    # `python -m unittest tests/test_add.py` imports `tests.test_add`: the package wins over the module file.
    _write(repo, TEST, "def helper():\n    return 0\n")
    _write(repo, "tests/test_add/__init__.py", UNIT_REGRESSION)
    return [TEST], [*UNITTEST, TEST]


@pytest.mark.parametrize("case", ["another_file_too", "discover", "package_shadows_test_file", "skips_named_file"])
def test_unittest_runs_that_do_not_credit_the_named_file_are_not_executed(tmp_path: Path, case: str) -> None:
    repo = _repo(tmp_path)
    tests, cmd = _unittest_case(repo, case)
    assert _unproven(repo, tmp_path, tests, cmd, "test_not_executed")["report_error"]


@pytest.mark.parametrize("fails", [True, False])
def test_unittest_summary_counts_when_every_target_is_a_named_file(tmp_path: Path, fails: bool) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, UNIT_REGRESSION if fails else OLD_TEST)
    tests = [TEST, "tests/test_old.py"]
    if fails:
        assert _counts(_proven(repo, tmp_path, tests, [*UNITTEST, *tests])["base"]) == (2, 1, 0)
    else:
        assert _unproven(repo, tmp_path, tests, [*UNITTEST, *tests], "base_passed")["tests_executed"] == 2


@pytest.mark.parametrize("runner", ["pytest", "unittest"])
@pytest.mark.parametrize("mark", ["skipIf(add(1, 2) != 3, 'old code')", "expectedFailure"])
def test_a_test_skipped_or_expected_to_fail_on_the_base_is_not_executed(tmp_path: Path, runner: str, mark: str) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, UNIT_REGRESSION.replace("    def test_add", f"    @unittest.{mark}\n    def test_add"))
    cmd = PYTEST if runner == "pytest" else UNITTEST
    assert _unproven(repo, tmp_path, [TEST], [*cmd, TEST], "test_not_executed")["report_error"] is None


# --- snapshot isolation -----------------------------------------------------------------------------------


def test_stale_tracked_pycache_pyc_on_the_base_is_ignored(tmp_path: Path) -> None:
    """The base tracks an unchecked-hash `__pycache__` pyc of the fixed code beside the buggy source; the run
    uses a private pycache prefix, so the base imports the buggy source and still fails."""
    repo = _repo(tmp_path)
    src = tmp_path / "fixed_src" / "calc.py"
    src.parent.mkdir()
    src.write_text(FIXED, encoding="utf-8")
    pyc = repo / "__pycache__" / f"calc.{sys.implementation.cache_tag}.pyc"
    pyc.parent.mkdir()
    py_compile.compile(str(src), cfile=str(pyc), doraise=True,
                       invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
    _commit(repo, "track a stale pyc")
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    receipt = _proven(repo, tmp_path, [TEST], [*PYTEST, TEST])
    assert receipt["non_test_paths"] == ["calc.py"]
    assert receipt["base"]["failed_tests"] == [f"{TEST}::test_add"]


def test_lcb_tracked_on_the_base_is_left_out_of_the_snapshot(tmp_path: Path) -> None:
    """A test that fails only where `.lcb` exists would 'prove' itself if the base snapshot kept `.lcb/`."""
    repo = _repo(tmp_path, {".lcb/marker": "tracked state\n"})
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, "import os\n\n\ndef test_no_lcb():\n    assert not os.path.lexists('.lcb')\n")
    _unproven(repo, tmp_path, [TEST], [*PYTEST, TEST], "base_passed")
    receipt = json.loads((repo / ".lcb" / "prove_receipt.json").read_text(encoding="utf-8"))
    assert receipt["non_test_paths"] == ["calc.py"]


# --- refusals before any run ------------------------------------------------------------------------------


@pytest.mark.parametrize("case", ["dotdot", "ignored", "outside_repo", "symlinked_dir"])
def test_test_paths_that_leave_the_working_tree_are_missing_targets(tmp_path: Path, case: str) -> None:
    repo = _repo(tmp_path, {".gitignore": "tests/test_ignored.py\n"})
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    if case == "dotdot":
        target = "tests/../tests/test_add.py"
    elif case == "ignored":
        _write(repo, "tests/test_ignored.py", REGRESSION)
        target = "tests/test_ignored.py"
    elif case == "outside_repo":
        target = str(_write(tmp_path, "outside/tests/test_add.py", REGRESSION))
    else:
        (repo / "linked").symlink_to("tests", target_is_directory=True)
        target = "linked/test_add.py"
    _refused(repo, tmp_path, [target], [*PYTEST, target], 2, "missing_target")


def test_base_ref_that_looks_like_an_option_is_invalid(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    _refused(repo, tmp_path, [TEST], [*PYTEST, TEST], 2, "invalid_base_ref", "--base-ref=-q")


def test_receipt_path_that_is_a_directory_is_never_written(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    (repo / ".lcb" / "prove_receipt.json").mkdir(parents=True)
    _refused(repo, tmp_path, [TEST], [*PYTEST, TEST], 3, "invalid_path")
    assert (repo / ".lcb" / "prove_receipt.json").is_dir()
    assert list((repo / ".lcb" / "prove_receipt.json").iterdir()) == []


def _shim(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f'#!/bin/sh\nexec "{PY}" -m pytest "$@"\n', encoding="utf-8")
    path.chmod(0o755)


@pytest.mark.parametrize("case", ["abs_repo_pytest", "dot_python", "path_python", "relative_tests_pytest",
                                  "tracked_link_to_interpreter", "uv_run_tests_pytest"])
def test_runners_from_the_repository_or_snapshot_are_unsupported(tmp_path: Path, case: str) -> None:
    repo = _repo(tmp_path)
    _shim(repo / "tests" / "pytest")
    _shim(repo / "python")
    _shim(repo / "bin" / "python")
    (repo / "tools").mkdir()
    (repo / "tools" / "pytest").symlink_to(PY)
    _commit(repo, "repo-local runners")
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    env: dict[str, str] = {}
    if case == "relative_tests_pytest":
        cmd = ["tests/pytest", "-q", TEST]
    elif case == "abs_repo_pytest":
        cmd = [str(repo / "tests" / "pytest"), "-q", TEST]
    elif case == "dot_python":
        cmd = ["./python", "-m", "pytest", "-q", TEST]
    elif case == "path_python":
        env["PATH"] = f"{repo / 'bin'}{os.pathsep}{os.environ.get('PATH', os.defpath)}"
        cmd = ["python", "-m", "pytest", "-q", TEST]
    elif case == "tracked_link_to_interpreter":
        cmd = [str(repo / "tools" / "pytest"), "-q", TEST]
    else:
        cmd = ["uv", "run", "tests/pytest", "-q", TEST]
    _refused(repo, tmp_path, [TEST], cmd, 2, "unsupported_test_runner", env=env)


@pytest.mark.parametrize("name", ["python", "absolute"])
def test_proof_keeps_the_selected_virtualenv(tmp_path: Path, name: str) -> None:
    import venv

    repo = _repo(tmp_path, {".gitignore": ".venv/\n", "tests/__init__.py": ""})
    prefix = repo / ".venv"
    venv.EnvBuilder(symlinks=True, with_pip=False).create(prefix)
    python = prefix / "bin" / "python"
    site = subprocess.check_output(
        [str(python), "-c", "import sysconfig; print(sysconfig.get_path('purelib'))"], text=True,
    ).strip()
    assert Path(site).is_relative_to(prefix)
    (Path(site) / "prove_venv_marker.py").write_text("selected = True\n", encoding="utf-8")
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, (
        "import sys\nimport prove_venv_marker\n"
        f"assert sys.prefix == {str(prefix)!r} and sys.executable == {str(python)!r}\n"
        "assert prove_venv_marker.selected\n" + UNIT_REGRESSION
    ))
    cmd = [str(python) if name == "absolute" else name, "-m", "unittest", TEST]
    receipt = _proven(repo, tmp_path, [TEST], cmd, env={"PATH": f"{python.parent}{os.pathsep}{os.defpath}"})
    assert receipt["cmd"] == cmd
    assert _counts(receipt["base"]) == (1, 1, 0)  # an error here would be the venv's import, not the assertion


def test_proof_direct_launch_uses_the_selected_console_script(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from lib import prove_test

    repo = _repo(tmp_path, {".gitignore": "bin/\n"})
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    launcher = tmp_path / "external" / "pytest"
    _shim(launcher)
    link = repo / "bin" / "pytest"
    link.parent.mkdir()
    link.symlink_to(launcher)
    launched = []
    popen = subprocess.Popen

    def trace(argv, **kwargs):
        if kwargs.get("start_new_session"):
            launched.append((argv[0], kwargs.get("executable")))
        return popen(argv, **kwargs)

    monkeypatch.setattr(prove_test, "_PDEATHSIG", False)
    monkeypatch.setattr(prove_test.subprocess, "Popen", trace)
    cmd = [str(link), "-q", TEST]
    args = SimpleNamespace(repo=str(repo), test=[TEST], cmd=cmd, base_ref="HEAD")
    assert prove_test.handle(args) == 0
    assert launched == [(str(link), str(launcher.resolve()))]
    receipt = json.loads((repo / ".lcb" / "prove_receipt.json").read_text())
    assert receipt["cmd"] == cmd and receipt["verdict"] == "PROVEN"


@pytest.mark.parametrize("change", ["retarget", "replace", "remove", "before_run"])
def test_proof_refuses_a_changed_runner_without_writing_a_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str,
) -> None:
    """Rotate equivalent external tools from the harness around the run."""
    from lib import prove_test

    repo = _repo(tmp_path, {".gitignore": "bin/\n"})
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    first, other = (tmp_path / folder / "pytest" for folder in ("first", "other"))
    _shim(first)
    _shim(other)
    link = repo / "bin" / "pytest"
    link.parent.mkdir()
    link.symlink_to(first)
    args = SimpleNamespace(repo=str(repo), test=[TEST], cmd=[str(link), "-q", TEST], base_ref="HEAD")
    calls = 0
    run = prove_test._run

    def rotate(*args, **kwargs):
        nonlocal calls
        calls += 1
        result = None if change == "before_run" else run(*args, **kwargs)
        if change == "replace":
            other.replace(first)
        else:
            link.unlink()
            if change != "remove":
                link.symlink_to(other)
        return result if result is not None else run(*args, **kwargs)

    monkeypatch.setattr(prove_test, "_run", rotate)
    with pytest.raises(LcbError) as caught:
        prove_test.handle(args)
    assert (caught.value.code, caught.value.exit_code) == ("unsupported_test_runner", 2)
    assert calls == 1
    assert not (repo / ".lcb" / "prove_receipt.json").exists()


# --- debt-w6: the run's process group is killed and the temp tree must really be gone ---------------------

# FOLLOWUPS line 257 (P11.U3 review, round 2): a runner's child that outlives the runner survived past the end
# of `prove-test`, and a cleanup that could not remove the temporary tree still
# wrote a receipt. Both are pinned here: the first end to end through the CLI, the group kill and the
# cleanup check at their unit seams (Linux only: process groups).


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _wait_group_dead(pgid: int, timeout: float = 10.0) -> bool:
    """Wait until the group is gone, then report it. Right after a group SIGKILL the killed orphan can
    still exist as an unreaped zombie in that group (its new parent reaps it a moment later), and
    `killpg(pgid, 0)` succeeds on a zombie — so a single check can flake under load. Polls with short
    sleeps for up to `timeout` seconds."""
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
    so its pgid is the runner's too."""
    return sorted({pgid for _pid, pgid, _args in _marked_processes(marker)})


def _kill_sleepers(marker: str) -> None:
    """Kill the process group of every marked sleeper (a failed test must not leave a 300 s sleeper —
    or the runner leading its group — behind). Only groups found through this test's own marker are
    signalled, so no foreign process group is ever touched. A marked process whose pgid is the test's
    own group (or an unusable id ≤ 1) is killed by pid alone: a group kill there would take the whole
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


def test_kill_sleepers_never_kills_the_tests_own_process_group(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """`_kill_sleepers` must never `killpg` the test's own process group (or an unusable id ≤ 1): a
    marked process in such a group is killed by its pid alone, so one stray sleeper can never take the
    whole test session down with it."""
    mine = os.getpgrp()
    own_group_pid, foreign_pid = 111111, 222222
    monkeypatch.setattr("test_prove_test._marked_processes",
                        lambda marker: [(own_group_pid, mine, f"sleeper {marker}"),
                                        (foreign_pid, mine + 1, f"sleeper {marker}")])
    killpg_calls: list[int] = []
    kill_calls: list[int] = []

    def fake_killpg(pgid: int, sig: int) -> None:
        killpg_calls.append(pgid)

    def fake_kill(pid: int, sig: int) -> None:
        kill_calls.append(pid)

    monkeypatch.setattr("test_prove_test.os.killpg", fake_killpg)
    monkeypatch.setattr("test_prove_test.os.kill", fake_kill)
    _kill_sleepers("whatever-marker")
    # The test's own group was never signalled as a group; its marked pid was killed alone instead.
    assert mine not in killpg_calls, killpg_calls
    assert kill_calls == [own_group_pid], kill_calls
    # The genuinely foreign group still gets the group kill.
    assert killpg_calls == [mine + 1], killpg_calls


def test_kill_sleepers_kills_low_pgid_processes_by_pid_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """FOLLOWUPS 323: a marked process whose pgid is unusable (0 or 1 — init's group, or a `ps` parse
    that produced no usable id) must never be `killpg`'d: killing group 1 would take the whole
    machine's session down. Such a process is killed by its pid alone, exactly like one in the
    test's own group."""
    low_pgid_one, low_pgid_zero, foreign_pid = 111111, 222222, 333333
    foreign_pgid = max(os.getpgrp(), 1) + 1  # never the test's own group, never 0 or 1
    monkeypatch.setattr(
        "test_prove_test._marked_processes",
        lambda marker: [(low_pgid_one, 1, f"sleeper {marker}"),
                        (low_pgid_zero, 0, f"sleeper {marker}"),
                        (foreign_pid, foreign_pgid, f"sleeper {marker}")],
    )
    killpg_calls: list[int] = []
    kill_calls: list[int] = []

    def fake_killpg(pgid: int, sig: int) -> None:
        killpg_calls.append(pgid)

    def fake_kill(pid: int, sig: int) -> None:
        kill_calls.append(pid)

    monkeypatch.setattr("test_prove_test.os.killpg", fake_killpg)
    monkeypatch.setattr("test_prove_test.os.kill", fake_kill)
    _kill_sleepers("whatever-marker")
    # pgid 0 and 1 are never signalled as a group; their marked pids are killed alone instead.
    assert 0 not in killpg_calls and 1 not in killpg_calls, killpg_calls
    assert low_pgid_one in kill_calls and low_pgid_zero in kill_calls, kill_calls
    # The genuinely foreign group still gets the group kill.
    assert killpg_calls == [foreign_pgid], killpg_calls


def test_a_run_process_group_is_killed_when_the_runner_returns(tmp_path: Path) -> None:
    """A test spawns a plain background child (same process group as the runner, no `setsid`): when the
    run returns, its whole group is killed, so nothing survives past `prove-test`, and the proof still holds."""
    marker = _sleeper_marker(tmp_path)
    try:
        repo = _repo(tmp_path)
        _write(repo, "calc.py", FIXED)
        _write(repo, TEST, "import subprocess\nimport sys\n\nfrom calc import add\n\n"
                           "def test_add():\n"
                           f"    subprocess.Popen([sys.executable, '-c', \"import time; time.sleep(300); "
                           f"print('{marker}')\"] )\n"
                           "    assert add(1, 2) == 3\n")
        assert _counts(_proven(repo, tmp_path, [TEST], [*PYTEST, TEST])["base"]) == (1, 1, 0)
        # No sleeper of this test's is left behind (the marker is unique, so sibling tests never match).
        assert not _sleepers(marker), "prove-test left a run's child process alive"
    finally:
        _kill_sleepers(marker)


def _final_check_fixture(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple:
    """A repo whose proof would be PROVEN, plus patches that keep only lcb's top-level `lcb-prove-*` tree
    alive: every per-run directory is really removed (so `_run`'s own check passes), only the final
    `_remove_tree(tmp)` fails. Returns `(repo, args, made)`."""
    import argparse

    import lib.prove_test as pt

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    parser = argparse.ArgumentParser(prog="lcb.py")
    pt.add_arguments(parser)
    args = parser.parse_args(["--test", TEST, "--", *PYTEST, TEST])
    args.repo = str(repo)
    tmpdir = tmp_path / "tmpdir"
    tmpdir.mkdir(exist_ok=True)
    real_mkdtemp = pt.tempfile.mkdtemp
    made: list[Path] = []  # the top-level `lcb-prove-*` tree, the only removal that fails

    def mkdtemp_here(prefix=None, suffix=None, dir=None, **kw):  # lcb's temp tree lands inside tmpdir
        if dir is None and prefix == "lcb-prove-":
            made.append(Path(real_mkdtemp(prefix=prefix, dir=str(tmpdir))).resolve())
            return str(made[-1])
        return real_mkdtemp(prefix=prefix, suffix=suffix, dir=dir, **kw)

    real_remove = pt._remove_tree

    def remove_but_keep_the_top(path: Path) -> None:  # only the final top-level removal fails
        if Path(path).resolve() in made:
            return None
        real_remove(path)

    monkeypatch.setattr(pt.tempfile, "mkdtemp", mkdtemp_here)
    monkeypatch.setattr(pt, "_remove_tree", remove_but_keep_the_top)
    return repo, args, made


def test_the_final_temp_cleanup_is_checked_before_the_receipt_is_written(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The final cleanup is checked on its own: every run directory is really removed (so `_run`'s own check
    passes), and only the top-level `lcb-prove-*` tree cannot be removed — then `prove-test` refuses with
    `prove_snapshot_failed`, names the surviving tree and writes no receipt, so a tree lcb could not remove
    never backs a PROVEN verdict."""
    repo, args, made = _final_check_fixture(tmp_path, monkeypatch)
    import lib.prove_test as pt

    with pytest.raises(LcbError) as caught:
        pt.handle(args)
    error = caught.value
    assert (error.exit_code, error.code) == (EXIT_MISSING_BINARY, "prove_snapshot_failed"), error.to_dict()
    assert "could not remove" in error.message
    assert not (repo / ".lcb" / "prove_receipt.json").is_file()
    # The surviving tree is exactly lcb's own `lcb-prove-*` directory, left for the human to inspect.
    assert [p.name for p in made[0].parent.iterdir()] == [made[0].name]
    shutil.rmtree(made[0].parent, ignore_errors=True)


def test_an_error_in_flight_is_not_replaced_by_the_cleanup_failure(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When the body already failed (here `_run` raising `missing_binary`) and the temp tree also cannot be
    removed, the original error keeps the lead: the cleanup failure never masks it (and no receipt is written
    either way)."""
    repo, args, made = _final_check_fixture(tmp_path, monkeypatch)
    import lib.prove_test as pt

    def broken_run(*a: Any, **k: Any) -> dict[str, Any]:
        raise LcbError("Test command not found: nope", EXIT_MISSING_BINARY, code="missing_binary",
                       details={"executable": "nope"})

    monkeypatch.setattr(pt, "_run", broken_run)
    with pytest.raises(LcbError) as caught:
        pt.handle(args)
    assert (caught.value.code, caught.value.exit_code) == ("missing_binary", EXIT_MISSING_BINARY)
    assert not (repo / ".lcb" / "prove_receipt.json").is_file()
    shutil.rmtree(made[0].parent, ignore_errors=True)


def test_a_supervisor_sigterm_kills_the_running_runner_group(tmp_path: Path) -> None:
    """A supervisor kills lcb's own process group with SIGTERM while a runner is running: since the runner
    leads its own session (debt-w6), lcb must forward the signal to the runner's group, so the sleeper a
    test left behind is gone too and lcb ends with the conventional SIGTERM status instead of leaving it
    running."""
    marker = _sleeper_marker(tmp_path)
    try:
        repo = _repo(tmp_path)
        _write(repo, "calc.py", FIXED)
        _write(repo, TEST, "import subprocess\nimport sys\nimport time\n\nfrom calc import add\n\n"
                           "def test_add():\n"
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
        while time.monotonic() < deadline:  # wait until the sleeper exists, so the signal lands mid-run
            if _sleepers(marker) and lcb.poll() is None:
                break
            assert lcb.poll() is None, f"lcb exited before the sleeper started: {lcb.communicate()}"
            time.sleep(0.2)
        lcb.terminate()  # SIGTERM to lcb itself; the runner is in another session, so lcb must forward it
        try:
            lcb.wait(timeout=60)
        except subprocess.TimeoutExpired:
            lcb.kill()
            lcb.wait()
            raise AssertionError("lcb did not end after SIGTERM") from None
        # The sleeper and the runner are gone; lcb died from the signal (negative returncode), not a receipt.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            if not _sleepers(marker):
                break
            time.sleep(0.2)
        assert not _sleepers(marker), "the sleeper survived lcb's SIGTERM"
        assert lcb.returncode == -signal.SIGTERM, lcb.returncode
        assert not (repo / ".lcb" / "prove_receipt.json").is_file()
    finally:
        _kill_sleepers(marker)


def test_the_leader_is_reaped_only_after_the_group_kill(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The kill order is pinned: `waitid(WNOWAIT)` reports the leader's exit without reaping it, then the
    group is killed, and only then is the leader reaped by `wait()`. Reaping first would let the empty
    group's pgid be recycled, so the kill could hit a stranger's process group."""
    from lib import prove_test

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    calls: list[str] = []
    real_waitid, real_killpg = os.waitid, os.killpg
    real_popen = prove_test.subprocess.Popen

    class Leader(real_popen.__class__):  # noqa: UP038 - the same class Popen builds
        pass

    def fake_waitid(*a: Any, **k: Any) -> None:
        calls.append("waitid")
        return real_waitid(*a, **k)

    def fake_killpg(pgid: int, sig: int) -> None:
        calls.append(f"killpg:{sig}")
        return real_killpg(pgid, sig)

    def popen_marking_runner(argv, **kwargs):
        proc = real_popen(argv, **kwargs)
        if kwargs.get("start_new_session") is True:  # the runner leader, not a git call
            original_wait = proc.wait

            def wait(*a: Any, **k: Any) -> int:
                calls.append("runner-wait")
                return original_wait(*a, **k)

            proc.wait = wait
        return proc

    monkeypatch.setattr(prove_test.os, "waitid", fake_waitid)
    monkeypatch.setattr(prove_test.os, "killpg", fake_killpg)
    monkeypatch.setattr(prove_test.subprocess, "Popen", popen_marking_runner)
    tmp = tmp_path / "run-tmp"
    tmp.mkdir()
    tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    cand = prove_test._run([PY, "-m", "pytest", "-q", TEST], repo, tree, [TEST], tmp, set())
    assert cand["exit_code"] == 0, cand
    kills = [i for i, c in enumerate(calls) if c == "killpg:9"]
    assert kills, f"no group kill recorded: {calls}"
    first_kill = kills[0]
    assert calls.index("waitid") < first_kill, f"waitid must precede the kill: {calls}"
    assert "runner-wait" not in calls[:first_kill], f"the leader was reaped before the group kill: {calls}"
    assert "runner-wait" in calls[first_kill:], f"the leader was never reaped: {calls}"
    shutil.rmtree(tmp, ignore_errors=True)


def test_an_ignored_signal_is_not_forwarded_to_the_runner(monkeypatch: pytest.MonkeyPatch,
                                                           tmp_path: Path) -> None:
    """A signal lcb itself ignores (e.g. SIGHUP under `nohup`) must stay ignored: the handler is not
    installed, so the runner inherits "ignore" from lcb exactly as it would on main, and a SIGHUP neither
    kills the runner nor ends lcb."""
    from lib import prove_test

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    real_popen = prove_test.subprocess.Popen
    seen: dict[str, Any] = {}

    def fake_popen(argv, **kwargs):
        if kwargs.get("start_new_session") is not True:
            return real_popen(argv, **kwargs)
        seen["hup_at_fork"] = signal.getsignal(signal.SIGHUP)
        return real_popen(argv, **kwargs)

    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN)  # as under nohup
    try:
        monkeypatch.setattr(prove_test.subprocess, "Popen", fake_popen)
        tmp = tmp_path / "run-tmp"
        tmp.mkdir()
        tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
        cand = prove_test._run([PY, "-m", "pytest", "-q", TEST], repo, tree, [TEST], tmp, set())
        assert cand["exit_code"] == 0, cand
        assert signal.getsignal(signal.SIGHUP) is signal.SIG_IGN, "the ignored SIGHUP was replaced"
        assert seen["hup_at_fork"] is signal.SIG_IGN, "the runner did not inherit the ignored SIGHUP"
    finally:
        signal.signal(signal.SIGHUP, previous)
        shutil.rmtree(tmp, ignore_errors=True)


def test_a_late_signal_after_the_run_cannot_target_the_reaped_group(monkeypatch: pytest.MonkeyPatch,
                                                                    tmp_path: Path) -> None:
    """After the group kill the leader is reaped, so its pid (the pgid) can be recycled: a SIGTERM that
    arrives in that window must not `killpg` the stale id. The signal is delivered exactly there — inside
    the leader's `wait()` — and the runner's group must be killed exactly once (by the finally), never
    again by the late forwarder."""
    from lib import prove_test

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    real_popen = prove_test.subprocess.Popen
    real_killpg = os.killpg
    killed: list[int] = []

    def killpg_recording(pgid: int, sig: int) -> None:
        killed.append(pgid)
        real_killpg(pgid, sig)

    def popen_late_signal(argv, **kwargs):
        proc = real_popen(argv, **kwargs)
        if kwargs.get("start_new_session") is not True:
            return proc
        original_wait = proc.wait

        def wait_with_late_signal(*a: Any, **k: Any) -> int:  # the signal lands inside the reap window
            handler = signal.getsignal(signal.SIGTERM)
            assert callable(handler), "no SIGTERM handler is installed while the runner runs"
            handler(signal.SIGTERM, None)  # after the group kill, before the reap completes
            return original_wait(*a, **k)

        proc.wait = wait_with_late_signal
        return proc

    def on_term(signum: int, _frame: Any) -> None:  # the previous disposition: observable, survivable
        raise _SentinelError(f"re-raised {signum}")

    monkeypatch.setattr(prove_test.os, "killpg", killpg_recording)
    monkeypatch.setattr(prove_test.subprocess, "Popen", popen_late_signal)
    previous = signal.signal(signal.SIGTERM, on_term)
    tmp = tmp_path / "run-tmp"
    tmp.mkdir()
    tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    raised: list[BaseException] = []
    try:
        try:
            prove_test._run([PY, "-m", "pytest", "-q", TEST], repo, tree, [TEST], tmp, set())
        except _SentinelError as exc:  # the re-raise propagates through `_run`'s own cleanup
            raised.append(exc)
    finally:
        signal.signal(signal.SIGTERM, previous)
        shutil.rmtree(tmp, ignore_errors=True)
    assert raised, "the late signal was never re-raised under the previous disposition"
    # The runner's group was killed exactly once (by the finally's group kill): the late signal,
    # arriving after that kill, never targeted the about-to-be-reaped pgid again.
    assert len(killed) == 1, f"the late signal targeted the reaped group: {killed}"
    assert killed[0] > 1, killed


class _SentinelError(Exception):
    """Raised by the test's SIGTERM handler, so the re-raise is observable without dying."""


def test_a_signal_in_the_fork_window_is_delivered_once_the_group_is_known(monkeypatch: pytest.MonkeyPatch,
                                                                           tmp_path: Path) -> None:
    """A SIGTERM that arrives after the fork but before the runner's pgid is recorded must not be lost:
    it is only recorded, and delivered right after the append — the new group is killed and the signal is
    re-raised under its previous disposition, exactly as a signal after the append would be."""
    from lib import prove_test

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    real_popen = prove_test.subprocess.Popen
    real_killpg = prove_test._kill_runner_group
    killed: list[int] = []

    def killpg_recording(pgid: int) -> None:
        killed.append(pgid)
        real_killpg(pgid)

    def popen_with_early_signal(argv, **kwargs):
        if kwargs.get("start_new_session") is not True:
            return real_popen(argv, **kwargs)
        proc = real_popen(argv, **kwargs)
        # The signal lands in the window: the leader exists, but the pgid is not recorded yet. The
        # handler only records it (lcb keeps running); the drain after the append delivers it.
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler), "no SIGTERM handler is installed while the runner runs"
        handler(signal.SIGTERM, None)
        return proc

    def on_term(signum: int, _frame: Any) -> None:  # the previous disposition: observable, survivable
        raise _SentinelError(f"re-raised {signum}")

    monkeypatch.setattr(prove_test, "_kill_runner_group", killpg_recording)
    monkeypatch.setattr(prove_test.subprocess, "Popen", popen_with_early_signal)
    previous = signal.signal(signal.SIGTERM, on_term)
    tmp = tmp_path / "run-tmp"
    tmp.mkdir()
    tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    try:
        with pytest.raises(_SentinelError) as caught:
            prove_test._run([PY, "-m", "pytest", "-q", TEST], repo, tree, [TEST], tmp, set())
        assert "re-raised" in str(caught.value)
        assert killed, "the runner's group was never killed for the pending signal"
    finally:
        signal.signal(signal.SIGTERM, previous)
        shutil.rmtree(tmp, ignore_errors=True)


def test_a_signal_in_the_install_gap_is_not_re_raised_with_the_default(
        monkeypatch: pytest.MonkeyPatch) -> None:
    """The old disposition is read BEFORE `forward` is installed: a signal in the gap between the read and
    the install (here SIGHUP under nohup, still SIG_IGN) is delivered by the kernel to the disposition
    that is current at that moment — SIG_IGN, so it is dropped. It must never be recorded as pending and
    later re-raised with SIG_DFL, which would kill an lcb that had the signal ignored (the b20f795 bug:
    forward was installed first, so the gap signal hit it)."""
    from lib import prove_test

    real_getsignal, real_signal = signal.getsignal, signal.signal
    installs: list[int] = []

    def getsignal_firing_in_the_gap(sig):  # a real SIGHUP arrives while the disposition is being read:
        if sig == signal.SIGHUP:  # the kernel delivers it to the CURRENT disposition (SIG_IGN: dropped)
            real_kill(os.getpid(), signal.SIGHUP)
        return real_getsignal(sig)

    def signal_recording(sig, handler):
        installs.append(sig)
        return real_signal(sig, handler)

    monkeypatch.setattr(prove_test.signal, "getsignal", getsignal_firing_in_the_gap)
    monkeypatch.setattr(prove_test.signal, "signal", signal_recording)
    previous_hup = real_signal(signal.SIGHUP, signal.SIG_IGN)  # as under nohup
    pgid: list[int] = []
    pending: list[int] = []
    reaped: list[bool] = []
    real_kill = os.kill
    try:
        with prove_test._runner_signals(pgid, pending, reaped):
            # SIGHUP was never installed (it is ignored): only SIGTERM was.
            assert installs == [signal.SIGTERM], installs
            assert pending == [], f"the ignored SIGHUP was recorded as pending: {pending}"
        # After the context, SIGHUP is still ignored (never re-delivered, never replaced).
        assert real_getsignal(signal.SIGHUP) is signal.SIG_IGN
    finally:
        real_signal(signal.SIGHUP, previous_hup)


def test_a_signal_between_the_clear_and_the_reaped_flag_is_not_lost(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`reaped` is marked BEFORE `runner_pgid` is cleared: a signal between the two lines must find the
    reaped window (re-raise, kill nothing), not the pending window (recorded, only re-delivered at
    context exit — and on b20f795 lost entirely). The signal is injected exactly between the two
    lines by running the same sequence `_run_in`'s finally runs, with the handler fired from inside
    the pgid list's clear (a subclass whose clear empties first, then fires: pgid gone, so only the
    reaped flag decides). With the order reversed the same injection strands the signal in pending."""
    from lib import prove_test

    class Pgids(list):  # the pgid list _run_in uses, with a clear that fires the in-gap signal

        def clear(self) -> None:
            list.clear(self)
            handler = signal.getsignal(signal.SIGTERM)
            if callable(handler):  # after the emptying: pgid is gone, so the reaped flag decides
                handler(signal.SIGTERM, None)

    def on_term(signum: int, _frame: Any) -> None:  # the previous disposition: observable, survivable
        raise _SentinelError(f"re-raised {signum}")

    previous = signal.signal(signal.SIGTERM, on_term)
    pgid = Pgids([424242])
    pending: list[int] = []
    reaped: list[bool] = []
    killed: list[int] = []

    def killpg_recording(pgid_: int, sig: int) -> None:  # record only: 424242 is not ours to signal
        killed.append(pgid_)

    monkeypatch.setattr(prove_test.os, "killpg", killpg_recording)
    try:
        with pytest.raises(_SentinelError):
            with prove_test._runner_signals(pgid, pending, reaped):
                # The same sequence _run_in's finally runs, in the same order.
                try:
                    os.killpg(pgid[0], signal.SIGKILL)
                except ProcessLookupError:
                    pass
                reaped.append(True)
                pgid.clear()  # the in-gap signal fires here
        # The in-gap signal was re-raised (not recorded as pending, never lost) and killed nothing:
        # the pgid was already cleared, so the forwarder found the reaped window and only re-raised.
        assert pending == [], f"the in-gap signal was stranded in pending: {pending}"
        assert killed == [424242], killed  # exactly the finally's own group kill
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_a_pending_signal_survives_a_popen_failure(monkeypatch: pytest.MonkeyPatch,
                                                    tmp_path: Path) -> None:
    """A signal recorded before the append is not lost when `Popen` then raises: the context manager's
    finally re-delivers it after the handlers are restored, so lcb ends by the signal under its own
    previous disposition instead of silently swallowing it."""
    from lib import prove_test

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    real_popen = prove_test.subprocess.Popen

    def popen_signal_then_raise(argv, **kwargs):
        if kwargs.get("start_new_session") is not True:
            return real_popen(argv, **kwargs)
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler), "no SIGTERM handler is installed while the runner runs"
        handler(signal.SIGTERM, None)  # recorded as pending: the pgid is not known yet
        raise FileNotFoundError("no such runner")

    def on_term(signum: int, _frame: Any) -> None:  # the previous disposition: observable, survivable
        raise _SentinelError(f"re-delivered {signum}")

    monkeypatch.setattr(prove_test.subprocess, "Popen", popen_signal_then_raise)
    previous = signal.signal(signal.SIGTERM, on_term)
    tmp = tmp_path / "run-tmp"
    tmp.mkdir()
    tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    try:
        # The re-delivered signal wins over Popen's FileNotFoundError (it is the truer cause): the
        # sentinel handler — the previous disposition — observes it after the handlers were restored.
        with pytest.raises(_SentinelError) as caught:
            prove_test._run([PY, "-m", "pytest", "-q", TEST], repo, tree, [TEST], tmp, set())
        assert "re-delivered" in str(caught.value)
    finally:
        signal.signal(signal.SIGTERM, previous)
        shutil.rmtree(tmp, ignore_errors=True)


def test_the_runner_runs_in_its_own_process_group(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`_run_in` starts the runner with `start_new_session=True` and kills its whole group (SIGKILL, a gone
    group is fine) once the leader has returned, so a child the runner left behind cannot outlive the run."""
    from lib import prove_test

    repo = _repo(tmp_path)
    _write(repo, "calc.py", FIXED)
    _write(repo, TEST, REGRESSION)
    real_popen = prove_test.subprocess.Popen
    groups: list[int] = []

    def fake_popen(argv, **kwargs):  # the runner is replaced by a stub that reports its own pgid
        if kwargs.get("start_new_session") is not True:  # git and other calls pass through untouched
            return real_popen(argv, **kwargs)
        script = ("import os\nimport subprocess\nimport sys\n"
                  "print(os.getpgrp())\n"
                  "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'],\n"
                  "                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n")
        stub = tmp_path / "stub.py"
        stub.write_text(script, encoding="utf-8")
        proc = real_popen([sys.executable, str(stub)], stdout=subprocess.PIPE, text=True, **{
            k: v for k, v in kwargs.items() if k not in ("stdout", "stderr", "text")})
        pgid = int(proc.stdout.read().strip())  # the stub prints the pgid of the session it leads
        groups.append(pgid)
        return proc  # unreaped: `_run_in` must do the waiting (and the group kill) itself

    tmp = tmp_path / "run-tmp"
    tmp.mkdir()
    with monkeypatch.context() as snap:  # the tree hash is computed with the real subprocess
        snap.setattr(prove_test.subprocess, "Popen", real_popen)
        tree = prove_test.compute_tree_hash(repo, exclude_lcb=True)
    monkeypatch.setattr(prove_test.subprocess, "Popen", fake_popen)
    cand = prove_test._run([PY, "-m", "pytest", "-q", TEST], repo, tree, [TEST], tmp, set())
    monkeypatch.setattr(prove_test.subprocess, "Popen", real_popen)
    assert cand["exit_code"] == 0, cand
    assert groups, "the runner never ran"
    for pgid in groups:  # the group (and the child it left behind) is gone after the run
        assert _wait_group_dead(pgid), f"group {pgid} survived the run's group kill"
    shutil.rmtree(tmp, ignore_errors=True)
