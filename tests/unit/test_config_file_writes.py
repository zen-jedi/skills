"""W18. A Git configuration file can be an ordinary file protected by the committed policy."""

from __future__ import annotations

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
    root = init_git_repo(
        tmp_path_factory.mktemp("config-files") / "repo",
        files={"src/user.cfg": "", "migrations/001.sql": "[key]\n\tname = seed\n"},
    )
    (root / "src/alias").symlink_to("../migrations/001.sql")
    return root


def check(repo, line, scope=None, policy=POLICY):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("args", [
    "--file migrations/001.sql key.name value", "--file=migrations/new.sql key.name value",
    "-f migrations/001.sql -- key.name value", "-fmigrations/001.sql key.name -l",
    "-zfmigrations/001.sql key.name value", "--fil migrations/001.sql --unset key.name",
    "--unset-all --file migrations/001.sql key.name", "--add --file migrations/001.sql key.name value",
    "--file migrations/001.sql --replace-all key.name value", "--file migrations/001.sql --remove-section key",
    "--file migrations/001.sql --rename-section key changed", "-e -f migrations/001.sql",
    "--file migrations/001.sql key.name --no-file", "-ef migrations/001.sql",
    "--file migrations/001.sql --edit", "edit --file migrations/001.sql",
    "set --fil=migrations/new.sql key.name value", "set --type bool -fmigrations/new.sql key.name true",
    "set --comm --file=src/user.cfg --file migrations/new.sql key.name value",
    "set --file migrations/001.sql key.name --file=src/user.cfg",
    "set --file src/user.cfg --file migrations/001.sql key.name value",
    "unset --file migrations/001.sql key.name", "remove-section --file migrations/001.sql key",
    "rename-section --file migrations/001.sql key changed", "-f 'migrations/new file' key.name value",
    "--file src/alias key.name value",
])
def test_explicit_config_writes_respect_policy_even_under_a_broad_scope(repo, args):
    for scope in (None, SCOPE):
        reason = check(repo, "git config " + args, scope)
        assert "Next:" in (reason or "")
        assert "protected" in reason.lower()


@pytest.mark.parametrize("line", [
    "git -C migrations config --file 001.sql key.name value",
    "git -C src -C ../migrations config -f new.sql key.name value",
    "env -C migrations git config set --file new.sql key.name value",
    "chrt -o 0 git config -f migrations/001.sql key.name value",
    "flock src/user.cfg git config -f migrations/001.sql key.name value",
    "git config --file .lcb-policy.json key.name value",
    'git config --file "$DEST" key.name value',
    'git -C "$DIR" config set -f new.sql key.name value',
    'cd "$DIR" && git config -f new.sql key.name value',
])
def test_guard_keeps_the_destination_context(repo, line):
    assert "Next:" in (check(repo, line) or "")
    assert check(repo, line, policy=None) is None


@pytest.mark.parametrize("args", [
    "--file migrations/001.sql key.name", "--file migrations/001.sql --list",
    "--file migrations/001.sql --get key.name", "--get-all -fmigrations/001.sql key.name value",
    "--file migrations/001.sql --get-regexp key value", "--file migrations/001.sql --get-urlmatch key.name https://example.test",
    "list -f migrations/001.sql", "get --file migrations/001.sql key.name",
    "-l -f migrations/001.sql", "set --file src/user.cfg key.name value",
    "--file migrations/001.sql --file src/user.cfg key.name value",
    "--file src/user.cfg key.name --file=migrations/001.sql",
    "set --comment --file=migrations/001.sql --file src/user.cfg key.name value",
    "--file src/user.cfg -- key.name --file=migrations/001.sql",
    "set --file src/user.cfg key.name migrations/001.sql", "key.name --file=migrations/001.sql",
    "--file migrations/001.sql --no-file key.name value",
    "--file src/user.cfg key.name --list", "user.name value",
])
def test_reads_and_data_are_not_protected_writes(repo, args):
    for scope in (None, SCOPE):
        assert check(repo, "git config " + args, scope) is None


def test_scope_only_key_checks_still_own_configuration_without_policy(repo):
    assert check(repo, "git config --file .git/config user.name value", SCOPE, None) is None
    assert check(repo, "git config --file src/user.cfg include.path value", SCOPE, None) is not None


def test_only_the_approved_destination_can_be_written(repo, monkeypatch):
    target = "migrations/001.sql"
    scope = {**SCOPE, "approval": {"targets": [target]}}
    monkeypatch.setattr(guard, "approved_targets", lambda *_: {target})
    assert check(repo, f"git config --file {target} key.name value", scope) is None
    assert check(repo, "git config --file migrations/other.sql key.name value", scope) is not None
    monkeypatch.setattr(guard, "approved_targets", lambda *_: set())
    assert check(repo, f"git config --file {target} key.name value", scope) is not None


def test_editor_and_lockfile_replacement_have_different_inode_effects(repo):
    link = repo / "src/link"
    link.hardlink_to(repo / "migrations/001.sql")
    try:
        assert check(repo, "git config -f src/link key.name value") is None
        assert "Next:" in (check(repo, "git config -ef src/link") or "")
    finally:
        link.unlink()
