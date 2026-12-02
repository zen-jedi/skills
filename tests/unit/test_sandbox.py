"""Unit tests for P1.U3 `sandbox-profile`, the exact lcb prefix in hints, and state paths of the excluded commands."""

from __future__ import annotations

import json
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import sandbox
from lib.git_ops import LcbError

Runner = Callable[..., subprocess.CompletedProcess[str]]
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["pytest"]],
    "ci_commands": [["pytest"]],
    "protected_paths": ["migrations/**", "db/schema.sql", "vendor/"],
    "locked_tests": ["tests/test_app.py"],
    "approvers": [],
}
PREFIX = sandbox.lcb_prefix()


def _repo(tmp_path: Path) -> Path:
    files = {
        "src/app.py": "x = 1\n",
        "migrations/001.sql": "create table t (id int);\n",
        "tests/test_app.py": "def test_x():\n    assert True\n",
        ".lcb-policy.json": json.dumps(POLICY) + "\n",
    }
    return init_git_repo(tmp_path / "repo", files=files)


def _lcb(run_lcb: Runner, repo: Path, *args: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), *args)
    return res.returncode, (json.loads(res.stdout) if res.stdout.strip() else {})


def test_profile_rules_follow_lcb_glob_semantics(tmp_path: Path) -> None:
    deny = sandbox.build_profile(_repo(tmp_path))["permissions"]["deny"]
    assert "Edit(./migrations/**)" in deny
    assert {"Edit(./db/schema.sql)", "Edit(./db/schema.sql/**)"} <= set(deny)  # a literal path covers its subtree
    assert "Edit(./vendor/**)" in deny and "Edit(./vendor)" not in deny
    assert {"Edit(./tests/test_app.py)", "Edit(./.lcb-policy.json)", "Edit(./.lcb/scope.json)"} <= set(deny)
    assert "Edit(./.git/lcb/**)" in deny
    assert f"Edit(/{sandbox.lcb_script().parent.parent}/**)" in deny  # the bundle: code and hooks run unsandboxed
    assert len(deny) == len(set(deny))


def test_profile_reads_the_policy_at_head_not_the_working_tree(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    before = sandbox.build_profile(repo)
    edited = {**POLICY, "protected_paths": ["elsewhere/**"], "locked_tests": []}
    (repo / ".lcb-policy.json").write_text(json.dumps(edited) + "\n", encoding="utf-8")
    assert sandbox.build_profile(repo) == before
    git_run(repo, "rm", "-q", "--cached", ".lcb-policy.json")  # staged deletion: still committed at HEAD
    assert sandbox.build_profile(repo) == before


def test_linked_worktree_denies_its_git_dir_by_absolute_path(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    wt = tmp_path / "wt"
    git_run(repo, "worktree", "add", "-q", str(wt))
    deny = sandbox.build_profile(wt.resolve())["permissions"]["deny"]
    git_dir = (repo / ".git" / "worktrees" / "wt" / "lcb").resolve()
    assert f"Edit(/{git_dir}/**)" in deny, deny
    assert not any(rule.startswith("Edit(./..") for rule in deny)


@pytest.mark.parametrize("bad", ["/opt/my lcb/lcb.py", "/opt/*/lcb.py", "/opt/l;cb/lcb.py", "/opt/$(x)/lcb.py"])
def test_refuses_an_lcb_path_that_is_not_a_literal_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, bad: str
) -> None:
    monkeypatch.setattr(sandbox, "lcb_script", lambda: Path(bad))
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(_repo(tmp_path))
    assert exc.value.code == "unsafe_lcb_path"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("run `lcb.py scope show`", f"run `{PREFIX} scope show`"),
        ("run `python3 /else/lcb.py verify -- x`", f"run `{PREFIX} verify -- x`"),
        ("release with `scope release`, then `triage` again", f"release with `{PREFIX} scope release`, then `{PREFIX} triage` again"),
        ("see `scope.json` and `verify_commands` and `guarded`", "see `scope.json` and `verify_commands` and `guarded`"),
        ("`git tag -s -m \"lcb-approve <id>\" <tag>`", "`git tag -s -m \"lcb-approve <id>\" <tag>`"),
    ],
)
def test_name_lcb_commands(text: str, expected: str) -> None:
    assert sandbox.name_lcb_commands(text) == expected
    assert sandbox.name_lcb_commands(expected) == expected


def _lcb_mentions_are_exact(text: str) -> None:
    """Every backticked lcb command starts with the exact `python3 <abs lcb.py>` prefix."""
    for m in re.finditer(r"`([^`]*)`", text):
        body = m.group(1)
        if body.startswith(PREFIX + " "):
            continue
        if "lcb.py" in body or re.match(r"(?:triage|scope|verify|guard|goldfish)(?:\s|$)", body):
            raise AssertionError(f"lcb command without the exact prefix: {body!r} in {text!r}")


