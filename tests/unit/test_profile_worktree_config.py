"""P1.U3: protect worktree-specific Git configuration at profile generation."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from lcb_worktree import lcb_worktree

from conftest import git_run, init_git_repo
from lib import sandbox
from lib.git_ops import LcbError


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    policy = {
        "schema_version": "1.0",
        "verify_commands": [["pytest"]],
        "ci_commands": [["pytest"]],
        "protected_paths": ["db/"],
        "locked_tests": [],
        "approvers": [],
    }
    return init_git_repo(tmp_path / "repo", files={".lcb-policy.json": json.dumps(policy)})


@pytest.mark.parametrize("value", ["true", "on", "1"])
def test_enabled_profile_prepares_a_readable_git_config_before_denying_it(repo: Path, value: str) -> None:
    git_run(repo, "config", "extensions.worktreeConfig", value)
    config = repo / ".git/config.worktree"
    assert not config.exists()
    before = git_run(repo, "config", "--list", "--show-origin").stdout
    settings = sandbox.build_profile(repo)
    assert "Edit(./.git/config.worktree)" in settings["permissions"]["deny"]
    assert stat.S_ISREG(config.lstat().st_mode) and config.read_bytes() == b""
    assert git_run(repo, "config", "--list", "--show-origin").stdout == before
    assert sandbox.build_profile(repo) == settings


@pytest.mark.parametrize("value", [None, "false", "off", "0"])
def test_disabled_profile_neither_creates_nor_denies_a_missing_file(repo: Path, value: str | None) -> None:
    if value is not None:
        git_run(repo, "config", "extensions.worktreeConfig", value)
    settings = sandbox.build_profile(repo)
    assert not os.path.lexists(repo / ".git/config.worktree")
    assert "Edit(./.git/config.worktree)" not in settings["permissions"]["deny"]


def test_linked_profile_protects_its_own_and_the_common_config(
    repo: Path, clean_home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    wt = lcb_worktree(monkeypatch, clean_home, repo, "topic")
    git_run(repo, "config", "extensions.worktreeConfig", "true")
    own = Path(git_run(wt, "rev-parse", "--absolute-git-dir").stdout.strip())
    common = repo / ".git"
    assert own != common
    deny = sandbox.build_profile(wt)["permissions"]["deny"]
    for directory in (own, common):
        assert f"Edit(/{directory}/config.worktree)" in deny
        assert (directory / "config.worktree").read_bytes() == b""
    assert git_run(wt, "rev-parse", "HEAD").stdout == git_run(repo, "rev-parse", "HEAD").stdout


def test_existing_worktree_config_is_preserved_in_place(repo: Path) -> None:
    git_run(repo, "config", "extensions.worktreeConfig", "true")
    git_run(repo, "config", "--worktree", "user.name", "Local Name")
    config = repo / ".git/config.worktree"
    before = config.stat()
    original = config.read_bytes()
    assert "Edit(./.git/config.worktree)" in sandbox.build_profile(repo)["permissions"]["deny"]
    assert config.read_bytes() == original
    assert config.stat().st_ino == before.st_ino and config.stat().st_mtime_ns == before.st_mtime_ns
    assert git_run(repo, "config", "user.name").stdout.strip() == "Local Name"


def test_symlink_cannot_stand_in_for_the_file_being_denied(repo: Path, tmp_path: Path) -> None:
    git_run(repo, "config", "extensions.worktreeConfig", "true")
    external = tmp_path / "external"
    external.write_text("[user]\n\tname = external\n", encoding="utf-8")
    config = repo / ".git/config.worktree"
    config.symlink_to(external)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path" and "config.worktree" in str(exc.value)
    assert config.is_symlink() and external.read_text() == "[user]\n\tname = external\n"


def test_failing_config_lookup_is_not_a_disabled_extension(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run = sandbox.run_git

    def fail_lookup(root, args, **kwargs):
        if "extensions.worktreeConfig" in args:
            return subprocess.CompletedProcess(args, 128, "", "cannot inspect local configuration")
        return run(root, args, **kwargs)

    monkeypatch.setattr(sandbox, "run_git", fail_lookup)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "unsafe_git_config" and "Next:" in str(exc.value)


def test_failed_creation_never_publishes_a_partial_profile(
    repo: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    git_run(repo, "config", "extensions.worktreeConfig", "yes")
    real_open = sandbox._open_at

    def deny_create(name, flags, *args, **kwargs):
        if name == "config.worktree" and flags & os.O_CREAT:
            raise PermissionError("read-only directory")
        return real_open(name, flags, *args, **kwargs)

    monkeypatch.setattr(sandbox, "_open_at", deny_create)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path" and "Next:" in str(exc.value)
    assert not (repo / ".git/config.worktree").exists()


def test_profile_cli_in_a_restrictive_umask_keeps_git_readable(repo: Path, run_lcb) -> None:
    git_run(repo, "config", "extensions.worktreeConfig", "true")
    sandbox.build_profile(repo)  # prepare the unrelated profile directories
    config = repo / ".git/config.worktree"
    config.unlink(missing_ok=True)
    old = os.umask(0o777)
    try:
        result = run_lcb("--repo", str(repo), "sandbox-profile", "--harness", "claude")
    finally:
        os.umask(old)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Edit(./.git/config.worktree)" in json.loads(result.stdout)["settings"]["permissions"]["deny"]
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert git_run(repo, "config", "--worktree", "--list").stdout == ""
