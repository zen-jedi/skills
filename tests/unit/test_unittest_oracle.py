"""A `python -m unittest` run that exits 0 after "Ran 0 tests" is an empty oracle (Python 3.11 does that;
3.12+ exits 5), and so is one that exits 0 without any "Ran N tests" summary. `verify` and
`guard --mode ci --run-verify` read unittest's summary lines only to fail closed (smallest count wins,
minus the largest `skipped=` and `expected failures=`, so an all-skipped run is an empty oracle too).

`SHIM` gives any interpreter 3.11's exit code for an empty run, so the exit-0 path is exercised on every
Python; a real `python3.11` on PATH is used as well when there is one.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib.junit import is_pytest_command, is_unittest_command, unittest_tests_ran
from lib.policy import POLICY_PATH

Runner = Callable[..., subprocess.CompletedProcess[str]]
PY = sys.executable
UNITTEST = [PY, "-m", "unittest", "discover"]
# Discovery imports this module; it holds no test and makes an empty run exit 0, as Python 3.11 does.
SHIM = 'import sys\n\nsys.modules["unittest.main"]._NO_TESTS_EXITCODE = 0\n'
REAL_TEST = "import unittest\n\n\nclass T(unittest.TestCase):\n    def test_one(self):\n        self.assertTrue(True)\n"
PY311_OUTPUT = "\n----------------------------------------------------------------------\nRan 0 tests in 0.000s\n\nOK\n"
PY312_OUTPUT = (
    "\n----------------------------------------------------------------------\nRan 0 tests in 0.000s\n\nNO TESTS RAN\n"
)


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["python3", "-m", "unittest", "discover"], True),
        (["/usr/local/bin/python3.11", "-m", "unittest"], True),
        (["python", "-munittest", "-v"], True),
        (["python3", "-I", "-m", "unittest", "tests.test_app"], True),
        (["uv", "run", "-m", "unittest"], True),
        (["uv", "run", "python3", "-m", "unittest", "discover"], True),
        (["python3", "-m", "pytest"], False),
        (["python3", "-c", "import unittest; unittest.main()"], False),
        (["python3", "-m", "unittest_extra"], False),
        (["unittest"], False),
        (["true"], False),
        ([], False),
    ],
)
def test_is_unittest_command(argv: list[str], expected: bool) -> None:
    assert is_unittest_command(argv) is expected
    assert not (expected and is_pytest_command(argv))


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        ("", PY311_OUTPUT, 0),
        ("", PY312_OUTPUT, 0),
        ("", "..\n" + PY311_OUTPUT.replace("Ran 0 tests in 0.000s", "Ran 3 tests in 0.012s"), 3),
        ("", "Ran 1 test in 0.001s\n\nOK\n", 1),
        ("", "Ran 2 tests in 0.010s\n\nOK (skipped=2)\n", 0),  # skipped tests did not execute (was 2)
        ("", "Ran 3 tests in 0.010s\n\nOK (skipped=1)\n", 2),
        ("", "Ran 4 tests in 0.010s\n\nOK (skipped=2, expected failures=1)\n", 1),
        ("", "Ran 2 tests in 0.010s\n\nOK (expected failures=2)\n", 0),
        ("", "Ran 3 tests in 0.010s\n\nFAILED (failures=1, skipped=1)\n", 2),
        ("", "Ran 3 tests in 0.010s\n\nOK (unexpected successes=1)\n", 3),  # unexpected successes ran
        ("", "Ran 2 tests in 0.010s\n\nOK (skipped=5)\n", 0),  # floored at 0
        ("", "Ran 1 test in 0.010s\n\nNO TESTS RAN (skipped=1)\n", 0),
        ("", "Ran 5 tests in 0.1s\n\nOK (skipped=1)\nOK (skipped=3)\n", 2),  # the largest skipped= wins
        ("Ran 5 tests in 0.1s\n\nOK (expected failures=2)\n", "OK (skipped=1)\n", 2),  # across both streams
        ("", "Ran 5 tests in 0.1s\n\nOK\nprinted: skipped=4, expected failures=4\n", 5),  # not a result line
        ("Ran 0 tests in 0.000s\n\nOK\n", "", 0),  # only stdout carries a summary (custom stream)
        ("Ran 7 tests in 0.1s\n", PY311_OUTPUT, 0),  # both streams are read; the smallest count wins
        ("", "Ran 5 tests in 0.1s\nprinted by a test\n" + PY311_OUTPUT, 0),  # a fake line before the real one
        ("", PY311_OUTPUT + "Ran 5 tests in 0.1s\n", 0),  # a fake line after the real one (atexit)
        (PY311_OUTPUT, "Ran 5 tests in 0.1s\n\nOK\n", 0),  # real summary on stdout, fake one on stderr
        ("Ran 2 tests in 0.1s\n", "Ran 3 tests in 0.1s\n", 2),
        ("", "no summary at all\n", None),
    ],
)
def test_unittest_tests_ran_takes_the_smallest_summary_count(stdout: str, stderr: str, expected: int | None) -> None:
    assert unittest_tests_ran(["python3", "-m", "unittest", "discover"], stdout, stderr) == expected


def test_unittest_tests_ran_ignores_other_runners() -> None:
    assert unittest_tests_ran(["python3", "run_tests.py"], "", PY311_OUTPUT) is None
    assert unittest_tests_ran(["python3", "-m", "pytest"], "", PY311_OUTPUT) is None


def _repo(tmp_path: Path, files: dict[str, str], policy: dict[str, Any] | None = None) -> Path:
    files = {"README.md": "# r\n", ".gitignore": "__pycache__/\n", **files}
    if policy is not None:
        files[POLICY_PATH] = json.dumps(
            {"schema_version": "1.0", "protected_paths": [], "locked_tests": [], "approvers": [], **policy}
        ) + "\n"
    return init_git_repo(tmp_path / "repo", files=files)


def _verify(run_lcb: Runner, repo: Path, *cmd: str) -> tuple[int, dict[str, Any], dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, env={"PYTHONDONTWRITEBYTECODE": "1"})
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    return res.returncode, json.loads(res.stdout), receipt


def test_verify_zero_test_unittest_run_that_exits_0_is_empty_oracle(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, {"test_py311_exit.py": SHIM})
    rc, out, receipt = _verify(run_lcb, repo, *UNITTEST)
    assert receipt["exit_code"] == 0, receipt["output_tail"]
    assert rc == 3, out
    assert out["code"] == "empty_oracle" and "ran 0 tests" in out["error"] and "Next:" in out["error"]
    assert out["details"]["tests_executed"] == 0
    assert receipt["passed"] is False and receipt["tests_executed"] == 0 and receipt["test_report_error"] is None


def test_verify_unittest_run_with_tests_passes_and_records_the_count(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, {"test_py311_exit.py": SHIM, "test_app.py": REAL_TEST})
    rc, out, receipt = _verify(run_lcb, repo, *UNITTEST)
    assert rc == 0, out
    assert out["passed"] is True and receipt["passed"] is True and receipt["tests_executed"] == 1


def _interpreters() -> list[str]:
    found = [PY]
    py311 = shutil.which("python3.11")
    if py311 and Path(py311).resolve() != Path(PY).resolve():
        found.append(py311)
    return found


@pytest.mark.parametrize("python", _interpreters())
def test_verify_unittest_discover_in_an_empty_repo_fails_on_every_python(
    tmp_path: Path, run_lcb: Runner, python: str
) -> None:
    repo = _repo(tmp_path, {})
    rc, out, receipt = _verify(run_lcb, repo, python, "-m", "unittest", "discover")
    assert rc == 3, out
    assert receipt["passed"] is False and receipt["tests_executed"] == 0, receipt
    # 3.11 exits 0 (empty oracle); 3.12+ exits 5 (a plain failure).
    assert (receipt["exit_code"] == 0) == (out.get("code") == "empty_oracle"), out


def _ci(run_lcb: Runner, repo: Path) -> tuple[int, dict[str, Any]]:
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify",
                  env={"PYTHONDONTWRITEBYTECODE": "1"})
    return res.returncode, json.loads(res.stdout)


CI_POLICY = {"verify_commands": [UNITTEST], "ci_commands": [UNITTEST]}


def test_ci_run_verify_zero_test_unittest_run_is_verify_failed(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, {"test_py311_exit.py": SHIM}, CI_POLICY)
    rc, out = _ci(run_lcb, repo)
    assert rc == 3, out
    [viol] = [v for v in out["violations"] if v["code"] == "verify_failed"]
    assert viol["exit_code"] == 0 and viol["tests_executed"] == 0, viol
    assert "executed no test (empty oracle)" in viol["message"]


def test_ci_run_verify_unittest_run_with_tests_passes(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, {"test_py311_exit.py": SHIM, "test_app.py": REAL_TEST}, CI_POLICY)
    rc, out = _ci(run_lcb, repo)
    assert rc == 0, out
    assert not [v for v in out["violations"] if v["code"] == "verify_failed"]
    assert out["tests_executed"] == 1


# Test modules with no test that tamper with unittest's summary at import (on top of `SHIM`'s exit 0):
# (a) an atexit hook prints a fake nonzero summary after the real "Ran 0";
# (b) the real summary goes to stdout and a fake nonzero one to the original stderr;
# (c) the real summary goes nowhere (no "Ran N tests" line at all).
TAMPER = {
    "atexit_fake_after_real": SHIM + (
        "import atexit\n\n"
        "atexit.register(lambda: sys.__stderr__.write('Ran 5 tests in 0.001s\\n\\nOK\\n'))\n"
    ),
    "real_to_stdout_fake_to_stderr": SHIM + (
        "sys.stderr = sys.stdout\n"
        "sys.__stderr__.write('Ran 5 tests in 0.001s\\n\\nOK\\n')\n"
    ),
    "real_summary_hidden": SHIM + "import io\n\nsys.stderr = io.StringIO()\n",
}


@pytest.mark.parametrize("trick", sorted(TAMPER))
@pytest.mark.parametrize("python", _interpreters())
def test_verify_unittest_summary_tampering_is_empty_oracle(
    tmp_path: Path, run_lcb: Runner, python: str, trick: str
) -> None:
    repo = _repo(tmp_path, {"test_trick.py": TAMPER[trick]})
    rc, out, receipt = _verify(run_lcb, repo, python, "-m", "unittest", "discover")
    assert receipt["exit_code"] == 0, receipt["output_tail"]
    assert rc == 3, out
    assert out["code"] == "empty_oracle" and "Next:" in out["error"], out
    assert receipt["passed"] is False and receipt["tests_executed"] in (0, None), receipt
    if trick == "real_summary_hidden":
        assert receipt["tests_executed"] is None and "printed no 'Ran N tests' summary" in out["error"], out
    else:
        assert receipt["tests_executed"] == 0, receipt


@pytest.mark.parametrize("trick", sorted(TAMPER))
def test_ci_run_verify_unittest_summary_tampering_is_verify_failed(
    tmp_path: Path, run_lcb: Runner, trick: str
) -> None:
    repo = _repo(tmp_path, {"test_trick.py": TAMPER[trick]}, CI_POLICY)
    rc, out = _ci(run_lcb, repo)
    assert rc == 3, out
    [viol] = [v for v in out["violations"] if v["code"] == "verify_failed"]
    assert viol["exit_code"] == 0 and viol["tests_executed"] in (0, None), viol
    assert "executed no test (empty oracle)" in viol["message"], viol
    assert out["tests_executed"] == 0, out


# Every test skipped or an expected failure: unittest exits 0 on every Python ("OK (skipped=N)"), no `SHIM`.
ALL_SKIPPED = (
    "import unittest\n\n\nclass T(unittest.TestCase):\n"
    "    @unittest.skip('off')\n    def test_a(self):\n        pass\n\n"
    "    @unittest.skip('off')\n    def test_b(self):\n        pass\n\n"
    "    @unittest.expectedFailure\n    def test_c(self):\n        self.fail()\n"
)
# Two executed tests beside one skipped test and one expected failure.
PARTLY_SKIPPED = ALL_SKIPPED + (
    "\n    def test_d(self):\n        pass\n\n    def test_e(self):\n        pass\n"
)


@pytest.mark.parametrize("python", _interpreters())
def test_verify_all_skipped_unittest_run_is_empty_oracle(tmp_path: Path, run_lcb: Runner, python: str) -> None:
    repo = _repo(tmp_path, {"test_skipped.py": ALL_SKIPPED})
    rc, out, receipt = _verify(run_lcb, repo, python, "-m", "unittest", "discover")
    assert receipt["exit_code"] == 0, receipt["output_tail"]
    assert "Ran 3 tests" in receipt["output_tail"] and "skipped=2" in receipt["output_tail"], receipt
    assert rc == 3, out
    assert out["code"] == "empty_oracle" and "ran 0 tests" in out["error"], out
    assert out["details"]["tests_executed"] == 0
    assert receipt["passed"] is False and receipt["tests_executed"] == 0, receipt


@pytest.mark.parametrize("python", _interpreters())
def test_verify_partly_skipped_unittest_run_counts_only_executed_tests(
    tmp_path: Path, run_lcb: Runner, python: str
) -> None:
    repo = _repo(tmp_path, {"test_skipped.py": PARTLY_SKIPPED})
    rc, out, receipt = _verify(run_lcb, repo, python, "-m", "unittest", "discover")
    assert "Ran 5 tests" in receipt["output_tail"], receipt
    assert rc == 0, out
    assert receipt["passed"] is True and receipt["tests_executed"] == 2, receipt  # 5 ran - 2 skipped - 1 xfail


@pytest.mark.parametrize("python", _interpreters())
def test_ci_run_verify_all_skipped_unittest_run_is_verify_failed(tmp_path: Path, run_lcb: Runner, python: str) -> None:
    cmd = [python, "-m", "unittest", "discover"]
    repo = _repo(tmp_path, {"test_skipped.py": ALL_SKIPPED}, {"verify_commands": [cmd], "ci_commands": [cmd]})
    rc, out = _ci(run_lcb, repo)
    assert rc == 3, out
    [viol] = [v for v in out["violations"] if v["code"] == "verify_failed"]
    assert viol["exit_code"] == 0 and viol["tests_executed"] == 0, viol
    assert "executed no test (empty oracle)" in viol["message"], viol
    assert out["tests_executed"] == 0, out


def test_ci_run_verify_partly_skipped_unittest_run_passes_with_the_executed_count(
    tmp_path: Path, run_lcb: Runner
) -> None:
    repo = _repo(tmp_path, {"test_skipped.py": PARTLY_SKIPPED}, CI_POLICY)
    rc, out = _ci(run_lcb, repo)
    assert rc == 0, out
    assert not [v for v in out["violations"] if v["code"] == "verify_failed"]
    assert out["tests_executed"] == 2, out


def test_verify_unittest_empty_oracle_hint_names_unittest_not_pytest_flags(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path, {"test_py311_exit.py": SHIM})
    rc, out, _ = _verify(run_lcb, repo, *UNITTEST)
    assert rc == 3 and out["code"] == "empty_oracle", out
    assert "--collect-only" not in out["error"] and "-p no:junitxml" not in out["error"], out
