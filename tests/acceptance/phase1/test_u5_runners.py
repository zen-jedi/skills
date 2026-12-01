"""P1.U5: `uv run` wrappers count as pytest, and CI reads test patterns from the base config."""

from __future__ import annotations

import shutil
from pathlib import Path

import p1_helpers as h
import pytest

FAKE_UV = '#!/bin/sh\nif [ "$1" = run ]; then shift; fi\nexec "$@"\n'


@pytest.fixture
def uv(tmp_path: Path) -> list[Path]:
    dirs = [h.fake_bin(tmp_path, "uv", FAKE_UV)]
    pytest_exe = shutil.which("pytest")
    if pytest_exe:
        dirs.append(Path(pytest_exe).parent)
    return dirs


def test_uv_run_python_m_pytest_is_counted(tmp_path: Path, uv: list[Path]) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy(verify_commands=[["uv", "run", *h.PYTEST]]))
    rc, out = h.lcb(repo, "verify", "--", "uv", "run", *h.PYTEST, "-q", "-p", "no:cacheprovider", "tests",
                    path_prefix=uv)
    assert rc == 0, out
    assert h.read_receipt(repo).get("tests_executed") == 1


def test_uv_run_pytest_counts_and_rejects_empty_oracle(tmp_path: Path, uv: list[Path]) -> None:
    if not shutil.which("pytest"):
        pytest.fail("a pytest executable must be on PATH")
    repo = h.make_repo(
        tmp_path,
        with_policy=h.policy(verify_commands=[["uv", "run", "pytest"]]),
        extra_files={"pytest.ini": "[pytest]\npythonpath = .\n"},
    )
    rc, out = h.lcb(repo, "verify", "--", "uv", "run", "pytest", "-q", "-p", "no:cacheprovider", "tests",
                    path_prefix=uv)
    assert rc == 0, out
    assert h.read_receipt(repo).get("tests_executed") == 1
    rc, out = h.lcb(repo, "verify", "--", "uv", "run", "pytest", "-p", "no:cacheprovider", "--collect-only",
                    "-q", "tests", path_prefix=uv)
    assert rc == 3, out
    assert out.get("code") == "empty_oracle", out


def test_ci_with_uv_runs_locked_tests(tmp_path: Path, uv: list[Path]) -> None:
    pol = h.policy(ci_commands=[["uv", "run", *h.PYTEST, "-q", "-p", "no:cacheprovider", "tests"]])
    repo = h.make_repo(tmp_path, with_policy=pol)
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    h.write(repo, "src/app.py", "def f():\n    # same\n    return 1\n")
    h.commit_all(repo, "refactor")
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify", path_prefix=uv)
    assert rc == 0, out


def test_ci_uses_base_python_files_pattern(tmp_path: Path) -> None:
    pol = h.policy(locked_tests=["tests/check_app.py"])
    repo = h.make_repo(
        tmp_path,
        with_policy=pol,
        extra_files={
            "pytest.ini": "[pytest]\npython_files = check_*.py test_*.py\n",
            "tests/check_app.py": "from src.app import f\n\n\ndef test_check_f():\n    assert f() == 1\n",
        },
    )
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    h.write(
        repo,
        "tests/conftest.py",
        "def pytest_collection_modifyitems(config, items):\n"
        '    items[:] = [i for i in items if "check_app" not in i.nodeid]\n',
    )
    h.commit_all(repo, "deselect the locked check file")
    rc, out = h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify")
    assert rc == 3, out
    assert "locked_tests_not_run" in h.violation_codes(out), out