def test_cli_errors_and_stop_hints_name_lcb_exactly(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _rc, out = _lcb(run_lcb, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest")
    assert out.get("lane") == "stop_for_human", out
    _rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert out.get("code") == "approval_required", out
    assert f"`{PREFIX} scope release --approval <tag>`" in out["error"]
    _lcb_mentions_are_exact(out["error"])

    stop = run_lcb("--repo", str(repo), "guard", "--mode", "hook-claude-stop", stdin=json.dumps({"cwd": str(repo)}))
    reason = json.loads(stop.stdout)["reason"]
    assert PREFIX in reason
    _lcb_mentions_are_exact(reason)


def test_out_of_scope_stop_hint_names_commands(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rc, _ = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                 "--allowed-paths", "src/**")
    assert rc == 0
    (repo / "README.md").write_text("drift\n", encoding="utf-8")
    stop = run_lcb("--repo", str(repo), "guard", "--mode", "hook-claude-stop", stdin=json.dumps({"cwd": str(repo)}))
    reason = json.loads(stop.stdout)["reason"]
    assert "out_of_scope" in reason and f"`{PREFIX} scope release`" in reason, reason
    _lcb_mentions_are_exact(reason)


@pytest.mark.parametrize("sub", ["lock-tests", "show"])
@pytest.mark.parametrize("path", ["src/app.py", ".lcb/../src/app.py", "tests/test_app.py"])
def test_scope_subcommands_refuse_state_paths_outside_lcb(
    tmp_path: Path, run_lcb: Runner, sub: str, path: str
) -> None:
    repo = _repo(tmp_path)
    real = repo / Path(path).as_posix().replace(".lcb/../", "")
    before = real.read_bytes()
    rc, out = _lcb(run_lcb, repo, "scope", sub, "--scope", path)
    assert rc != 0 and out.get("code") == "invalid_path", out
    assert real.read_bytes() == before


def test_triage_has_no_state_path_option(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "evil.json"
    for opt in ("--scope", "--sc", "--receipt"):
        rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                       opt, str(outside))
        assert rc != 0 and out.get("code") == "cli_error", (opt, out)
    assert not outside.exists()


def _git(repo: Path, *args: str) -> str:
    return git_run(repo, *args).stdout.strip()


def test_replace_refs_cannot_hide_the_policy(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rc, out = _lcb(run_lcb, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest")
    assert out.get("lane") == "stop_for_human", out
    profile = _lcb(run_lcb, repo, "sandbox-profile", "--harness", "claude")[1]["settings"]
    head = _git(repo, "rev-parse", "HEAD")
    entries = [e for e in _git(repo, "ls-tree", "HEAD").splitlines() if not e.endswith("\t.lcb-policy.json")]
    tree = subprocess.run(["git", "-C", str(repo), "mktree"], input="\n".join(entries) + "\n",
                          capture_output=True, text=True, check=True).stdout.strip()
    fake = _git(repo, "-c", "user.name=a", "-c", "user.email=a@a", "commit-tree", tree, "-m", "no policy")
    _git(repo, "replace", head, fake)

    rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "**")
    assert out.get("code") == "scope_locked", out
    assert (repo / ".git" / "lcb" / "scope.json").is_file()
    rc, out = _lcb(run_lcb, repo, "sandbox-profile", "--harness", "claude")
    assert rc == 0 and out["settings"] == profile, out


def _released_elsewhere(run_lcb: Runner, repo: Path, other: Path) -> dict[str, Any]:
    rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**")
    assert rc == 0, out
    return _lcb(run_lcb, other, "scope", "release")[1]


def test_excluded_commands_refuse_a_gitfile_into_another_repo(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    other = tmp_path / "x"
    other.mkdir()
    (other / ".git").write_text(f"gitdir: {repo / '.git'}\n", encoding="utf-8")
    git_run(other, "checkout", "-q", "-f", "HEAD", "--", ".")
    (other / ".lcb").mkdir()
    (other / ".lcb" / "scope.json").write_bytes(b"{}")
    out = _released_elsewhere(run_lcb, repo, other)
    assert out.get("code") == "foreign_git_dir", out
    assert (repo / ".git" / "lcb" / "scope.json").is_file() and (repo / ".lcb" / "scope.json").is_file()


def test_excluded_commands_refuse_a_git_dir_with_a_foreign_worktree(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    gdir, wdir = tmp_path / "g", tmp_path / "w"
    subprocess.run(["git", "init", "-q", "--bare", str(gdir)], check=True)
    git_run(gdir, "config", "core.bare", "false")
    git_run(gdir, "config", "core.worktree", str(repo))
    wdir.mkdir()
    (wdir / ".git").write_text(f"gitdir: {gdir}\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**")
    assert rc == 0, out
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")  # tracked, uncommitted
    git_run(gdir, "add", "-A")  # g's index says the tree is clean; lcb must use the repo's own .git
    rc, out = _lcb(run_lcb, wdir, "scope", "release")
    assert rc != 0 and out.get("code") in ("foreign_git_dir", "release_requires_clean_tree"), out
    assert (repo / ".lcb" / "scope.json").is_file() and (repo / ".git" / "lcb" / "scope.json").is_file()


def test_linked_worktree_may_run_state_commands(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    wt = tmp_path / "wt"
    git_run(repo, "worktree", "add", "-q", str(wt))
    rc, out = _lcb(run_lcb, wt, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**")
    assert rc == 0, out
    rc, out = _lcb(run_lcb, wt, "scope", "release")
    assert rc == 0 and out.get("released") is True, out
