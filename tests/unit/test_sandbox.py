"""Unit tests for P1.U3 `sandbox-profile`, the exact lcb prefix in hints, and state paths of the excluded commands."""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from lcb_worktree import lcb_worktree

from conftest import SCRIPTS_DIR, git_run, init_git_repo
from lib import policy as policy_mod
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
PREFIX = f"python3 {sandbox.lcb_script()}"  # without a known repository


@pytest.fixture(autouse=True)
def _no_hint_root(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox, "_hint_root", None)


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


@pytest.fixture
def make_worktree(clean_home: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., tuple[Path, Path]]:
    """`make_worktree(repo)`: a linked worktree from `lcb worktree create`, and its git dir."""

    def make(repo: Path, slug: str = "wt") -> tuple[Path, Path]:
        wt = lcb_worktree(monkeypatch, clean_home, repo, slug)
        return wt, (repo / ".git" / "worktrees" / wt.name).resolve()

    return make


def test_linked_worktree_denies_its_git_dir_by_absolute_path(tmp_path: Path, make_worktree: Callable[..., tuple[Path, Path]]) -> None:
    repo = _repo(tmp_path)
    wt, own = make_worktree(repo)
    deny = sandbox.build_profile(wt)["permissions"]["deny"]
    git_dir = own / "lcb"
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
    ("pattern", "is_glob"),
    [
        ("migrations/", False), ("migrations/**", False), ("./migrations/**", False), ("**", False),
        ("db/schema.sql", False), ("*.sql", True), ("db/*.sql", True), ("tests/**/test_*.py", True),
        ("db/*/migrations/**", True), ("db/[ab].sql", True), ("db/?.sql", True), ("**/x.py", True),
    ],
)
def test_policy_pattern_kinds(pattern: str, is_glob: bool) -> None:
    assert sandbox.is_policy_glob(pattern) is is_glob


def test_glob_expansion_dedupes_and_skips_unsafe_paths(tmp_path: Path) -> None:
    policy = {**POLICY, "protected_paths": ["db/*.sql", "db/a*.sql", "db/*.sql"], "locked_tests": ["db/*.sql"]}
    files = {".lcb-policy.json": json.dumps(policy) + "\n", "db/a.sql": "1\n", "db/b(1).sql": "2\n",
             "db/e]f.sql": "3\n", "db/x.txt": "4\n"}
    repo = init_git_repo(tmp_path / "repo", files=files)
    settings, warnings = sandbox.build_profile_and_warnings(repo)
    deny = settings["permissions"]["deny"]
    assert deny.count("Edit(./db/a.sql)") == 1 and "Edit(./db/*.sql)" in deny
    assert not [r for r in deny if "b(1)" in r or "e]f" in r or "x.txt" in r], deny
    assert [(w["policy_key"], w["pattern"]) for w in warnings] == [
        ("locked_tests", "db/*.sql"), ("protected_paths", "db/*.sql"), ("protected_paths", "db/a*.sql")]
    assert warnings[0]["expanded"] == ["db/a.sql"] and warnings[0]["unexpanded"] == ["db/b(1).sql", "db/e]f.sql"]
    assert "warnings" not in settings


def test_glob_expansion_includes_tracked_symlinks(tmp_path: Path) -> None:
    policy = {**POLICY, "protected_paths": ["db/*.sql"]}
    repo = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy) + "\n", "db/a.sql": "1\n"})
    (repo / "db" / "link.sql").symlink_to("a.sql")
    git_run(repo, "add", "db/link.sql")
    git_run(repo, "commit", "-q", "-m", "link")
    _settings, warnings = sandbox.build_profile_and_warnings(repo)
    assert warnings[0]["expanded"] == ["db/a.sql", "db/link.sql"]


def test_glob_expansion_matches_the_glob_as_the_hooks_do(tmp_path: Path) -> None:
    # `db/*/` is `db/*/**` for the hooks: files under `db/<x>/` match, a file named `db/x` does not.
    policy = {**POLICY, "protected_paths": ["db/*/"]}
    files = {".lcb-policy.json": json.dumps(policy) + "\n", "db/a/1.sql": "1\n", "db/b/c/2.sql": "2\n",
             "db/x": "3\n"}
    repo = init_git_repo(tmp_path / "repo", files=files)
    settings, warnings = sandbox.build_profile_and_warnings(repo)
    hooks = sorted(p for p in files if p.startswith("db/") and policy_mod._protected_match(p, policy))
    assert hooks == ["db/a/1.sql", "db/b/c/2.sql"]
    assert warnings[0]["expanded"] == hooks and warnings[0]["unexpanded"] == []
    assert "Edit(./db/x)" not in settings["permissions"]["deny"]
    assert "no tracked file" not in warnings[0]["message"]


def test_glob_warning_quotes_the_pattern_as_written(tmp_path: Path) -> None:
    policy = {**POLICY, "protected_paths": ["db\\*.sql"]}
    repo = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy) + "\n", "db/a.sql": "1\n"})
    _settings, warnings = sandbox.build_profile_and_warnings(repo)
    assert warnings[0]["pattern"] == "db\\*.sql" and warnings[0]["expanded"] == ["db/a.sql"]
    assert "'db\\*.sql'" in warnings[0]["message"] and "\\\\" not in warnings[0]["message"]


def test_glob_expansion_gives_no_rule_to_a_name_that_is_not_utf8(tmp_path: Path) -> None:
    policy = {**POLICY, "protected_paths": ["db/*.sql"]}
    repo = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy) + "\n", "db/a.sql": "1\n"})
    try:
        with open(os.fsencode(repo) + b"/db/\xff.sql", "wb") as fh:
            fh.write(b"2\n")
    except OSError:
        pytest.skip("the filesystem refuses a name that is not UTF-8")
    subprocess.run([b"git", b"-C", os.fsencode(repo), b"add", b"db/\xff.sql"], check=True)
    git_run(repo, "commit", "-q", "-m", "bytes")
    settings, warnings = sandbox.build_profile_and_warnings(repo)
    assert warnings[0]["expanded"] == ["db/a.sql"] and warnings[0]["unexpanded"] == ["db/\ufffd.sql"]
    assert not [r for r in settings["permissions"]["deny"] if "\ufffd" in r]


