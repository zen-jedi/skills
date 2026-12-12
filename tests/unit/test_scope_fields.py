"""Unit tests for P0.U9: re-triage and `scope lock-tests` cannot loosen the other fields of an active scope."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib.git_ops import EXIT_OK, EXIT_POLICY_FAIL, head_sha

Runner = Callable[..., subprocess.CompletedProcess[str]]
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["pytest"]],
    "ci_commands": [["pytest"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}
SCOPE = Path(".lcb") / "scope.json"
FILES = {"README.md": "# r\n", "src/app.py": "x = 1\n", "tests/test_app.py": "def test_x():\n    pass\n"}


def _repo(tmp_path: Path, *, policy: bool = True) -> Path:
    files = dict(FILES)
    if policy:
        files[".lcb-policy.json"] = json.dumps(POLICY) + "\n"
    return init_git_repo(tmp_path / "repo", files=files)


def _write_scope(repo: Path, **fields: Any) -> None:
    data = {
        "schema_version": "1.0",
        "allowed_paths": ["src/**"],
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "max_nontest_files": 10,
        "lane": "direct",
        "base_ref": head_sha(repo),
        "verification_cmd": "pytest",
        "created_at": "2026-12-01T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
        **fields,
    }
    (repo / SCOPE).parent.mkdir(parents=True, exist_ok=True)
    (repo / SCOPE).write_text(json.dumps(data) + "\n", encoding="utf-8")


def _lcb(run_lcb: Runner, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _retriage(run_lcb: Runner, repo: Path, *extra: str) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", *extra)


def _scope(repo: Path) -> dict[str, Any]:
    return json.loads((repo / SCOPE).read_text(encoding="utf-8"))


def _commit(repo: Path, rel: str, text: str) -> str:
    (repo / rel).write_text(text, encoding="utf-8")
    git_run(repo, "add", "--", rel)
    git_run(repo, "commit", "-q", "-m", f"edit {rel}")
    return head_sha(repo) or ""


def test_adding_locked_paths_and_lowering_cap_are_allowed(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, locked_test_paths=["tests/test_app.py"], max_nontest_files=5)
    rc, out = _retriage(run_lcb, repo, "--locked-tests", "tests/test_app.py", "tests/test_new.py",
                        "--max-nontest-files", "4")
    assert rc == EXIT_OK, out
    scope = _scope(repo)
    assert scope["locked_test_paths"] == ["tests/test_app.py", "tests/test_new.py"]
    assert scope["max_nontest_files"] == 4


@pytest.mark.parametrize("policy", [True, False], ids=["policy", "no_policy"])
@pytest.mark.parametrize("prior", [None, "", "   \n"], ids=["null", "empty", "blank"])
def test_setting_a_command_where_there_was_none_is_refused(
    tmp_path: Path, run_lcb: Runner, prior: Any, policy: bool
) -> None:
    """F9: a missing or blank effective command is the null mode; an active scope cannot leave it, with
    or without a policy (the no-policy case uses `python -m pytest`, the policy case the allowed `pytest`)."""
    repo = _repo(tmp_path, policy=policy)
    _write_scope(repo, verification_cmd=prior)
    before = (repo / SCOPE).read_bytes()
    cmd = "pytest" if policy else "python -m pytest"
    rc, out = _retriage(run_lcb, repo, "--verification-cmd", cmd)
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), (prior, policy, out)
    assert any("changes verification_cmd from None" in str(x) for x in out["details"]["loosened"]), out
    assert (repo / SCOPE).read_bytes() == before, "a refused re-triage must not rewrite the scope"


def test_omitted_command_keeps_the_null_mode(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, verification_cmd=None)
    rc, out = _retriage(run_lcb, repo)
    assert rc == EXIT_OK, out
    assert _scope(repo)["verification_cmd"] is None


def test_after_a_clean_release_any_policy_permitted_command_may_be_set(tmp_path: Path, run_lcb: Runner) -> None:
    """F9: release-then-set is the way out; the new scope is initial setup again."""
    repo = _repo(tmp_path)
    _write_scope(repo, verification_cmd=None)
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK, out
    rc, out = _retriage(run_lcb, repo, "--verification-cmd", "pytest -q")
    assert rc == EXIT_OK, out
    assert _scope(repo)["verification_cmd"] == "pytest -q"


def test_stopped_scope_still_needs_an_approval_to_set_a_command(tmp_path: Path, run_lcb: Runner) -> None:
    """F9 keeps the stopped lane's approval requirement: a set command cannot buy a lift without a signature."""
    repo = _repo(tmp_path, policy=False)
    _write_scope(repo, verification_cmd=None, lane="stop_for_human", allowed_paths=[])
    before = (repo / SCOPE).read_bytes()
    rc, out = _retriage(run_lcb, repo, "--verification-cmd", "pytest")
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_locked"), out
    assert (repo / SCOPE).read_bytes() == before


