"""The guard must check every possible working directory or explicitly refuse the line."""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["python3", "-m", "pytest"]],
    "ci_commands": [["python3", "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
SCOPE = {
    "lane": "plan",
    "locked_test_paths": [],
    "allowed_paths": ["src/**"],
    "max_nontest_files": 10,
    "tampered": None,
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    files = {f"src/d{i}/file": "test" for i in range(17)}
    files["migrations/001.sql"] = "test"
    return init_git_repo(tmp_path / "guard repo", files=files)


def check(repo: Path, line: str, scope, policy=POLICY) -> str | None:
    # No shell execution, only the same proposed-write check as the hook.
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write,
    )


def changes(repo: Path, count: int) -> list[str]:
    # Absolute destinations do not multiply when evaluated from an alternative cwd.
    paths = [repo / "src" / f"d{i}" for i in range(count)]
    assert len({p.resolve(strict=True) for p in paths}) == count
    return [shlex.join(["builtin", "cd", str(p)]) for p in paths]


@pytest.mark.parametrize("scope", [None, SCOPE])
def test_seventeenth_distinct_cwd_refuses_the_line(repo: Path, scope) -> None:
    reason = check(repo, "; ".join([*changes(repo, 17), "true"]), scope)
    assert reason is not None
    assert "16" in reason and "Next:" in reason


@pytest.mark.parametrize("scope", [None, SCOPE])
def test_sixteen_and_normalized_duplicates_stay_allowed(repo: Path, scope) -> None:
    cds = changes(repo, 16)
    alias = shlex.join(["builtin", "cd", str(repo / "src/d1/../d15")])
    assert check(repo, "; ".join([*cds, cds[-1], alias, "true"]), scope) is None


@pytest.mark.parametrize("scope", [None, SCOPE])
def test_resolved_cd_collapses_prior_alternatives(repo: Path, scope) -> None:
    cds = changes(repo, 17)
    cd = shlex.join(["cd", str(repo / "src")])
    assert check(repo, "; ".join([*cds[:16], cd, cds[16], "true"]), scope) is None


def test_no_scope_or_policy_and_existing_denial(repo: Path) -> None:
    assert check(repo, "; ".join(changes(repo, 17)), None, None) is None
    refusal = check(repo, "rm migrations/001.sql", SCOPE)
    assert refusal and "migrations/001.sql" in refusal
    assert check(repo, "rm migrations/001.sql; " + "; ".join(changes(repo, 17)), SCOPE) == refusal


def test_overflow_is_sticky_even_after_later_convergence(repo: Path) -> None:
    cd = shlex.join(["cd", str(repo / "src")])
    reason = check(repo, "; ".join([*changes(repo, 17), cd, "true"]), SCOPE)
    assert reason and "16" in reason


def test_a_nested_overflow_reaches_the_outer_command(repo: Path) -> None:
    # An inner shell shares the parent's work budget. No actual command is run.
    script = " & ".join([*changes(repo, 17), "true"])
    line = shlex.join(["sh", "-c", script])
    reason = check(repo, line, SCOPE)
    assert reason and "16" in reason and "alternative working directories" in reason
