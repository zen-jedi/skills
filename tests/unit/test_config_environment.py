"""W18. Check config paths supplied to Git in the command, independent of the hook environment."""

from __future__ import annotations

import os
import subprocess

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

POLICY = {"protected_paths": ["migrations/**"]}
SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    root = init_git_repo(tmp_path_factory.mktemp("config-env") / "repo",
                         files={"src/user.cfg": "", "migrations/db.cfg": ""})
    (root / "src/alias").symlink_to("../migrations/db.cfg")
    return root


def check(repo, line, scope=None, policy=POLICY):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", [
    "GIT_CONFIG=migrations/db.cfg git config key.name value",
    "GIT_CONFIG='migrations/new file' git config set key.name value",
    "GIT_CONFIG=db.cfg git -C src -C ../migrations config --unset key.name",
    "GIT_CONFIG=src/alias git config key.name value",
    "GIT_CONFIG=src/a GIT_CONFIG=migrations/db.cfg git config key.name value",
    "GIT_CONFIG=migrations/db.cfg git config --file src/a --no-file key.name value",
    "env GIT_CONFIG=migrations/db.cfg git config --add key.name value",
    "env -u EXAMPLE -- GIT_CONFIG=migrations/db.cfg git config key.name value",
    "env -C migrations GIT_CONFIG=db.cfg git config --remove-section key",
    "env - GIT_CONFIG=migrations/db.cfg git config key.name value",
    "GIT_CONFIG_GLOBAL=migrations/db.cfg git -C src config --global key.name value",
    "GIT_CONFIG_SYSTEM=migrations/db.cfg git -C src config --system key.name value",
    "env GIT_CONFIG_GLOBAL=migrations/db.cfg git config set --gl key.name value",
    "env GIT_CONFIG_SYSTEM=migrations/db.cfg git config --sy --unset key.name",
    "GIT_CONFIG_GLOBAL=migrations/db.cfg git config set --g key.name value",
    "GIT_CONFIG_GLOBAL=migrations/db.cfg git config --global --no-system key.name value",
    "GIT_CONFIG_SYSTEM=migrations/db.cfg git config --system --no-global key.name value",
    "GIT_CONFIG_SYSTEM=migrations/db.cfg git config --system --global --no-global key.name value",
])
def test_selected_config_file_is_protected(repo, line):
    for scope in (None, SCOPE):
        reason = check(repo, line, scope)
        assert "protected" in (reason or "").lower() and "Next:" in reason
        assert check(repo, line, scope, policy=None) is None


@pytest.mark.parametrize("line", [
    "GIT_CONFIG=migrations/db.cfg git config key.name",
    "env GIT_CONFIG=migrations/db.cfg git config --get-regexp key value",
    "GIT_CONFIG_GLOBAL=migrations/db.cfg git config --global --list",
    "GIT_CONFIG_SYSTEM=migrations/db.cfg git config get --system key.name",
    "GIT_CONFIG=migrations/db.cfg git config -fsrc/user.cfg key.name value",
    "GIT_CONFIG=migrations/db.cfg GIT_CONFIG=src/user.cfg git config key.name value",
    "GIT_CONFIG_GLOBAL=migrations/db.cfg git config --global --no-global key.name value",
    "GIT_CONFIG_GLOBAL=migrations/db.cfg git config --system key.name value",
    "GIT_CONFIG_SYSTEM=migrations/db.cfg git config key.name value",
    "GIT_CONFIG=src/user.cfg git config key.name GIT_CONFIG=migrations/db.cfg",
    "env git config key.name GIT_CONFIG=migrations/db.cfg",
    "env -a GIT_CONFIG=migrations/db.cfg git config key.name value",
    "GIT_CONFIG=migrations/db.cfg git status && git config key.name value",
    "git config --global key.name value",
])
def test_only_selected_command_local_paths_affect_writes(repo, line, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG", "migrations/db.cfg")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "migrations/db.cfg")
    for scope in (None, SCOPE):
        assert check(repo, line, scope) is None


@pytest.mark.parametrize("line", [
    'GIT_CONFIG="$DEST" git config key.name value',
    'env GIT_CONFIG_GLOBAL="$DEST" git config --global key.name value',
    'GIT_CONFIG=db.cfg git -C "$DIR" config key.name value',
])
def test_unknown_selected_path_is_not_guessed(repo, line):
    assert "Next:" in (check(repo, line) or "")


def test_explicit_destination_and_key_checks_still_apply(repo):
    assert "protected" in check(repo, "GIT_CONFIG=src/a git config -f migrations/db.cfg key.name value")
    assert "hooksPath" in check(repo, "env GIT_CONFIG=src/a git config core.hooksPath src", SCOPE)
    assert "protected" in check(repo, "GIT_CONFIG=src/alias git config --edit")
    assert "editor" in check(repo, "GIT_CONFIG=src/alias git config --edit", SCOPE, policy=None)


def test_global_path_follows_the_selected_checkout(tmp_path):
    outer = init_git_repo(tmp_path / "outer")
    init_git_repo(outer / "nested", files={"src/file": ""})
    line = "GIT_CONFIG_GLOBAL=site.cfg git -C nested/src config --global example.key value"
    assert "protected" in check(outer, line, policy={"protected_paths": ["nested/site.cfg"]})
    assert check(outer, line, policy={"protected_paths": ["site.cfg"]}) is None
    assert "Next:" in check(outer, line.replace("nested/src", ".."))


@pytest.mark.parametrize(("key", "flags", "expected"), [
    ("GIT_CONFIG", [], "src/site.cfg"),
    ("GIT_CONFIG", ["--file", "chosen.cfg"], "src/chosen.cfg"),
    ("GIT_CONFIG_GLOBAL", ["--global"], "site.cfg"),
])
def test_relative_destinations_agree_with_git(tmp_path, key, flags, expected):
    root = init_git_repo(tmp_path / "repo", files={"src/app": ""})
    env = {"HOME": str(tmp_path), "PATH": os.environ["PATH"], "GIT_CONFIG_NOSYSTEM": "1", key: "site.cfg"}
    cmd = ["git", "-C", "src", "config", *flags, "example.key", "value"]
    subprocess.run(cmd, cwd=root, env=env, check=True)
    assert [p.relative_to(root).as_posix() for p in root.rglob("*.cfg")] == [expected]
    line = f"{key}=site.cfg " + " ".join(cmd)
    assert "protected" in check(root, line, policy={"protected_paths": [expected]})
    assert check(root, line, policy={"protected_paths": ["unrelated.cfg"]}) is None
