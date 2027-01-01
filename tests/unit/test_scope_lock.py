"""Unit tests for the P0.U4 scope lock: re-triage cannot lift or widen an active scope; `scope release`."""

from __future__ import annotations

import json
import shutil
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
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}
SCOPE = Path(".lcb") / "scope.json"
RECEIPT = Path(".lcb") / "verify_receipt.json"


def _repo(tmp_path: Path, *, policy: bool = True) -> Path:
    files = {"README.md": "# r\n", "src/app.py": "x = 1\n", "migrations/001.sql": "create table t (id int);\n"}
    if policy:
        files[".lcb-policy.json"] = json.dumps(POLICY) + "\n"
    return init_git_repo(tmp_path / "repo", files=files)


def _write_scope(repo: Path, *, allowed: list[str], lane: str = "direct") -> None:
    data = {
        "schema_version": "1.0",
        "allowed_paths": allowed,
        "locked_test_paths": [],
        "locked_tests_base_ref": None,
        "lane": lane,
        "base_ref": head_sha(repo),
        "verification_cmd": "pytest",
        "created_at": "2026-12-01T00:00:00Z",
        "stop_criteria_triggered": [],
        "wave_id": None,
    }
    (repo / SCOPE).parent.mkdir(parents=True, exist_ok=True)
    (repo / SCOPE).write_text(json.dumps(data) + "\n", encoding="utf-8")


def _lcb(run_lcb: Runner, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def _triage(run_lcb: Runner, repo: Path, targets: list[str], *extra: str) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", *targets, "--verification-cmd", "pytest", *extra)


@pytest.mark.parametrize(
    ("targets", "new", "allowed"),
    [
        (["src/app.py"], ["src/**"], True),  # equals a current pattern
        (["src/app.py"], ["src/app.py"], True),  # existing file the current glob matches
        (["src/new.py"], ["src/new.py"], True),  # planned target the current glob matches
        (["src/app.py"], ["src/new.py"], False),  # neither an existing file nor a target
        (["src/app.py"], ["src/*.py"], False),  # a narrower-looking glob is still widening
        (["src/app.py"], ["src/none/**"], False),  # a glob that matches no file today
        (["src/app.py"], ["src"], False),  # a directory is not a file
        (["src/app.py"], ["README.md"], False),  # existing file outside the current scope
    ],
)
def test_retriage_subset_rule(tmp_path: Path, run_lcb: Runner, targets: list[str], new: list[str], allowed: bool) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, allowed=["src/**"])
    before = (repo / SCOPE).read_bytes()
    rc, out = _triage(run_lcb, repo, targets, "--allowed-paths", *new)
    if allowed:
        assert rc == EXIT_OK, out
        assert json.loads((repo / SCOPE).read_text(encoding="utf-8"))["allowed_paths"] == new
    else:
        assert rc == EXIT_POLICY_FAIL, out
        assert out["code"] == "scope_widening_blocked"
        assert out["details"]["widening"] == new
        assert (repo / SCOPE).read_bytes() == before


@pytest.mark.parametrize(
    ("current", "targets", "new"),
    [
        (["src/*"], ["src/newdir"], ["src/newdir"]),  # planned dir: the literal would open src/newdir/**
        (["src/*"], ["src/newdir"], None),  # same through the default allowed_paths
        (["src/*.py"], ["src/app.py"], ["src/app.py"]),  # would open src/app.py/** after rm + mkdir
    ],
)
def test_literal_under_non_recursive_glob_is_widening(
    tmp_path: Path, run_lcb: Runner, current: list[str], targets: list[str], new: list[str] | None
) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, allowed=current)
    before = (repo / SCOPE).read_bytes()
    extra = ["--allowed-paths", *new] if new is not None else []
    rc, out = _triage(run_lcb, repo, targets, *extra)
    assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out
    assert (repo / SCOPE).read_bytes() == before


