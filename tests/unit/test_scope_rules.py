"""Unit tests for P11.U1 `scope_rules`: scope validation, the one command matcher and the oracle rule."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from conftest import init_git_repo
from lib.git_ops import EXIT_CLI_ERROR, LcbError
from lib.scope_rules import commands_match, executed_test_files, oracle_problem, validate_scope

FILES = {
    "src/app.py": "x = 1\n",
    "tests/test_app.py": "def test_x():\n    pass\n",
    "tests/test_other.py": "def test_y():\n    pass\n",
}


def _scope(**fields: Any) -> dict[str, Any]:
    scope = {
        "lane": "direct",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "max_nontest_files": 10,
        "base_ref": "HEAD",
        "verification_cmd": None,
    }
    scope.update(fields)
    return scope


def _receipt(**fields: Any) -> dict[str, Any]:
    receipt = {"cmd": ["pytest", "-q"], "tests_executed": 2, "executed_test_files": ["tests/test_app.py"]}
    receipt.update(fields)
    return receipt


@pytest.mark.parametrize(
    ("field", "value"),
    [("lane", "stop-for-human"), ("lane", "Direct"), ("lane", None), ("max_nontest_files", -1)],
)
def test_validate_scope_enforces_the_schema_enum_and_minimum(field: str, value: Any) -> None:
    with pytest.raises(LcbError) as caught:
        validate_scope(_scope(**{field: value}))
    assert (caught.value.exit_code, caught.value.code) == (EXIT_CLI_ERROR, "invalid_scope")
    assert caught.value.details == {"field": field, "value": value}


def test_validate_scope_accepts_every_schema_lane_and_a_zero_cap() -> None:
    for lane in ("direct", "plan", "wave", "stop_for_human"):
        assert validate_scope(_scope(lane=lane, max_nontest_files=0))["lane"] == lane
    with pytest.raises(LcbError) as caught:
        validate_scope({"lane": "direct"})
    assert caught.value.code == "invalid_scope"
    assert "allowed_paths" in caught.value.details["missing"]


@pytest.mark.parametrize(
    "receipt_cmd",
    [
        "pytest -q tests",
        ["pytest", "-q", "tests"],
        ["bash", "-c", "pytest -q tests"],
        ["sh", "-c", " pytest -q tests "],
    ],
)
def test_commands_match_accepts_the_same_command(receipt_cmd: Any) -> None:
    assert commands_match(receipt_cmd, "pytest -q tests")


@pytest.mark.parametrize(
    "receipt_cmd",
    [
        "pytest -q",
        ["pytest", "-q"],
        ["bash", "-c", "pytest -q"],
        ["bash", "-lc", "pytest -q tests"],
        ["zsh", "-c", "pytest -q tests"],
        None,
    ],
)
def test_commands_match_refuses_another_command(receipt_cmd: Any) -> None:
    assert not commands_match(receipt_cmd, "pytest -q tests")


def test_commands_match_without_a_scope_command_accepts_anything() -> None:
    assert commands_match(["true"], None)
    assert commands_match(["true"], "  ")


def test_executed_test_files_maps_classnames_to_existing_files(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    cases = {
        ("", "tests.test_app", "test_x"),
        ("", "tests.test_other.TestThing", "test_y"),
        ("", "tests.test_missing", "test_z"),
        ("", "", "test_w"),
    }
    assert executed_test_files(repo, cases) == ["tests/test_app.py", "tests/test_other.py"]


def test_oracle_problem_with_verification_cmd_only_matches_the_command(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(verification_cmd="pytest -q", locked_test_paths=["tests/test_other.py"])
    assert oracle_problem(repo, _receipt(tests_executed=None), scope) is None
    problem = oracle_problem(repo, _receipt(cmd=["true"]), scope)
    assert problem is not None and "does not match" in problem


@pytest.mark.parametrize("executed", [None, 0, True, "3"])
def test_oracle_problem_needs_a_counted_test_without_verification_cmd(tmp_path: Path, executed: Any) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    problem = oracle_problem(repo, _receipt(tests_executed=executed), _scope())
    assert problem is not None and "executed no test" in problem


def test_oracle_problem_needs_every_tracked_locked_file_executed(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(locked_test_paths=["tests/test_*.py", "tests/test_untracked.py"])
    (repo / "tests" / "test_untracked.py").write_text("def test_u():\n    pass\n", encoding="utf-8")
    problem = oracle_problem(repo, _receipt(), scope)
    assert problem is not None and "tests/test_other.py" in problem and "tests/test_untracked.py" not in problem
    assert oracle_problem(repo, _receipt(executed_test_files=None), scope) is not None
    both = ["tests/test_app.py", "tests/test_other.py"]
    assert oracle_problem(repo, _receipt(executed_test_files=both), scope) is None
    (repo / "tests" / "test_other.py").unlink()  # a locked file deleted from the working tree is not required
    assert oracle_problem(repo, _receipt(), scope) is None