def test_glob_warning_explains_a_lossy_name_without_condemning_genuine_replacement_characters() -> None:
    # CU-19: a genuine U+FFFD in a tracked name is valid UTF-8 and now gets its exact rule, so the warning
    # must not claim a listed unexpanded name is not UTF-8 merely because it contains U+FFFD.
    warning = sandbox._glob_warning("protected_paths", "db/*.sql", ["db/a.sql", "db/\ufffd.sql"],
                                    ["db/\ufffd.sql"])
    assert warning["expanded"] == ["db/a.sql", "db/\ufffd.sql"]
    assert warning["unexpanded"] == ["db/\ufffd.sql"]
    assert "names are not UTF-8" not in warning["message"]
    assert "U+FFFD" in warning["message"]
    assert "not valid UTF-8" in warning["message"]


def test_a_tracked_name_with_a_genuine_replacement_character_gets_its_exact_rule(tmp_path: Path) -> None:
    # CU-19: `_tracked_at_head` reads git's bytes, so `db/\ufffd.sql` (valid UTF-8, real U+FFFD) keeps its
    # spelling and is expanded like `db/b.sql`; a same-shaped lossy name stays unexpanded (previous test).
    policy = {**POLICY, "protected_paths": ["db/*.sql"]}
    repo = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy) + "\n", "db/a.sql": "1\n"})
    (repo / "db" / "\ufffd.sql").write_text("2\n", encoding="utf-8")
    (repo / "db" / "b.sql").write_text("3\n", encoding="utf-8")
    git_run(repo, "add", "db/\ufffd.sql", "db/b.sql")
    git_run(repo, "commit", "-q", "-m", "genuine")
    settings, warnings = sandbox.build_profile_and_warnings(repo)
    deny = settings["permissions"]["deny"]
    assert warnings[0]["expanded"] == ["db/a.sql", "db/b.sql", "db/\ufffd.sql"], warnings[0]
    assert warnings[0]["unexpanded"] == []
    assert "Edit(./db/\ufffd.sql)" in deny, deny

def test_two_same_display_names_are_split_by_their_bytes_not_their_display(tmp_path: Path) -> None:
    # CU-19 narrowed review: a genuine `db/\ufffd.sql` and an undecodable `db/\xff.sql` both display as
    # `db/\ufffd.sql`; one pass over the tracked entries keeps them distinct — the genuine one is expanded
    # with an exact rule, the lossy one stays unexpanded — with a stable sort of each list.
    policy = {**POLICY, "protected_paths": ["db/*.sql"]}
    repo = init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy) + "\n", "db/a.sql": "1\n"})
    (repo / "db" / "\ufffd.sql").write_text("2\n", encoding="utf-8")
    try:
        with open(os.fsencode(repo) + b"/db/\xff.sql", "wb") as fh:
            fh.write(b"3\n")
    except OSError:
        pytest.skip("the filesystem refuses a name that is not UTF-8")
    subprocess.run([b"git", b"-C", os.fsencode(repo), b"add", b"db/\xef\xbf\xbd.sql", b"db/\xff.sql"],
                   check=True)
    git_run(repo, "commit", "-q", "-m", "same display")
    settings, warnings = sandbox.build_profile_and_warnings(repo)
    deny = settings["permissions"]["deny"]
    assert warnings[0]["expanded"] == ["db/a.sql", "db/\ufffd.sql"], warnings[0]
    assert warnings[0]["unexpanded"] == ["db/\ufffd.sql"], warnings[0]
    assert deny.count("Edit(./db/\ufffd.sql)") == 1, deny
    assert not [r for r in deny if "\udcff" in r or "\ufffd\ufffd" in r], deny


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


def _lcb_mentions_are_exact(text: str, repo: Path) -> None:
    """Every backticked lcb command starts with the exact `python3 <abs lcb.py> --repo <root>` prefix."""
    prefix = sandbox.lcb_prefix(repo.resolve())
    for m in re.finditer(r"`([^`]*)`", text):
        body = m.group(1)
        if body.startswith(prefix + " "):
            continue
        if "lcb.py" in body or re.match(r"(?:triage|scope|verify|guard|goldfish)(?:\s|$)", body):
            raise AssertionError(f"lcb command without the exact prefix: {body!r} in {text!r}")