def test_release_sees_edits_hidden_by_update_index(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, allowed=["src/**"])
    for flag in ("--assume-unchanged", "--skip-worktree"):
        (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
        git_run(repo, "update-index", flag, "src/app.py")
        assert git_run(repo, "status", "--porcelain").stdout == "?? .lcb/\n"
        rc, out = _lcb(run_lcb, repo, "scope", "release")
        assert (rc, out.get("code")) == (EXIT_POLICY_FAIL, "release_requires_clean_tree"), (flag, out)
        assert out["details"]["paths"] == ["src/app.py"]
        (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")
        rc, out = _lcb(run_lcb, repo, "scope", "release")
        assert rc == EXIT_OK, (flag, out)  # flag set but content matches HEAD: clean
        git_run(repo, "update-index", flag.replace("--", "--no-"), "src/app.py")
        _write_scope(repo, allowed=["src/**"])


def test_legacy_repo_retriage_is_locked_like_a_policy_repo(tmp_path: Path, run_lcb: Runner) -> None:
    """D1 (P11.U1): an active scope locks re-triage without a policy too."""
    repo = _repo(tmp_path, policy=False)
    _write_scope(repo, allowed=["src/app.py"])
    rc, out = _triage(run_lcb, repo, ["src/app.py"], "--allowed-paths", "**")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out


def _old_stop(repo: Path, **fields: Any) -> None:
    """The scope an older version wrote when triage stopped, and its record when a policy is committed."""
    _write_scope(repo, allowed=[], lane="stop_for_human")
    data = json.loads((repo / SCOPE).read_text(encoding="utf-8"))
    data.update({"stop_criteria_triggered": ["missing_oracle"], "targets": ["migrations/001.sql"], **fields})
    (repo / SCOPE).write_text(json.dumps(data) + "\n", encoding="utf-8")
    if (repo / ".lcb-policy.json").exists():
        record = repo / ".git" / "lcb" / "scope.json"
        record.parent.mkdir()
        record.write_bytes((repo / SCOPE).read_bytes())


def _hook_write(run_lcb: Runner, repo: Path, rel: str) -> tuple[str, str]:
    payload = {"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel}}
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=json.dumps(payload))
    spec = json.loads(res.stdout)["hookSpecificOutput"]
    return spec["permissionDecision"], spec.get("permissionDecisionReason", "")


@pytest.mark.parametrize("policy", [True, False])
def test_an_old_stopped_scope_refuses_writes_and_releases(tmp_path: Path, run_lcb: Runner, policy: bool) -> None:
    repo = _repo(tmp_path, policy=policy)
    _old_stop(repo)
    decision, reason = _hook_write(run_lcb, repo, "src/app.py")
    assert decision == "deny" and "outside allowed_paths" in reason, reason
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, repo, "guard")
    assert rc == EXIT_POLICY_FAIL and {v["code"] for v in out["violations"]} == {"out_of_scope"}, out
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "release_requires_clean_tree"), out
    git_run(repo, "checkout", "--", "src/app.py")
    (repo / RECEIPT).write_text("{}\n", encoding="utf-8")
    assert _lcb(run_lcb, repo, "guard")[0] == EXIT_OK  # the old receipt and the old lane break nothing
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK and out["released"] is True, out
    assert not (repo / SCOPE).exists() and not (repo / ".git" / "lcb").exists()


@pytest.mark.parametrize("policy", [True, False])
def test_triage_may_replace_an_old_stopped_scope_but_not_loosen_it(
    tmp_path: Path, run_lcb: Runner, policy: bool
) -> None:
    repo = _repo(tmp_path, policy=policy)
    _old_stop(repo, locked_test_paths=["tests/**"])
    before = (repo / SCOPE).read_bytes()
    rc, out = _triage(run_lcb, repo, ["src/app.py"], "--locked-tests")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_widening_blocked"), out
    assert (repo / SCOPE).read_bytes() == before
    rc, out = _triage(run_lcb, repo, ["src/app.py"], "--allowed-paths", "src/**")
    assert rc == EXIT_OK and out["lane"] == "direct", out
    assert out["scope"]["locked_test_paths"] == ["tests/**"], out
    assert _hook_write(run_lcb, repo, "src/app.py")[0] == "allow"


