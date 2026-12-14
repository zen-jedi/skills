"""debt-w4 wave: the three FOLLOWUPS items fixed in this branch (lines 36, 249 and 250)."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo

sys.path.insert(0, str(Path(__file__).resolve().parent))
from lib.guard import _check_proposed_write  # noqa: E402
from lib.scope_rules import locked_files, oracle_problem  # noqa: E402

PYTEST = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]


def git_head(repo: Path) -> str:
    return git_run(repo, "rev-parse", "HEAD").stdout.strip()
FILES = {
    "README.md": "# fixture\n",
    "src/__init__.py": "",
    "src/app.py": "def f():\n    return 1\n",
    "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    "migrations/001.sql": "create table t (id int);\n",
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
    receipt = {
        "cmd": PYTEST,
        "tests_executed": 1,
        "executed_test_files": ["tests/test_app.py"],
        "executed_tests": ["tests/test_app.py::test_f"],
    }
    receipt.update(fields)
    return receipt


def _triage(run_lcb, repo: Path, *extra: str) -> None:
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", "tests/**", *extra,
    )
    assert res.returncode == 0, res.stdout + res.stderr


# --- FOLLOWUPS line 36: a Write to a file that already has another hard link is refused ----------------------


def _write_decision(root: Path, rel: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None) -> str | None:
    return _check_proposed_write(
        root, root, scope, rel, existing_nontest=set(), allow_external_memory=True, policy=policy
    )


def test_write_to_a_hardlinked_file_is_refused_under_a_scope(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    denial = _write_decision(repo, "src/x.sql", _scope(allowed_paths=["src/**", "migrations/**"]), None)
    assert denial is not None and "src/x.sql" in denial, denial
    assert "hard link" in denial and "Next:" in denial, denial


def test_write_to_a_hardlinked_file_is_refused_under_a_policy_without_a_scope(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    policy = {"protected_paths": ["migrations/**"]}
    denial = _write_decision(repo, "src/x.sql", None, policy)
    assert denial is not None and "hard link" in denial and "Next:" in denial, denial


def test_write_to_a_single_link_file_still_passes_and_a_missing_target_is_not_checked(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    scope = _scope(allowed_paths=["src/**", "migrations/**"])
    assert _write_decision(repo, "src/app.py", scope, None) is None
    assert _write_decision(repo, "src/new_file.py", scope, None) is None
    os.mkdir(repo / "src" / "d")
    assert _write_decision(repo, "src/d", scope, None) is None


def test_write_to_a_hardlinked_file_without_a_scope_or_policy_still_passes(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    assert _write_decision(repo, "src/x.sql", None, None) is None


def test_a_hardlinked_authorized_protected_target_still_refuses_the_other_link(tmp_path: Path) -> None:
    """The nlink refusal is not a way around a protected path: the protected link is denied first."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    policy = {"protected_paths": ["migrations/**"]}
    denial = _write_decision(repo, "migrations/001.sql", None, policy)
    assert denial is not None and "protected" in denial.lower(), denial


# --- FOLLOWUPS line 249: a locked module whose base copy sets `__test__ = False` is not required --------------


DISABLED = "__test__ = False\n\n\ndef test_disabled():\n    assert True\n"
HELPER_ONLY = "def helper():\n    return 1\n"


def test_locked_files_skips_a_module_whose_base_copy_disables_collection(tmp_path: Path) -> None:
    repo = init_git_repo(
        tmp_path / "repo",
        files={**FILES, "tests/test_disabled.py": DISABLED, "tests/test_helpers.py": HELPER_ONLY},
    )
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    got = locked_files(repo, scope)
    assert "tests/test_disabled.py" not in got, got
    assert "tests/test_helpers.py" in got, got
    problem = oracle_problem(
        repo, _receipt(executed_test_files=["tests/test_app.py", "tests/test_helpers.py"]), scope
    )
    assert problem is None, problem


def test_the_working_tree_copy_cannot_lift_the_requirement(tmp_path: Path) -> None:
    """Only the base blob is read: an uncommitted `__test__ = False` (or the reverse) changes nothing."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "tests/test_disabled.py": HELPER_ONLY})
    (repo / "tests" / "test_disabled.py").write_text(DISABLED, encoding="utf-8")
    scope = _scope(base_ref=git_head(repo), locked_test_paths=["tests/**"])
    assert "tests/test_disabled.py" in locked_files(repo, scope)


def test_a_locked_module_disabled_only_at_the_pinned_base_is_not_required(tmp_path: Path) -> None:
    """The pinned base decides: a module disabled there stays unrequired even after base_ref moves on."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, "tests/test_disabled.py": DISABLED})
    pinned = git_head(repo)
    (repo / "tests" / "test_disabled.py").write_text(HELPER_ONLY, encoding="utf-8")
    git_run(repo, "add", "tests/test_disabled.py")
    git_run(repo, "commit", "-q", "-m", "re-enable collection")
    scope = _scope(base_ref=git_head(repo), locked_tests_base_ref=pinned, locked_test_paths=["tests/**"])
    got = locked_files(repo, scope)
    assert "tests/test_disabled.py" not in got, got


def test_a_base_blob_that_cannot_be_read_stays_required(tmp_path: Path) -> None:
    """The file was committed after base_ref, so its base blob does not exist: fail closed, stay required."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "tests" / "test_disabled.py").write_text(DISABLED, encoding="utf-8")
    git_run(repo, "add", "tests/test_disabled.py")
    git_run(repo, "commit", "-q", "-m", "add a disabled module")
    scope = _scope(base_ref=base, locked_test_paths=["tests/**"])
    assert "tests/test_disabled.py" in locked_files(repo, scope)


# --- FOLLOWUPS line 250: lock-tests cannot move past a root pytest config change -----------------------------


def _config_repo(tmp_path: Path, run_lcb) -> Path:
    files = {
        **FILES,
        "pytest.ini": "[pytest]\npython_files = check_*.py\n",
        "tests/check_a.py": "def test_a():\n    assert True\n",
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    _triage(run_lcb, repo)
    return repo


def test_lock_tests_cannot_move_the_base_past_a_python_files_drop(tmp_path: Path, run_lcb) -> None:
    repo = _config_repo(tmp_path, run_lcb)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    (repo / "pytest.ini").write_text("[pytest]\npython_files = test_*.py\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini")
    git_run(repo, "commit", "-q", "-m", "collect test_*.py only")
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
    out = json.loads(res.stdout)
    assert (res.returncode, out.get("code")) == (3, "scope_widening_blocked"), out
    assert "pytest" in out["error"] and "python_files" in out["error"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_lock_tests_still_moves_the_base_past_an_unchanged_or_widening_config(tmp_path: Path, run_lcb) -> None:
    repo = _config_repo(tmp_path, run_lcb)
    for text, label in (
        ("[pytest]\npython_files = check_*.py\n", "identical"),
        ("[pytest]\npython_files =\n    check_*.py\n    test_*.py\n", "wider"),
    ):
        if text == "[pytest]\npython_files = check_*.py\n":  # unchanged: commit something else
            (repo / "README.md").write_text("# fixture\n\nedited\n", encoding="utf-8")
            git_run(repo, "add", "README.md")
        else:
            (repo / "pytest.ini").write_text(text, encoding="utf-8")
            git_run(repo, "add", "pytest.ini")
        git_run(repo, "commit", "-q", "-m", f"config {label}")
        head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
        res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
        assert res.returncode == 0, (label, res.stdout + res.stderr)
        assert json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))[
            "locked_tests_base_ref"
        ] == head, label


def test_lock_tests_still_moves_the_base_with_no_root_pytest_config(tmp_path: Path, run_lcb) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    _triage(run_lcb, repo)
    (repo / "README.md").write_text("# fixture\n\nedited\n", encoding="utf-8")
    git_run(repo, "add", "README.md")
    git_run(repo, "commit", "-q", "-m", "edit readme")
    head = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
    assert res.returncode == 0, res.stdout + res.stderr


# --- review round 1, point 1: a hard-linked QUIRKS.md under a policy with no scope ---------------------------


def test_hardlinked_quirks_is_refused_under_a_policy_without_a_scope(tmp_path: Path) -> None:
    """The QUIRKS-specific single-link refusal only runs with a scope, so the general hard-link check
    must cover QUIRKS.md when only a policy applies (on ae8065e this write was allowed)."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    policy = {"protected_paths": ["migrations/**"]}
    os.link(repo / "migrations" / "001.sql", repo / "QUIRKS.md")
    denial = _write_decision(repo, "QUIRKS.md", None, policy)
    assert denial is not None and "hard link" in denial and "Next:" in denial, denial


def test_a_regular_quirks_still_passes_under_a_policy_without_a_scope(tmp_path: Path) -> None:
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    (repo / "QUIRKS.md").write_text("note\n", encoding="utf-8")
    assert _write_decision(repo, "QUIRKS.md", None, {"protected_paths": ["migrations/**"]}) is None


# --- review round 1, point 2: removals and renames of a hard-linked file keep main's behavior ---------------


def _hook_bash(repo: Path, command: str, run_lcb) -> str:
    """The permissionDecision of a Bash PreToolUse hook for `command`."""
    payload = json.dumps({"cwd": str(repo), "tool_name": "Bash", "tool_input": {"command": command}})
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    out = json.loads(res.stdout)
    return str(out.get("hookSpecificOutput", {}).get("permissionDecision")), str(
        out.get("hookSpecificOutput", {}).get("permissionDecisionReason", "")
    )


def _scoped_hardlink_repo(tmp_path: Path, run_lcb) -> Path:
    """A repo under an active direct-lane scope whose src/x.sql is a hard link of migrations/001.sql."""
    repo = init_git_repo(tmp_path / "repo", files=FILES)
    res = run_lcb(
        "--repo", str(repo), "triage", "--targets", "src/app.py", "--allowed-paths", "src/**", "tests/**",
        "--locked-tests", "tests/test_app.py", "--verification-cmd", " ".join(PYTEST),
    )
    assert res.returncode == 0, res.stdout + res.stderr
    scope = json.loads((repo / ".lcb" / "scope.json").read_text(encoding="utf-8"))
    assert scope["lane"] in ("direct", "plan", "wave"), scope
    os.link(repo / "migrations" / "001.sql", repo / "src" / "x.sql")
    return repo


@pytest.mark.parametrize(
    "command",
    ["rm src/x.sql", "mv src/x.sql src/y.sql", "git rm src/x.sql", "git checkout -- src/x.sql", "git restore src/x.sql"],
)
def test_removals_and_renames_of_a_hardlinked_file_are_allowed(tmp_path: Path, run_lcb, command: str) -> None:
    """Removing or renaming a name never changes the inode a hard link shares, so these keep main's
    behavior (on ae8065e they were denied by the shared nlink check)."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    decision, reason = _hook_bash(repo, command, run_lcb)
    assert decision == "allow", (command, reason)


@pytest.mark.parametrize(
    "command",
    ["echo x > src/x.sql", "cp src/app.py src/x.sql", "shred src/x.sql"],
)
def test_content_writes_to_a_hardlinked_file_stay_refused(tmp_path: Path, run_lcb, command: str) -> None:
    """Operations that rewrite the file's content in place still refuse a hard-linked target."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    decision, reason = _hook_bash(repo, command, run_lcb)
    assert decision == "deny" and "hard link" in reason and "Next:" in reason, (command, reason)


def test_patch_delete_of_a_hardlinked_file_is_allowed(tmp_path: Path, run_lcb) -> None:
    """A patch `*** Delete File:` removes a name; only `*** Update File:` rewrites content in place."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    patch = "*** Begin Patch\n*** Delete File: src/x.sql\n*** End Patch\n"
    payload = json.dumps(
        {"cwd": str(repo), "tool_name": "apply_patch", "tool_input": {"patch": patch}}
    )
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    out = json.loads(res.stdout)
    decision = str(out.get("hookSpecificOutput", {}).get("permissionDecision"))
    assert decision == "allow", out
    patch = "*** Begin Patch\n*** Update File: src/x.sql\n@@\n-a\n+b\n*** End Patch\n"
    payload = json.dumps(
        {"cwd": str(repo), "tool_name": "apply_patch", "tool_input": {"patch": patch}}
    )
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    out = json.loads(res.stdout)
    decision = str(out.get("hookSpecificOutput", {}).get("permissionDecision"))
    reason = str(out.get("hookSpecificOutput", {}).get("permissionDecisionReason", ""))
    assert decision == "deny" and "hard link" in reason, out


# --- review round 1, point 3: the name-pattern cover logic ---------------------------------------------------


@pytest.mark.parametrize(
    ("old", "new", "refused"),
    [
        ("Test", "Test", False),  # unchanged setting
        ("Test", "T", False),  # strictly wider prefix: every Test* name starts with T
        ("test_", "test", False),  # wider: every test_* name starts with test
        ("Test", "T?st", True),  # `?` is not provable: fail closed
        ("Test", "T[ef]st", True),  # a class is not provable either
        ("Test", "test", True),  # case-sensitive: a dropped prefix is refused
        ("test", "test_", True),  # narrower: test_ does not select every test name
    ],
)
def test_python_classes_functions_config_moves(old: str, new: str, refused: bool) -> None:
    """`_name_pattern_covers(new, old)`: does the new setting select every name the old one did?"""
    from lib.scope_rules import _name_pattern_covers

    assert _name_pattern_covers(new, old) is (not refused), (old, new)


def test_glob_covers_hand_traced_cases() -> None:
    from lib.scope_rules import _glob_covers

    # `a*bc` vs `a*b*c`: a*b*c matches "aXbYc" which a*bc does not (it needs a literal "bc"), so a*bc
    # does NOT cover a*b*c.
    assert _glob_covers("a*bc", "a*b*c") is False
    # `a*b*c` vs `a*bc`: every a*bc name ("a...bc") is matched by a*b*c (its middle `b` literal can sit
    # right before the final `c`), so a*b*c DOES cover a*bc.
    assert _glob_covers("a*b*c", "a*bc") is True
    # `*ab*` vs `a*b`: an a*b name need not contain "ab" ("aXb"), so *ab* does NOT cover a*b.
    assert _glob_covers("*ab*", "a*b") is False
    # `a*b` vs `*ab*`: an *ab* name need not start with "a" ("Xab"), so a*b does NOT cover *ab*.
    assert _glob_covers("a*b", "*ab*") is False
    # `a*a` vs `a`: a plain "a" does not end with a second "a", so a*a does NOT cover a.
    assert _glob_covers("a*a", "a") is False
    # `*a*` vs `b*a`: every b*a name contains an "a" (its last literal), so *a* DOES cover b*a.
    assert _glob_covers("*a*", "b*a") is True


def test_lock_tests_refuses_a_dropped_python_functions_prefix(tmp_path: Path, run_lcb) -> None:
    """End to end: a `python_functions` narrowing is refused with the existing scope_widening_blocked."""
    files = {
        **FILES,
        "pytest.ini": "[pytest]\npython_functions = check_\n",
        "tests/check_a.py": "def check_a():\n    assert True\n",
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    _triage(run_lcb, repo)
    before = (repo / ".lcb" / "scope.json").read_bytes()
    (repo / "pytest.ini").write_text("[pytest]\npython_functions = verify_\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini")
    git_run(repo, "commit", "-q", "-m", "narrow python_functions")
    head = git_head(repo)
    res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
    out = json.loads(res.stdout)
    assert (res.returncode, out.get("code")) == (3, "scope_widening_blocked"), out
    assert "python_functions" in out["error"], out
    assert (repo / ".lcb" / "scope.json").read_bytes() == before


def test_lock_tests_allows_a_widened_python_classes_prefix(tmp_path: Path, run_lcb) -> None:
    files = {
        **FILES,
        "pytest.ini": "[pytest]\npython_classes = Test\n",
        "tests/test_app.py": FILES["tests/test_app.py"],
    }
    repo = init_git_repo(tmp_path / "repo", files=files)
    _triage(run_lcb, repo)
    (repo / "pytest.ini").write_text("[pytest]\npython_classes = T\n", encoding="utf-8")
    git_run(repo, "add", "pytest.ini")
    git_run(repo, "commit", "-q", "-m", "widen python_classes")
    head = git_head(repo)
    res = run_lcb("--repo", str(repo), "scope", "lock-tests", "--ref", head)
    assert res.returncode == 0, res.stdout + res.stderr


# --- review round 2, point 1: write targets are pairs in the policy-only dynamic-cd branch too ---------------


def test_policy_only_dynamic_cd_touch_is_allowed_again(tmp_path: Path, run_lcb) -> None:
    """On 61a94e2 the policy-only dynamic-cd branch iterated the (path, content_write) pairs as strings,
    crashed with AttributeError and denied everything; `cd $HOME && touch x` must be allowed again."""
    repo = init_git_repo(
        tmp_path / "repo",
        files={**FILES, ".lcb-policy.json": json.dumps({"protected_paths": ["migrations/**"], **_policy_only()})},
    )
    decision, reason = _hook_bash(repo, "cd $HOME && touch x", run_lcb)
    assert decision == "allow", reason


def test_policy_only_dynamic_cd_protected_write_is_denied_for_the_main_reason(tmp_path: Path, run_lcb) -> None:
    """A protected write after a dynamic cd in policy-only mode is denied by the protected-path check
    (the same reason as on main), never by an internal crash."""
    repo = init_git_repo(
        tmp_path / "repo",
        files={**FILES, ".lcb-policy.json": json.dumps(_policy_only())},
    )
    decision, reason = _hook_bash(repo, 'cd "$(git rev-parse --show-toplevel)/migrations" && rm 001.sql', run_lcb)
    assert decision == "deny", reason
    assert "may resolve to a protected path" in reason and "Next:" in reason, reason
    assert "AttributeError" not in reason and "guard failed" not in reason, reason


def _policy_only(**overrides: Any) -> dict[str, Any]:
    """A minimal committed policy for the policy-only (no scope) mode."""
    data: dict[str, Any] = {
        "schema_version": "1.0",
        "verify_commands": [["python3", "-m", "pytest"]],
        "ci_commands": [["python3", "-m", "pytest", "-q", "tests"]],
        "protected_paths": ["migrations/**"],
        "locked_tests": [],
        "approvers": [],
    }
    data.update(overrides)
    return data


# --- review round 2, point 2: a Delete target mentioned anywhere else is a content write ---------------------


def test_patch_delete_plus_unified_diff_of_the_same_path_is_a_content_write(tmp_path: Path, run_lcb) -> None:
    """A payload that deletes src/x.sql and also carries a unified-diff update of it rewrites content in
    place, so the hard-link refusal must not be skipped (on 61a94e2 it was)."""
    from lib.host_protocol import _apply_patch_delete_targets

    patch = "*** Begin Patch\n*** Delete File: src/x.sql\n+++ b/src/x.sql\n@@\n-a\n+b\n*** End Patch\n"
    assert _apply_patch_delete_targets({"patch": patch}) == set()
    patch = "*** Begin Patch\n*** Delete File: src/x.sql\n--- a/src/x.sql\n+++ b/src/x.sql\n@@\n-a\n+b\n*** End Patch\n"
    assert _apply_patch_delete_targets({"patch": patch}) == set()
    # A structured update entry of the same path counts too.
    patch = "*** Begin Patch\n*** Delete File: src/x.sql\n*** End Patch\n"
    assert _apply_patch_delete_targets({"patch": patch, "path": "src/x.sql"}) == set()
    assert _apply_patch_delete_targets({"patch": patch, "operations": [{"path": "src/x.sql"}]}) == set()
    assert _apply_patch_delete_targets({"patch": patch, "operation": {"path": "src/x.sql"}}) == set()
    # A pure delete of another path beside an update is still a removal.
    mixed = "*** Begin Patch\n*** Delete File: src/a\n*** Update File: src/b\n*** End Patch\n"
    assert _apply_patch_delete_targets({"patch": mixed}) == {"src/a"}


def test_patch_delete_plus_diff_of_the_same_hardlinked_path_is_refused(tmp_path: Path, run_lcb) -> None:
    """End to end: the mixed delete+update payload on a hard-linked file is denied by the hard-link check."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    patch = "*** Begin Patch\n*** Delete File: src/x.sql\n+++ b/src/x.sql\n@@\n-a\n+b\n*** End Patch\n"
    payload = json.dumps({"cwd": str(repo), "tool_name": "apply_patch", "tool_input": {"patch": patch}})
    res = run_lcb("--repo", str(repo), "guard", "--mode", "hook-zcode-pretool", stdin=payload)
    out = json.loads(res.stdout)
    decision = str(out.get("hookSpecificOutput", {}).get("permissionDecision"))
    reason = str(out.get("hookSpecificOutput", {}).get("permissionDecisionReason", ""))
    assert decision == "deny" and "hard link" in reason, out


# --- review round 3: an unmatched glob write target is still checked as a literal path -----------------------


@pytest.mark.parametrize(
    "command",
    ["touch 'migrations/new*.sql'", "echo x > 'migrations/00?_x.sql'"],
)
def test_unmatched_glob_write_target_is_checked_as_a_literal_under_a_policy(tmp_path, run_lcb, command):
    """A glob that matches nothing must fall through to check_write as a literal path (as on main);
    on c4f4715 the misplaced `continue` skipped the check entirely."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, ".lcb-policy.json": json.dumps(_policy_only())})
    decision, reason = _hook_bash(repo, command, run_lcb)
    assert decision == "deny", (command, reason)
    assert "protected" in reason.lower() and "Next:" in reason, (command, reason)


def test_unmatched_glob_write_target_is_checked_as_a_literal_under_a_scope(tmp_path, run_lcb):
    """Under a scope, a glob target outside allowed_paths that matches nothing is still denied."""
    repo = _scoped_hardlink_repo(tmp_path, run_lcb)
    decision, reason = _hook_bash(repo, "echo x > 'other/x*'", run_lcb)
    assert decision == "deny" and "outside allowed_paths" in reason and "Next:" in reason, reason


def test_unmatched_glob_lcb_state_target_is_checked_under_a_policy(tmp_path, run_lcb):
    """A glob naming .lcb/ state that matches nothing is still denied in policy-only mode."""
    repo = init_git_repo(tmp_path / "repo", files={**FILES, ".lcb-policy.json": json.dumps(_policy_only())})
    decision, reason = _hook_bash(repo, "touch '.lcb/new?'", run_lcb)
    assert decision == "deny" and "Next:" in reason, reason