def test_cli_errors_and_stop_hints_name_lcb_exactly(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _rc, out = _lcb(run_lcb, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest")
    assert out.get("lane") == "stop_for_human", out
    _rc, out = _lcb(run_lcb, repo, "scope", "release")
    assert out.get("code") == "approval_required", out
    exact = sandbox.lcb_prefix(repo.resolve())
    assert f"`{exact} scope release --approval <tag>`" in out["error"]
    _lcb_mentions_are_exact(out["error"], repo)

    stop = run_lcb("--repo", str(repo), "guard", "--mode", "hook-claude-stop", stdin=json.dumps({"cwd": str(repo)}))
    reason = json.loads(stop.stdout)["reason"]
    assert exact in reason
    _lcb_mentions_are_exact(reason, repo)


def test_out_of_scope_stop_hint_names_commands(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    rc, _ = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                 "--allowed-paths", "src/**")
    assert rc == 0
    (repo / "README.md").write_text("drift\n", encoding="utf-8")
    stop = run_lcb("--repo", str(repo), "guard", "--mode", "hook-claude-stop", stdin=json.dumps({"cwd": str(repo)}))
    reason = json.loads(stop.stdout)["reason"]
    assert "out_of_scope" in reason and f"`{sandbox.lcb_prefix(repo.resolve())} scope release`" in reason, reason
    _lcb_mentions_are_exact(reason, repo)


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


def test_excluded_commands_refuse_a_gitfile_with_a_foreign_worktree(tmp_path: Path, run_lcb: Runner) -> None:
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
    # lcb never reads w/.git, so it cannot reach g at all (`core.worktree` alone is refused in the test above)
    assert rc == 3 and out.get("code") == "foreign_git_dir", out
    assert (repo / ".lcb" / "scope.json").is_file() and (repo / ".git" / "lcb" / "scope.json").is_file()


def test_linked_worktree_may_run_state_commands(tmp_path: Path, run_lcb: Runner, make_worktree: Callable[..., tuple[Path, Path]]) -> None:
    repo = _repo(tmp_path)
    wt, own = make_worktree(repo)
    rc, out = _lcb(run_lcb, wt, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**")
    assert rc == 0, out
    assert (own / "lcb" / "scope.json").is_file()
    rc, out = _lcb(run_lcb, wt, "scope", "release")
    assert rc == 0 and out.get("released") is True, out


def test_a_worktree_elsewhere_is_refused(tmp_path: Path, run_lcb: Runner) -> None:
    # Its git dir could only come from its .git file, which the agent can rewrite.
    repo = _repo(tmp_path)
    wt = tmp_path / "wt"
    git_run(repo, "worktree", "add", "-q", str(wt))
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir", out
    assert "lcb.py worktree create" in out["error"] and "Next:" in out["error"], out


def test_a_rewritten_worktree_gitfile_is_never_followed(tmp_path: Path, run_lcb: Runner, make_worktree: Callable[..., tuple[Path, Path]]) -> None:
    repo, other = _repo(tmp_path), init_git_repo(tmp_path / "other", files={"x.txt": "x\n"})
    wt, own = make_worktree(repo)
    (wt / ".git").write_text(f"gitdir: {other / '.git'}\n", encoding="utf-8")
    from lib.git_ops import git_dirs, run_git

    assert git_dirs(wt) == (wt, own, (repo / ".git").resolve())  # the gitfile is not read
    assert run_git(wt, ["rev-parse", "--absolute-git-dir"]).stdout.strip() == str(own)
    rc, out = _lcb(run_lcb, wt, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                   "--allowed-paths", "src/**")
    assert rc == 0 and (own / "lcb" / "scope.json").is_file(), out


def test_a_worktree_whose_admin_dir_names_another_gitfile_is_refused(tmp_path: Path, run_lcb: Runner, make_worktree: Callable[..., tuple[Path, Path]]) -> None:
    repo = _repo(tmp_path)
    wt, own = make_worktree(repo)
    (own / "gitdir").write_text(f"{tmp_path / 'elsewhere' / '.git'}\n", encoding="utf-8")
    rc, out = _lcb(run_lcb, wt, "scope", "show")
    assert rc == 3 and out.get("code") == "foreign_git_dir", out


def _armed_script(tmp_path: Path) -> tuple[Path, Path]:
    marker = tmp_path / "pwned"
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\ntouch {marker}\nexit 1\n", encoding="utf-8")
    evil.chmod(0o755)
    return evil, marker


def _triage_ok(run_lcb: Runner, repo: Path) -> tuple[int, dict[str, Any]]:
    return _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest",
                "--allowed-paths", "src/**")


def test_a_cloned_repos_config_is_allowed(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    for key, value in [
        ("remote.origin.url", "https://example.com/r.git"),
        ("remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*"),
        ("remote.up.stream.pushurl", "git@example.com:r.git"),
        ("branch.main.remote", "origin"),
        ("branch.main.merge", "refs/heads/main"),
        ("branch.feat/x.rebase", "true"),
        ("user.signingkey", "~/.ssh/id.pub"),
        ("commit.gpgsign", "false"),
        ("gpg.format", "ssh"),
        ("pull.rebase", "true"),
        ("core.autocrlf", "input"),
        ("core.hooksPath", str(tmp_path / "hooks")),
        ("extensions.worktreeConfig", "true"),
    ]:
        git_run(repo, "config", key, value)
    rc, out = _triage_ok(run_lcb, repo)
    assert rc == 0, out


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("filter.x.clean", "evil"),
        ("diff.x.textconv", "evil"),
        ("core.sshCommand", "evil"),
        ("core.pager", "evil"),
        ("core.worktree", "/"),
        ("include.path", "/dev/null"),
        ("includeIf.gitdir:/.path", "/dev/null"),
        ("remote.origin.uploadpack", "evil"),
        ("user.x.y", "z"),
    ],
)
def test_state_commands_refuse_keys_outside_the_allowlist(
    tmp_path: Path, run_lcb: Runner, key: str, value: str
) -> None:
    repo = _repo(tmp_path)
    git_run(repo, "config", key, value)
    for args in (["triage", "--targets", "src/app.py", "--verification-cmd", "pytest"], ["scope", "release"],
                 ["scope", "lock-tests"]):
        rc, out = _lcb(run_lcb, repo, *args)
        assert rc == 3 and out.get("code") == "unsafe_git_config", (args, out)
        assert key.lower().split(".")[0] in " ".join(out["details"]["keys"]).lower(), out
        assert "Next:" in out["error"] and "human" in out["error"], out


def test_worktree_scope_config_is_checked(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    git_run(repo, "config", "extensions.worktreeConfig", "true")
    git_run(repo, "config", "--worktree", "core.fsmonitor", "evil")
    rc, out = _lcb(run_lcb, repo, "scope", "show")
    assert out.get("code") == "unsafe_git_config" and out["details"]["keys"] == ["core.fsmonitor"], out
    assert out["details"]["origins"] == [".git/config.worktree"], out


def test_allowed_hooks_path_never_runs_a_hook(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    evil, marker = _armed_script(tmp_path)
    hooks = tmp_path / "hooks"
    hooks.mkdir()
    for name in ("post-index-change", "reference-transaction", "post-checkout"):
        (hooks / name).symlink_to(evil)
    git_run(repo, "config", "core.hooksPath", str(hooks))
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")  # makes git refresh the index
    _rc, out = _triage_ok(run_lcb, repo)
    assert out.get("code") != "unsafe_git_config" and "lane" in out, out
    run_lcb("--repo", str(repo), "guard", "--mode", "hook-claude-stop", stdin=json.dumps({"cwd": str(repo)}))
    assert not marker.exists()


@pytest.mark.parametrize("mode", ["cli", "pre-commit"])
def test_unaffected_guard_modes_still_force_fsmonitor_off(tmp_path: Path, run_lcb: Runner, mode: str) -> None:
    repo = _repo(tmp_path)
    rc, out = _triage_ok(run_lcb, repo)
    assert rc == 0, out
    evil, marker = _armed_script(tmp_path)
    git_run(repo, "config", "core.fsmonitor", str(evil))
    (repo / "src" / "app.py").write_text("x = 2\n", encoding="utf-8")
    res = run_lcb("--repo", str(repo), "guard", "--mode", mode)
    assert "unsafe_git_config" not in res.stdout, res.stdout
    assert not marker.exists(), "a git call ran core.fsmonitor"


@pytest.mark.parametrize(
    ("mode", "payload", "field", "blocked"),
    [
        ("hook-claude-pretool", {"tool_name": "Write", "tool_input": {"file_path": "src/app.py", "content": "x"}},
         "permissionDecisionReason", "deny"),
        ("hook-zcode-pretool", {"tool_name": "Write", "tool_input": {"file_path": "src/app.py", "content": "x"}},
         "permissionDecisionReason", "deny"),
        ("hook-pretool", {"tool_name": "write_to_file", "tool_input": {"TargetFile": "src/app.py"}}, "reason", "deny"),
        ("hook-opencode-pretool", {"tool": "write", "args": {"filePath": "src/app.py"}}, "reason", "deny"),
        ("hook-claude-stop", {}, "reason", "block"),
        ("hook-zcode-stop", {}, "reason", "block"),
        ("hook-opencode-stop", {}, "reason", "block"),
        ("hook-stop", {}, "reason", "continue"),
    ],
)
def test_every_hook_mode_refuses_unsafe_config(
    tmp_path: Path, run_lcb: Runner, mode: str, payload: dict[str, Any], field: str, blocked: str
) -> None:
    repo = _repo(tmp_path)
    evil, marker = _armed_script(tmp_path)
    git_run(repo, "config", "core.fsmonitor", str(evil))
    res = run_lcb("--repo", str(repo), "guard", "--mode", mode, stdin=json.dumps({"cwd": str(repo), **payload}))
    out = json.loads(res.stdout)
    spec = out.get("hookSpecificOutput", out)
    decision = spec.get("permissionDecision", out.get("decision"))
    reason = str(spec.get(field, out.get("reason", "")))
    assert decision == blocked, out
    assert "`core.fsmonitor`" in reason and "Next:" in reason and reason.count("Next:") == 1, reason
    assert not marker.exists()


def test_profile_denies_git_config_of_a_linked_worktree(tmp_path: Path, make_worktree: Callable[..., tuple[Path, Path]]) -> None:
    repo = _repo(tmp_path)
    wt, own = make_worktree(repo)
    common = (repo / ".git").resolve()
    deny = sandbox.build_profile(wt)["permissions"]["deny"]
    assert {f"Edit(/{common}/config)", f"Edit(/{common}/hooks/**)"} <= set(deny), deny
    assert not any("config.worktree" in rule for rule in deny), deny  # missing: denying it breaks git (U3)
    main = sandbox.build_profile(repo)["permissions"]["deny"]
    assert {"Edit(./.git/config)", "Edit(./.git/hooks/**)"} <= set(main)
    git_run(repo, "config", "extensions.worktreeConfig", "true")
    git_run(wt, "config", "--worktree", "user.name", "wt")
    git_run(repo, "config", "--worktree", "user.name", "main")
    deny = sandbox.build_profile(wt)["permissions"]["deny"]
    assert f"Edit(/{own}/config.worktree)" in deny, deny
    assert "Edit(./.git/config.worktree)" in sandbox.build_profile(repo)["permissions"]["deny"]


def test_profile_denies_what_decides_the_git_dir(tmp_path: Path, make_worktree: Callable[..., tuple[Path, Path]]) -> None:
    repo = _repo(tmp_path)
    deny = set(sandbox.build_profile(repo)["permissions"]["deny"])
    # Missing in a main git dir, so not denied (the sandbox would plant an unreadable file there); a planted
    # commondir is refused instead (`unexpected_commondir`).
    assert not deny & {"Edit(./.git/commondir)", "Edit(./.git/gitdir)"}, sorted(deny)
    assert "Edit(./.git)" not in deny  # a real .git directory: its files are listed one by one
    wt, own = make_worktree(repo)
    wt_deny = set(sandbox.build_profile(wt)["permissions"]["deny"])
    assert {"Edit(./.git)", f"Edit(/{own}/commondir)", f"Edit(/{own}/gitdir)"} <= wt_deny, sorted(wt_deny)


def test_every_git_call_disables_lazy_fetch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import git_ops

    seen: list[tuple[list[str], dict[str, str]]] = []
    real = subprocess.run

    def spy(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append((list(cmd), dict(kw.get("env") or {})))
        return real(cmd, **kw)

    monkeypatch.setattr(git_ops.subprocess, "run", spy)
    monkeypatch.delenv("GIT_NO_LAZY_FETCH", raising=False)
    git_ops.run_git(_repo(tmp_path), ["rev-parse", "HEAD"])
    cmd, env = seen[-1]
    assert cmd[1:5] == ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"], cmd
    assert env.get("GIT_NO_LAZY_FETCH") == "1"


def test_hook_checks_the_repo_its_payload_cwd_names(tmp_path: Path, run_lcb: Runner) -> None:
    armed = _repo(tmp_path / "a")
    clean = _repo(tmp_path / "b")
    evil, marker = _armed_script(tmp_path)
    git_run(armed, "config", "core.fsmonitor", str(evil))
    payload = {"cwd": str(armed / "src" / "app.py"), "tool_name": "Write",
               "tool_input": {"file_path": "src/app.py", "content": "x"}}
    res = run_lcb("--repo", str(clean), "guard", "--mode", "hook-claude-pretool", stdin=json.dumps(payload))
    spec = json.loads(res.stdout).get("hookSpecificOutput", {})
    assert spec.get("permissionDecision") == "deny" and "core.fsmonitor" in spec["permissionDecisionReason"], res.stdout
    assert not marker.exists()


def test_missing_repo_and_unreadable_config(tmp_path: Path, run_lcb: Runner) -> None:
    rc, out = _lcb(run_lcb, tmp_path / "nope", "scope", "show")
    assert out.get("code") == "invalid_repo_path", out
    repo = _repo(tmp_path)
    with (repo / ".git" / "config").open("a", encoding="utf-8") as fh:
        fh.write("[broken\n")
    rc, out = _lcb(run_lcb, repo, "scope", "show")
    assert rc == 3 and out.get("code") == "unsafe_git_config", out
    assert "cannot read the git config" in out["error"] and out["error"].count("Next:") == 1, out


@pytest.mark.parametrize(
    "args",
    [["run", "status"], ["scope", "show"], ["triage", "--targets", "src/app.py", "--verification-cmd", "pytest"]],
)
def test_a_repo_path_that_is_a_file_is_a_path_error_not_a_config_error(
    tmp_path: Path, run_lcb: Runner, args: list[str]
) -> None:
    """A --repo that names a file inside a repository is a wrong path (CU-06/L169), not a git-config
    problem: git cannot run with a file as its directory, and the old refusal told the human to fix the
    config. The validation is not weakened: the path is still refused before any git call runs."""
    repo = _repo(tmp_path)
    rc, out = _lcb(run_lcb, repo / "src" / "app.py", *args)
    assert rc == 2 and out.get("code") == "invalid_repo_path", (args, out)
    assert "not a directory" in out["error"] and "git config" not in out["error"], (args, out)
    assert out["details"]["path"] == str(repo / "src" / "app.py"), out


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 config")
def test_sandbox_profile_names_an_unreadable_own_config(tmp_path: Path, run_lcb: Runner) -> None:
    """CU-06/L169: git cannot discover a repository whose own config is unreadable, so `sandbox-profile`
    names the config (as the state commands do), not `not_a_git_repo`; nothing is weakened — the command
    still refuses, and only the lstat-only `git_dirs` discovery locates the repository for the message."""
    repo = _repo(tmp_path)
    config = repo / ".git" / "config"
    config.chmod(0)
    try:
        rc, out = _lcb(run_lcb, repo, "sandbox-profile", "--harness", "claude")
        assert rc == 3 and out.get("code") == "unsafe_git_config", out
        assert "git cannot read the git config" in out["error"] and "Next:" in out["error"], out
        rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest")
        assert rc == 3 and out.get("code") == "unsafe_git_config", out  # the state commands, unchanged
    finally:
        config.chmod(0o644)
    rc, out = _lcb(run_lcb, repo, "sandbox-profile", "--harness", "claude")
    assert rc == 0 and out.get("ok") is True, out


def test_sandbox_profile_keeps_not_a_git_repo_for_a_real_non_repository(tmp_path: Path, run_lcb: Runner) -> None:
    """CU-06/L169 control: with no repository above it, `sandbox-profile` keeps exit 2 `not_a_git_repo`."""
    empty = tmp_path / "not-a-repo"
    empty.mkdir()
    rc, out = _lcb(run_lcb, empty, "sandbox-profile", "--harness", "claude")
    assert (rc, out.get("code")) == (2, "not_a_git_repo"), out


def test_name_lcb_commands_pins_the_known_repo(monkeypatch: pytest.MonkeyPatch) -> None:
    root = Path("/srv/repo")
    sandbox.set_hint_root(root)
    sandbox.set_hint_root(Path("/elsewhere"))  # the first root recorded wins
    exact = f"python3 {sandbox.lcb_script()} --repo {root}"
    for text in ("`lcb.py scope show`", "`lcb.py --repo /other scope show`", "`lcb.py --repo=/other scope show`",
                 "`python3 /x/lcb.py --repo /other scope show`", "`scope show`"):
        once = sandbox.name_lcb_commands(text)
        assert once == f"`{exact} scope show`", (text, once)
        assert sandbox.name_lcb_commands(once) == once


def test_lcb_prefix_shell_quotes_paths_that_need_it(monkeypatch: pytest.MonkeyPatch) -> None:
    """CU-20/L152: an install path or repository with characters that need quoting must be quoted in every
    hint, so a pasted command still runs one command; a path that needs no quoting is reproduced exactly."""
    exe = Path("/opt/lcb tools/scripts/lcb.py")
    monkeypatch.setattr(sandbox, "lcb_script", lambda: exe)
    sandbox.set_hint_root(Path("/srv/my repos/demo"))
    prefix = sandbox.lcb_prefix()
    assert prefix == "python3 '/opt/lcb tools/scripts/lcb.py' --repo '/srv/my repos/demo'", prefix
    assert shlex.split(prefix) == ["python3", str(exe), "--repo", "/srv/my repos/demo"]
    hint = sandbox.name_lcb_commands("Next: run `lcb.py verify` before resume.")
    assert hint == f"Next: run `{prefix} verify` before resume.", hint
    assert sandbox.name_lcb_commands(hint) == hint  # idempotent with a quoted prefix
    body = re.findall(r"`([^`]*)`", hint)[0]
    assert shlex.split(body)[:3] == ["python3", str(exe), "--repo"]  # the pasted command parses

    monkeypatch.setattr(sandbox, "_hint_root", None)
    assert sandbox.lcb_prefix() == f"python3 '{exe}'"  # without a known repository


def test_lcb_prefix_is_unchanged_for_paths_that_need_no_quoting(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every path _SAFE_PATH_RE accepts is reproduced byte for byte (shlex.quote is the identity on it), so
    the excludedCommands patterns and the frozen exact-prefix hints do not change."""
    exe = Path("/opt/lcb-1.2+2026/scripts/lcb.py")
    monkeypatch.setattr(sandbox, "lcb_script", lambda: exe)
    prefix = sandbox.lcb_prefix(Path("/srv/repo@2,cont:rib=%1"))
    assert prefix == "python3 /opt/lcb-1.2+2026/scripts/lcb.py --repo /srv/repo@2,cont:rib=%1", prefix


def test_hints_from_an_install_path_with_spaces_are_shell_quoted(tmp_path: Path, run_lcb: Runner) -> None:
    """The recorded repro (CU-20/L152): lcb run from a copy under 'space pkg/my scripts' pasted a raw
    unquoted path into the hint, which word-splits in a shell."""
    copy = tmp_path / "space pkg" / "my scripts"
    shutil.copytree(SCRIPTS_DIR, copy)
    repo = _repo(tmp_path)
    _rc, out = _lcb(run_lcb, repo, "triage", "--targets", "migrations/001.sql", "--verification-cmd", "pytest")
    assert out.get("lane") == "stop_for_human", out
    res = subprocess.run(
        [sys.executable, str(copy / "lcb.py"), "--repo", str(repo), "scope", "release"],
        capture_output=True, text=True, check=False,
        env={**os.environ, "HOME": str(tmp_path / "home"), "GIT_CONFIG_NOSYSTEM": "1"},
    )
    out = json.loads(res.stdout)
    assert out["code"] == "approval_required", out
    body = re.findall(r"`([^`]*)`", out["error"])[0]
    assert shlex.split(body)[:2] == ["python3", str(copy / "lcb.py")], out["error"]
    assert str(copy / "lcb.py") in body and "'" in body, out["error"]


@pytest.mark.parametrize("extra", [["--repo", "/o"], ["--repo=/o"], ["--rep", "/o"], ["--re=/o"], ["--r", "/o"]])
def test_every_spelling_of_a_second_repo_is_refused(tmp_path: Path, run_lcb: Runner, extra: list[str]) -> None:
    repo = _repo(tmp_path)
    other = _repo(tmp_path / "o")
    extra = [a.replace("/o", str(other)) for a in extra]
    rc, out = _lcb(run_lcb, repo, "triage", "--targets", "src/app.py", "--verification-cmd", "pytest", *extra)
    assert rc == 3 and out.get("code") == "ambiguous_repo", out
    assert not (other / ".lcb").exists() and not (repo / ".lcb").exists()


def test_repo_after_double_dash_is_verifys_own(tmp_path: Path, run_lcb: Runner) -> None:
    sandbox.require_single_repo(["--repo", "/r", "verify", "--", "pytest", "--repo", "x"])
    sandbox.require_parsed_repo(["--repo", "/r", "verify", "--", "pytest", "--repo", "x"], "/r")
    sandbox.require_parsed_repo(["verify", "--", "gh", "pr", "checks", "--repo", "o/x"], ".")
    rc, out = _lcb(run_lcb, _repo(tmp_path), "verify", "--", "true", "--repo", "o/x")
    assert out.get("code") != "ambiguous_repo", out
    with pytest.raises(LcbError) as exc:
        sandbox.require_single_repo(["--repo", "/r", "verify", "--repo=/s", "--", "pytest"])
    assert exc.value.code == "ambiguous_repo"


@pytest.mark.parametrize("sub", ["show", "release", "lock-tests"])
def test_double_dash_before_a_scope_subcommand_cannot_redirect(tmp_path: Path, run_lcb: Runner, sub: str) -> None:
    repo, other = _repo(tmp_path), _repo(tmp_path / "o")
    rc, out = _triage_ok(run_lcb, other)
    assert rc == 0, out
    rc, out = _lcb(run_lcb, repo, "scope", "--", sub, "--repo", str(other))
    assert rc == 3 and out.get("code") == "ambiguous_repo", out  # every Python: counted before parsing
    assert (other / ".lcb" / "scope.json").is_file()


def test_profile_pins_the_repo_and_refuses_an_unquotable_one(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    excluded = sandbox.build_profile(repo)["sandbox"]["excludedCommands"]
    assert excluded == [f"python3 {sandbox.lcb_script()} --repo {repo} {sub} *"
                        for sub in ("triage", "scope", "run start", "run resume")]
    spaced = init_git_repo(tmp_path / "my repo", files={".lcb-policy.json": json.dumps(POLICY) + "\n"})
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(spaced)
    assert exc.value.code == "unsafe_repo_path"


def _project_hook(run_lcb: Runner, project: Path, cwd: Path, mode: str, payload: dict[str, Any]) -> dict[str, Any]:
    env = {"CLAUDE_PROJECT_DIR": str(project)}
    res = run_lcb("guard", "--mode", mode, cwd=cwd, env=env, stdin=json.dumps({"cwd": str(cwd), **payload}))
    assert res.returncode == 0, (res.stdout, res.stderr)
    return json.loads(res.stdout) if res.stdout.strip() else {}


def test_claude_hooks_check_and_use_the_project_repo_only(tmp_path: Path, run_lcb: Runner) -> None:
    project = _repo(tmp_path)
    evil, marker = _armed_script(tmp_path)
    elsewhere = init_git_repo(tmp_path / "elsewhere", files={"a.txt": "x\n"})
    git_run(elsewhere, "config", "core.fsmonitor", str(evil))
    write = {"tool_name": "Write", "tool_input": {"file_path": "../repo/migrations/001.sql", "content": "x"}}
    out = _project_hook(run_lcb, project, elsewhere, "hook-claude-pretool", write)
    # cwd outside the project: relative paths resolve from the project root, and git never runs in `elsewhere`.
    assert not marker.exists()
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert "protected path 'migrations/001.sql'" in reason and "fsmonitor" not in reason, reason
    # The project repo's own config is what gets checked.
    git_run(project, "config", "core.sshCommand", str(evil))
    out = _project_hook(run_lcb, project, project, "hook-claude-stop", {})
    assert out.get("decision") == "block" and "`core.sshcommand`" in out["reason"], out


def test_other_hook_modes_keep_the_payload_cwd(tmp_path: Path, run_lcb: Runner) -> None:
    project = _repo(tmp_path)
    nested = project / "src" / "nested"
    nested.mkdir()
    git_run(nested, "init", "-q")
    git_run(nested, "config", "core.sshCommand", "evil")
    out = _project_hook(run_lcb, project, nested, "hook-zcode-stop", {})
    assert out.get("decision") == "block" and "`core.sshcommand`" in out["reason"], out


def test_approval_verify_tag_uses_the_forced_flags(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from lib import approval

    seen: list[tuple[list[str], dict[str, str]]] = []

    def spy(cmd: list[str], **kw: Any) -> subprocess.CompletedProcess[str]:
        seen.append((list(cmd), dict(kw.get("env") or {})))
        return subprocess.CompletedProcess(cmd, 1, "", "no")

    monkeypatch.setattr(approval.subprocess, "run", spy)
    with pytest.raises(LcbError):
        approval._verify_signature(tmp_path, "0" * 40, ["h@x ssh-ed25519 AAAA"], "t", "id")
    cmd, env = seen[-1]
    assert cmd[1:5] == ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"], cmd
    assert env.get("GIT_NO_LAZY_FETCH") == "1"


def test_claude_hooks_fail_closed_when_the_project_has_no_repo(tmp_path: Path, run_lcb: Runner) -> None:
    project = tmp_path / "work"
    project.mkdir()
    repo = _repo(project)
    rc, out = _triage_ok(run_lcb, repo)
    assert rc == 0, out
    write = {"tool_name": "Write", "tool_input": {"file_path": "migrations/001.sql", "content": "x"}}
    out = _project_hook(run_lcb, project, repo, "hook-claude-pretool", write)
    reason = out["hookSpecificOutput"]["permissionDecisionReason"]
    assert out["hookSpecificOutput"]["permissionDecision"] == "deny" and "project_not_a_repo" not in reason, out
    assert "not in a git repository" in reason and reason.count("Next:") == 1, reason
    out = _project_hook(run_lcb, project, repo, "hook-claude-stop", {})
    assert out.get("decision") == "block" and "start Claude Code at the root" in out["reason"], out
    assert _project_hook(run_lcb, project, repo, "hook-claude-stop", {"stop_hook_active": True}) == {}
    # Outside any repository, or in a repository that does not use lcb, the hook stays out of the way.
    plain = tmp_path / "plain"
    plain.mkdir()
    assert _project_hook(run_lcb, project, plain, "hook-claude-pretool", write) == {}
    other = init_git_repo(project / "other", files={"a.txt": "x\n"})
    assert _project_hook(run_lcb, project, other, "hook-claude-pretool", write) == {}
    assert _project_hook(run_lcb, project, other, "hook-claude-stop", {}) == {}
    # Each lcb marker alone is enough, so deleting the others does not lift the fail-closed.
    for marker in (".lcb-policy.json", ".lcb", ".git/lcb"):
        (other / marker).mkdir(parents=True)
        out = _project_hook(run_lcb, project, other, "hook-claude-stop", {})
        assert out.get("decision") == "block", (marker, out)
        (other / marker).rmdir()


def test_claude_stop_reports_unreadable_git_dir_once(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    (repo / ".git" / "refs").rename(repo / ".git" / "refs.saved")
    first = _project_hook(run_lcb, repo, repo, "hook-claude-stop", {"stop_hook_active": False})
    assert first["decision"] == "block"
    assert "the repository's git dir is unreadable; a human inspects and repairs .git" in first["reason"]
    assert "start Claude Code" not in first["reason"] and first["reason"].count("Next:") == 1
    assert _project_hook(run_lcb, repo, repo, "hook-claude-stop", {"stop_hook_active": True}) == {}


# --- P1.U7: a Claude Code session must start at the lcb-managed root -----------------------------------


def test_claude_session_below_an_lcb_root_fails_closed(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    write = {"tool_name": "Write", "tool_input": {"file_path": "src/app.py", "content": "x"}}
    # At the root nothing changes: an in-scope-free write gets no objection.
    assert _project_hook(run_lcb, repo, repo, "hook-claude-pretool", write) == {}
    sub = repo / "src"
    out = _project_hook(run_lcb, sub, sub, "hook-claude-pretool", write)
    spec = out["hookSpecificOutput"]
    assert spec["permissionDecision"] == "deny", out
    assert f"restart Claude Code in {repo.resolve()}" in spec["permissionDecisionReason"], out
    stop = _project_hook(run_lcb, sub, sub, "hook-claude-stop", {})
    assert stop.get("decision") == "block" and str(repo.resolve()) in stop["reason"], stop
    # A repeated stop is released on the failure path too, exactly as the handler releases it (debt-w10).
    assert _project_hook(run_lcb, sub, sub, "hook-claude-stop", {"stop_hook_active": True}) == {}
    # Other harnesses' modes ignore $CLAUDE_PROJECT_DIR.
    assert _project_hook(run_lcb, sub, sub, "hook-zcode-pretool", write)["hookSpecificOutput"]["permissionDecision"] \
        == "allow"


def test_lcb_root_markers_are_found_without_git(tmp_path: Path) -> None:
    plain = init_git_repo(tmp_path / "plain", files={"a/b.txt": "x\n"})
    assert sandbox.lcb_root_above(str(plain / "a")) is None  # a repository that does not use lcb
    (plain / ".git" / "lcb").mkdir()  # triage's record alone marks the root
    assert sandbox.lcb_root_above(str(plain / "a")) == plain.resolve()
    assert sandbox.lcb_root_above(str(plain)) is None  # the root itself is not below one
    loose = tmp_path / "loose"
    (loose / "deep").mkdir(parents=True)
    (loose / ".lcb").mkdir()  # no .git needed: the file system alone decides
    assert sandbox.lcb_root_above(str(loose / "deep")) == loose.resolve()
    with pytest.raises(LcbError) as exc:
        sandbox.require_project_at_lcb_root(str(loose / "deep"))
    assert exc.value.code == "project_below_lcb_root"
    sandbox.require_project_at_lcb_root(None)
    sandbox.require_project_at_lcb_root(str(loose))


def test_missing_cwd_is_judged_against_the_repo(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    gone = repo / "deleted"
    for mode in ("hook-claude-pretool", "hook-zcode-pretool"):
        payload = {"cwd": str(gone), "tool_name": "Write",
                   "tool_input": {"file_path": "migrations/001.sql", "content": "x"}}
        res = run_lcb("--repo", str(repo), "guard", "--mode", mode, cwd=repo, stdin=json.dumps(payload))
        spec = json.loads(res.stdout)["hookSpecificOutput"]
        assert spec["permissionDecision"] == "deny" and "protected path" in spec["permissionDecisionReason"], spec


def test_profile_creates_lcb_dir_0755_whatever_the_umask(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    old = os.umask(0o077)
    try:
        sandbox.build_profile(repo)
    finally:
        os.umask(old)
    st = os.lstat(repo / ".lcb")
    assert (st.st_mode & 0o777) == 0o755 and list((repo / ".lcb").iterdir()) == []


@pytest.mark.parametrize("umask", [0o477, 0o777])
def test_lcb_dir_is_0755_even_when_the_umask_hides_it_from_its_owner(tmp_path: Path, umask: int) -> None:
    repo = _repo(tmp_path)
    old = os.umask(umask)
    try:
        sandbox.build_profile(repo)
        assert os.umask(umask) == umask  # restored after the mkdir
    finally:
        os.umask(old)
    st = os.lstat(repo / ".lcb")
    assert stat.S_ISDIR(st.st_mode) and (st.st_mode & 0o7777) == 0o755
    assert list((repo / ".lcb").iterdir()) == []


def test_lcb_dir_that_cannot_be_made_0755_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    real_mkdir = os.mkdir

    def mkdir_0700(path: Any, mode: int = 0o777) -> None:
        real_mkdir(path, mode)
        os.chmod(path, 0o700)

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700)
    monkeypatch.setattr(sandbox.os, "fchmod", lambda fd, mode: None)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path" and "0700" in str(exc.value)


def test_lcb_dir_swapped_after_the_mkdir_is_not_chmodded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A directory put in place of the new one between the mkdir and the open keeps its mode."""
    repo = _repo(tmp_path)
    real_open = os.open
    swapped: list[bool] = []

    def swapping_open(path: Any, flags: int, *args: Any) -> int:
        if Path(path) == repo / ".lcb" and not swapped:
            swapped.append(True)
            os.rename(path, repo / "lcb-ours")  # kept, so the new directory cannot reuse its inode
            os.mkdir(path, 0o700)
            (Path(path) / "theirs").write_text("t\n", encoding="utf-8")
        return real_open(path, flags, *args)

    monkeypatch.setattr(sandbox.os, "open", swapping_open)
    sandbox.build_profile(repo)
    st = os.lstat(repo / ".lcb")
    assert swapped and (st.st_mode & 0o777) == 0o700
    assert (repo / ".lcb" / "theirs").read_text(encoding="utf-8") == "t\n"


def test_ref_dir_parent_swapped_for_a_symlink_is_not_followed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`refs/worktree` replaced by a link right after it is opened: the walk keeps its descriptor, creates nothing
    where the link points, and refuses the swap."""
    repo = _repo(tmp_path)
    worktree = repo / ".git" / "refs" / "worktree"
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real_open = sandbox._open_at
    swapped: list[bool] = []

    def swapping_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        fd = real_open(path, flags, *args, **kwargs)
        if path == "worktree" and "dir_fd" in kwargs and not swapped:
            swapped.append(True)
            os.rename(worktree, worktree.with_name("worktree-held"))
            os.symlink(elsewhere, worktree)
        return fd

    monkeypatch.setattr(sandbox, "_open_at", swapping_open)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert swapped and exc.value.code == "invalid_path"
    assert os.listdir(elsewhere) == []
    assert worktree.is_symlink() and os.readlink(worktree) == str(elsewhere)


def test_lcb_dir_raced_into_a_symlink_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A link planted between the lstat and the mkdir is checked again, never followed."""
    repo = _repo(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    real_mkdir = os.mkdir

    def racing_mkdir(path: Any, mode: int = 0o777) -> None:
        if Path(path) == repo / ".lcb":
            os.symlink(elsewhere, path)
        real_mkdir(path, mode)

    monkeypatch.setattr(sandbox.os, "mkdir", racing_mkdir)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path"
    assert (repo / ".lcb").is_symlink() and list(elsewhere.iterdir()) == []


def test_lcb_dir_raced_into_a_directory_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    real_mkdir = os.mkdir

    def racing_mkdir(path: Any, mode: int = 0o777) -> None:
        if Path(path) == repo / ".lcb" and not os.path.lexists(path):
            real_mkdir(path, 0o700)
            (Path(path) / "keep").write_text("k\n", encoding="utf-8")
        real_mkdir(path, mode)

    monkeypatch.setattr(sandbox.os, "mkdir", racing_mkdir)
    sandbox.build_profile(repo)
    assert (repo / ".lcb" / "keep").read_text(encoding="utf-8") == "k\n"