def test_an_old_approval_field_opens_no_protected_path(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    target = "migrations/001.sql"
    _old_stop(repo, lane="direct", allowed_paths=[target], targets=[target],
              approval={"tag": "lcb-approve/ok", "id": "0" * 64, "tag_object": "0" * 40, "targets": [target]})
    assert _lcb(run_lcb, repo, "guard")[0] == EXIT_OK
    decision, reason = _hook_write(run_lcb, repo, target)
    assert decision == "deny" and "protected" in reason and "a human makes this change" in reason, reason


def test_dry_run_is_not_blocked_by_a_locked_scope(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, allowed=[], lane="stop_for_human")
    before = (repo / SCOPE).read_bytes()
    rc, out = _triage(run_lcb, repo, ["migrations/001.sql"], "--dry-run")
    assert rc == EXIT_OK and "public_api_or_migration_seam" in out["stop_criteria_triggered"], out
    rc, out = _triage(run_lcb, repo, ["src/app.py"], "--allowed-paths", "**", "--dry-run")
    assert rc == EXIT_OK, out
    assert (repo / SCOPE).read_bytes() == before


def test_unreadable_scope_with_policy_fails_closed(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    (repo / SCOPE).parent.mkdir(parents=True)
    (repo / SCOPE).write_text("{not json", encoding="utf-8")
    rc, out = _triage(run_lcb, repo, ["src/app.py"], "--allowed-paths", "**")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_locked"), out
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_locked"), out
    assert (repo / SCOPE).read_text(encoding="utf-8") == "{not json"


def test_placeholder_hint_names_the_command_that_hit_it(tmp_path: Path, run_lcb: Runner) -> None:
    """CU-20/L160: over a sandbox placeholder at <git-dir>/lcb/, `scope lock-tests` says so, not `triage`."""
    repo = _repo(tmp_path)
    rc, out = _triage(run_lcb, repo, ["src/app.py"])
    assert rc == EXIT_OK, out
    record = Path(git_run(repo, "rev-parse", "--absolute-git-dir").stdout.strip()) / "lcb"
    shutil.rmtree(record)
    record.touch()  # what the host sees at the denied path while a sandboxed command runs
    rc, out = _lcb(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_record_placeholder"), out
    assert "run the same scope lock-tests again" in out["error"], out
    assert record.read_bytes() == b"" and (repo / SCOPE).is_file()  # nothing was published over it
    rc, out = _triage(run_lcb, repo, ["src/app.py"])
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "scope_record_placeholder"), out
    assert "run the same triage again" in out["error"], out


def test_release_without_scope_is_a_noop(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK, out
    assert out["released"] is False and out["removed"] == []


def test_release_checks_tracked_files_only(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, allowed=["src/**"])
    (repo / RECEIPT).write_text("{}\n", encoding="utf-8")

    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    git_run(repo, "add", "src/app.py")
    (repo / "src" / "app.py").write_text("x = 1\n", encoding="utf-8")  # staged change remains
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert (rc, out["code"]) == (EXIT_POLICY_FAIL, "release_requires_clean_tree"), out
    assert out["details"]["paths"] == ["src/app.py"]

    git_run(repo, "reset", "-q", "src/app.py")
    (repo / "src" / "untracked.py").write_text("y = 1\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK, out
    assert out["removed"] == [".lcb/scope.json", ".lcb/verify_receipt.json"]
    assert not (repo / SCOPE).exists() and not (repo / RECEIPT).exists()


def test_release_unlinks_a_symlinked_receipt_not_its_target(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _write_scope(repo, allowed=["src/**"])
    (repo / RECEIPT).symlink_to(repo / "src" / "app.py")
    rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert rc == EXIT_OK, out
    assert not (repo / RECEIPT).is_symlink()
    assert (repo / "src" / "app.py").read_text(encoding="utf-8") == "x = 1\n"