def test_cap_above_ten_counts_as_raising_a_cap_of_ten(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, max_nontest_files=10)
    rc, out = _retriage(run_lcb, repo, "--max-nontest-files", "50")
    assert (rc, out.get("code")) == (EXIT_OK, None), out  # both cap at 10: not a raise
    assert _scope(repo)["max_nontest_files"] == 10


def test_retriage_keeps_the_pinned_locked_base(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = head_sha(repo)
    _write_scope(repo, locked_test_paths=["tests/test_app.py"], locked_tests_base_ref=base)
    _commit(repo, "tests/test_app.py", "def test_x():\n    assert True\n")
    rc, out = _retriage(run_lcb, repo, "--base-ref", "HEAD")
    assert rc == EXIT_OK, out
    assert _scope(repo)["locked_tests_base_ref"] == base


def test_legacy_repo_retriage_keeps_omitted_fields(tmp_path: Path, run_lcb: Runner) -> None:
    """D1 (P11.U1): without a policy an active scope's fields carry over and cannot be loosened."""
    repo = _repo(tmp_path, policy=False)
    _write_scope(repo, locked_test_paths=["tests/test_app.py"], max_nontest_files=3)
    rc, out = _retriage(run_lcb, repo, "--verification-cmd", "other")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out
    rc, out = _retriage(run_lcb, repo)
    assert rc == EXIT_OK, out
    scope = _scope(repo)
    triple = (scope["locked_test_paths"], scope["max_nontest_files"], scope["verification_cmd"])
    assert triple == (["tests/test_app.py"], 3, "pytest")


def test_lock_tests_falls_back_to_scope_base_ref(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, locked_test_paths=["tests/**"], locked_tests_base_ref=None)
    _commit(repo, "tests/test_app.py", "def test_x():\n    assert True\n")
    before = (repo / SCOPE).read_bytes()
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out
    assert out["details"]["changed_locked_files"] == ["tests/test_app.py"]
    assert (repo / SCOPE).read_bytes() == before


def test_lock_tests_fails_closed_on_an_unresolvable_base(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, locked_test_paths=["tests/test_app.py"], locked_tests_base_ref="0" * 40)
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out


def test_legacy_lock_tests_moves_the_base_only_past_unchanged_locked_files(tmp_path: Path, run_lcb: Runner) -> None:
    """D1 (P11.U1): without a policy `lock-tests` cannot rebase onto an edited locked test either."""
    repo = _repo(tmp_path, policy=False)
    _write_scope(repo, locked_test_paths=["tests/test_app.py"], locked_tests_base_ref=head_sha(repo))
    before = (repo / SCOPE).read_bytes()
    _commit(repo, "tests/test_app.py", "def test_x():\n    assert True\n")
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out
    assert (repo / SCOPE).read_bytes() == before
    _write_scope(repo, locked_test_paths=["tests/test_app.py"], locked_tests_base_ref=head_sha(repo))
    new = _commit(repo, "src/app.py", "x = 3\n")
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    assert rc == EXIT_OK, out
    assert _scope(repo)["locked_tests_base_ref"] == new


def test_malformed_scope_fields_fail_closed(tmp_path: Path, run_lcb: Runner) -> None:
    for bad in ({"locked_test_paths": "tests/test_app.py"}, {"max_nontest_files": "3"}, {"verification_cmd": 1}):
        repo = _repo(tmp_path / str(len(list(tmp_path.iterdir()))))
        _write_scope(repo, **bad)
        before = (repo / SCOPE).read_bytes()
        rc, out = _retriage(run_lcb, repo)
        assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_locked"), (bad, out)
        assert (repo / SCOPE).read_bytes() == before
