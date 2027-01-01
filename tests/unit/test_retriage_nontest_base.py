"""P0.U9: moving the triage base must not erase a scope's earlier non-test work."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib.git_ops import head_sha

SCOPE = ".lcb/scope.json"
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["pytest"]],
    "ci_commands": [["pytest"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}


@pytest.fixture(params=[True, False], ids=["policy", "legacy"])
def repo(tmp_path, request):
    files = {
        "src/a.py": "a = 1\n",
        "src/b.py": "b = 1\n",
        "notes.md": "old\n",
        "tests/test_a.py": "def test_a():\n    assert True\n",
    }
    if request.param:
        files[".lcb-policy.json"] = json.dumps(POLICY)
    return init_git_repo(tmp_path / "repo", files=files)


def _call(run_lcb, repo, *args, stdin=None, rc=0):
    result = run_lcb("--repo", str(repo), *args, stdin=stdin, cwd=repo)
    assert result.returncode == rc, (result.stdout, result.stderr)
    return json.loads(result.stdout or "{}")


def _triage(run_lcb, repo, *args):
    return _call(run_lcb, repo, "triage", "--targets", "src/a.py", "--allowed-paths", "src/**", *args)


def _commit(repo: Path, *paths: str) -> None:
    for path in paths:
        with (repo / path).open("a") as out:
            out.write("# change\n")
    git_run(repo, "add", "--", *paths)
    git_run(repo, "commit", "-qm", "change files")


def _guard(run_lcb, repo, *args, rc=0):
    return _call(run_lcb, repo, "guard", "--no-require-verify", *args, rc=rc)


@pytest.mark.parametrize("mode", ["cli", "pre-commit", "pre-push"])
@pytest.mark.parametrize("base", [(), ("--base-ref", "HEAD")])
def test_earlier_violation_survives_retriage(run_lcb, repo, mode, base):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "notes.md", "src/a.py")
    args = ("--mode", mode)
    before = _guard(run_lcb, repo, *args, rc=3)
    assert {(v["code"], v["path"]) for v in before["violations"]} == {
        ("out_of_scope", "notes.md"),
        ("nontest_file_cap_exceeded", None),
    }
    assert _triage(run_lcb, repo, *base)["base_ref"] == head_sha(repo)
    after = _guard(run_lcb, repo, *args, rc=3)
    assert after["violations"] == before["violations"]
    assert after["changed_files"] == after["nontest_files"] == ["notes.md", "src/a.py"]
    assert after["nontest_count"] == 2


def test_repeated_moves_count_distinct_committed_and_working_paths(run_lcb, repo):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "src/a.py")
    _triage(run_lcb, repo)
    _commit(repo, "src/b.py")
    _triage(run_lcb, repo)
    (repo / "src/a.py").write_text("a = 3\n")
    (repo / "src/c.py").write_text("c = 4\n")
    report = _guard(run_lcb, repo, "--mode", "cli", rc=3)
    assert report["nontest_files"] == ["src/a.py", "src/b.py", "src/c.py"]
    assert report["nontest_count"] == 3
    assert [v["code"] for v in report["violations"]] == ["nontest_file_cap_exceeded"]


def test_cap_is_shared_with_pretool_and_rewrites_are_free(run_lcb, repo):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "src/a.py")
    _triage(run_lcb, repo, "--base-ref", "HEAD")

    def pretool(path):
        payload = {
            "tool_name": "shell",
            "tool_input": {"command": ["bash", "-lc", f"touch {path}"]},
            "cwd": str(repo),
            "hook_event_name": "PreToolUse",
            "session_id": "test",
        }
        return _call(run_lcb, repo, "guard", "--mode", "hook-codex-pretool", stdin=json.dumps(payload))

    assert pretool("src/a.py") == {}
    assert pretool("QUIRKS.md") == {}
    decision = pretool("src/b.py").get("hookSpecificOutput", {})
    assert decision.get("permissionDecision") == "deny", decision
    assert "cap 1" in decision["permissionDecisionReason"]


def test_rename_and_delete_keep_the_old_side_after_narrowing(run_lcb, repo):
    _triage(run_lcb, repo)
    git_run(repo, "mv", "notes.md", "src/note.md")
    git_run(repo, "rm", "src/b.py")
    git_run(repo, "commit", "-qm", "rename and delete")
    _call(run_lcb, repo, "triage", "--targets", "src/a.py", "--allowed-paths", "src/a.py")
    report = _guard(run_lcb, repo, "--mode", "cli", rc=3)
    assert {v["path"] for v in report["violations"] if v["code"] == "out_of_scope"} == {
        "notes.md",
        "src/b.py",
        "src/note.md",
    }


def test_explicit_guard_range_and_dry_run_keep_their_meanings(run_lcb, repo):
    _triage(run_lcb, repo)
    _commit(repo, "notes.md")
    previous = (repo / SCOPE).read_bytes()
    _triage(run_lcb, repo, "--dry-run")
    assert (repo / SCOPE).read_bytes() == previous
    _triage(run_lcb, repo)
    _commit(repo, "src/a.py")
    assert _guard(run_lcb, repo, "--mode", "cli", "--base-ref", "HEAD~1..HEAD")["changed_files"] == ["src/a.py"]
    assert _guard(run_lcb, repo, "--mode", "cli", "--base-ref", "HEAD")["changed_files"] == []
    assert _guard(run_lcb, repo, "--mode", "cli", rc=3)["changed_files"] == ["notes.md", "src/a.py"]


def test_locked_test_pin_and_scope_release_stay_independent(run_lcb, repo):
    original = head_sha(repo)
    _triage(run_lcb, repo, "--locked-tests", "tests/test_a.py")
    _commit(repo, "src/a.py")
    _triage(run_lcb, repo)
    scope = json.loads((repo / SCOPE).read_text())
    assert scope["base_ref"] == head_sha(repo) != original
    assert scope["locked_tests_base_ref"] == original
    _call(run_lcb, repo, "scope", "lock-tests", "--ref", "HEAD")
    report = _guard(run_lcb, repo, "--mode", "cli")
    assert report["nontest_files"] == ["src/a.py"]
    _call(run_lcb, repo, "scope", "release")
    _triage(run_lcb, repo)
    assert _guard(run_lcb, repo, "--mode", "cli")["changed_files"] == []


def test_test_edits_quirks_and_reverted_work_are_not_extra_charges(run_lcb, repo):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "src/b.py")
    git_run(repo, "revert", "--no-edit", "HEAD")
    _commit(repo, "src/a.py", "QUIRKS.md", "tests/test_a.py")
    _triage(run_lcb, repo)
    report = _guard(run_lcb, repo, "--mode", "cli")
    assert report["test_files"] == []
    assert report["nontest_files"] == ["QUIRKS.md", "src/a.py"]


def test_an_unborn_scope_uses_the_first_commit_not_the_moving_head(run_lcb, unborn_repo):
    repo = unborn_repo
    (repo / "src").mkdir()
    assert _triage(run_lcb, repo, "--verification-cmd", "pytest")["base_ref"] == "HEAD"
    (repo / "src/a.py").write_text("a = 1\n")
    git_run(repo, "add", "src/a.py")
    git_run(repo, "commit", "-qm", "first")
    _commit(repo, "notes.md")
    _triage(run_lcb, repo)
    assert _guard(run_lcb, repo, "--mode", "cli", rc=3)["changed_files"] == ["notes.md"]


def test_non_head_base_is_not_a_new_start_for_the_file_cap(run_lcb, repo):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "src/a.py")
    _commit(repo, "src/b.py")
    scope = _triage(run_lcb, repo, "--base-ref", "HEAD~1")["scope"]
    report = _guard(run_lcb, repo, "--mode", "cli", rc=3)
    assert report["nontest_files"] == ["src/a.py", "src/b.py"]
    assert scope["base_ref"] == git_run(repo, "rev-parse", "HEAD~1").stdout.strip()


@pytest.mark.parametrize("bad", [None, "", "HEAD", "main", "0" * 40, ["HEAD"]])
def test_bad_accounting_pin_cannot_silently_reset_or_rewrite_the_scope(tmp_path, run_lcb, bad):
    repo = init_git_repo(tmp_path / "repo", files={"src/a.py": "a = 1\n"})
    scope = _triage(run_lcb, repo, "--verification-cmd", "pytest")["scope"]
    scope["nontest_base_ref"] = bad
    path = repo / SCOPE
    path.write_text(json.dumps(scope))
    before = path.read_bytes()
    for cmd in [("guard", "--mode", "cli", "--no-require-verify"), ("triage", "--targets", "src/a.py")]:
        result = _call(run_lcb, repo, *cmd, rc=2)
        assert result["code"] in {"invalid_base_ref", "invalid_scope"}
        assert path.read_bytes() == before


def test_same_base_needs_no_extra_pin_and_a_failed_widening_is_atomic(run_lcb, repo):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    assert "nontest_base_ref" not in _triage(run_lcb, repo)["scope"]
    _commit(repo, "src/a.py")
    before = (repo / SCOPE).read_bytes()
    refused = _call(run_lcb, repo, "triage", "--targets", "src/a.py", "--max-nontest-files", "2", rc=3)
    assert refused["code"] == "scope_widening_blocked"
    assert (repo / SCOPE).read_bytes() == before
    assert _guard(run_lcb, repo, "--mode", "cli")["nontest_files"] == ["src/a.py"]


def test_scoped_ci_uses_the_same_file_cap(run_lcb, repo):
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "src/a.py", "src/b.py")
    _triage(run_lcb, repo)
    report = _guard(run_lcb, repo, "--mode", "ci", rc=3)
    assert report["nontest_count"] == 2
    assert "nontest_file_cap_exceeded" in {item["code"] for item in report["violations"]}


def test_an_explicit_range_does_not_make_a_malformed_pin_valid(tmp_path, run_lcb):
    repo = init_git_repo(tmp_path / "repo", files={"src/a.py": "a = 1\n"})
    scope = _triage(run_lcb, repo, "--verification-cmd", "pytest")["scope"]
    scope["nontest_base_ref"] = "main"
    (repo / SCOPE).write_text(json.dumps(scope))
    assert _guard(run_lcb, repo, "--mode", "cli", "--base-ref", "HEAD", rc=2)["code"] == "invalid_scope"


def test_failed_accounting_diff_is_not_an_empty_diff(run_lcb, repo, monkeypatch):
    import subprocess

    from lib import guard
    from lib.git_ops import LcbError

    _triage(run_lcb, repo)
    _commit(repo, "src/a.py")
    scope = _triage(run_lcb, repo)["scope"]
    pin = scope["nontest_base_ref"]
    real_git = guard.run_git

    def fail_pinned_diff(root, args, **kwargs):
        if "diff" in args and pin in args:
            return subprocess.CompletedProcess(args, 128, stdout="", stderr="read error")
        return real_git(root, args, **kwargs)

    monkeypatch.setattr(guard, "run_git", fail_pinned_diff)
    with pytest.raises(LcbError) as exc:
        guard._hook_existing_nontest(repo, scope, None)
    assert exc.value.code == "invalid_base_ref"


def test_an_untouched_first_commit_stays_visible_through_multiple_moves(run_lcb, repo):
    original = head_sha(repo)
    _triage(run_lcb, repo, "--max-nontest-files", "1")
    _commit(repo, "src/a.py")
    _triage(run_lcb, repo)
    _commit(repo, "src/b.py")
    _triage(run_lcb, repo)
    # No working edit may reintroduce a path that the second move forgot.
    assert not git_run(repo, "status", "--porcelain", "--untracked-files=no").stdout
    report = _guard(run_lcb, repo, "--mode", "cli", rc=3)
    assert report["nontest_files"] == ["src/a.py", "src/b.py"]
    assert [v["code"] for v in report["violations"]] == ["nontest_file_cap_exceeded"]
    assert json.loads((repo / SCOPE).read_text())["nontest_base_ref"] == original
