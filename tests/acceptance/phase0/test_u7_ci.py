"""P0.U7: CI mode reads policy from the base commit, guards locked/protected paths, runs the oracle."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from p0_helpers import (
    LCB_ROOT,
    commit_all,
    git,
    lcb,
    make_repo,
    policy,
    violation_codes,
    write,
)


@pytest.fixture
def base(tmp_path: Path) -> tuple[Path, str]:
    repo = make_repo(tmp_path, with_policy=policy())
    sha = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "-b", "change")
    return repo, sha


def _ci(repo: Path, base_sha: str) -> tuple[int, dict]:
    return lcb(repo, "guard", "--mode", "ci", "--base-ref", base_sha, "--run-verify")


def test_clean_change_passes(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, "src/app.py", "def f():\n    # same behavior\n    return 1\n")
    commit_all(repo, "refactor")
    rc, out = _ci(repo, sha)
    assert rc == 0, out


def test_locked_test_change_fails(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, "tests/test_app.py", "def test_f():\n    assert True\n")
    commit_all(repo, "weaken test")
    rc, out = _ci(repo, sha)
    assert rc == 3, out
    assert "locked_test_modified" in violation_codes(out), out


def test_protected_path_change_fails(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, "migrations/001.sql", "drop table t;\n")
    commit_all(repo, "drop")
    rc, out = _ci(repo, sha)
    assert rc == 3, out
    assert "protected_path_modified" in violation_codes(out), out


def test_policy_change_fails_and_base_policy_still_applies(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, ".lcb-policy.json", json.dumps(policy(locked_tests=[], protected_paths=[])) + "\n")
    write(repo, "tests/test_app.py", "def test_f():\n    assert True\n")
    commit_all(repo, "loosen policy")
    rc, out = _ci(repo, sha)
    assert rc == 3, out
    assert {"policy_modified", "locked_test_modified"} <= violation_codes(out), out


def test_failing_oracle_fails(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(repo, "src/app.py", "def f():\n    return 2\n")
    commit_all(repo, "break")
    rc, out = _ci(repo, sha)
    assert rc == 3, out
    assert "verify_failed" in violation_codes(out), out


def test_shipped_workflow_runs_the_oracle() -> None:
    text = (LCB_ROOT / "adapters" / "github-actions" / "lcb-guard.yml").read_text(encoding="utf-8")
    assert "--run-verify" in text
    assert "--no-require-verify" not in text


def test_deselected_locked_test_fails(base: tuple[Path, str]) -> None:
    repo, sha = base
    write(
        repo,
        "tests/conftest.py",
        "def pytest_collection_modifyitems(config, items):\n"
        '    items[:] = [i for i in items if "test_app" not in i.nodeid]\n',
    )
    write(repo, "tests/test_other.py", "def test_other():\n    assert True\n")
    commit_all(repo, "deselect the locked test")
    rc, out = _ci(repo, sha)
    assert rc == 3, out
    assert "locked_tests_not_run" in violation_codes(out), out
