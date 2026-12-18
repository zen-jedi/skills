"""W15/W18. Fish shares a working directory across scripts and an argument list across commands."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"], "locked_tests": [], "approvers": [],
}
SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return init_git_repo(tmp_path_factory.mktemp("cli") / "repo", files={
        "src/control": "ok", "migrations/001.sql": "fixture", "script.sh": "echo ok",
        "001.sql": "local", "src/001.sql": "local", "migrations/sub/data": "fixture",
    })


def _check(repo, line, scope=None, policy=POLICY, budget=None):
    return _check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("line", [
    "fish -C 'cd migrations' -c 'touch 001.sql'",
    "fish -c 'touch 001.sql' -C 'cd migrations'",
    "fish -C 'cd migrations' -C 'touch 001.sql' -c 'echo ok'",
    "fish -c 'cd migrations' -c 'touch 001.sql'",
    "fish -C 'cd migrations' -c 'cd sub' -c 'touch data'",
    "fish -C 'cd migrations' -c 'cd ../missing' -c 'touch 001.sql'",
    "fish -C 'cd migrations' -c 'cd ../missing' -c 'cd sub' -c 'touch data'",
    "fish -c 'cd sub' -C 'cd migrations' -c 'touch data'",
    "fish --init-command 'cd migrations' --command 'touch new.sql'",
    "fish --command='touch 001.sql' --init-command='cd migrations'",
    "fish -C'cd migrations' -c'touch 001.sql'",
    "fish -C 'echo ok; cd migrations' -c 'echo data > 001.sql'",
    "fish -C 'cd migrations' -c 'env touch 001.sql'",
    "fish -C 'cd migrations' -c 'find 001.sql -delete'",
    "env fish -C 'cd migrations' -c 'touch 001.sql'",
    "cd src && fish -C 'cd ../migrations' -c 'touch 001.sql'",
    "fish -C 'cd migrations # init' -c 'touch 001.sql'",
    "fish -C 'cd \"$DEST\"' -c 'touch 001.sql'",
    "fish -C 'cd src' -c 'touch control' -c 'cd ../migrations' -c 'touch 001.sql'",
])
def test_later_write_uses_fish_working_directory(repo, scope, line):
    reason = _check(repo, line, scope)
    assert reason and "Next:" in reason, (line, reason)
    if scope is not None and ("$DEST" in line or "../missing" in line):
        assert "allowed_paths" in reason or "protected" in reason, reason
    else:
        assert "protected" in reason or "migrations" in reason, reason


@pytest.mark.parametrize("line", [
    "fish -C 'cd migrations' -c 'cat 001.sql'",
    "fish -C 'cd migrations' -c 'cd ../missing' -c 'cat 001.sql'",
    "fish -C 'cd src' -c 'touch 001.sql'",
    "fish -c 'touch 001.sql' -c 'cd migrations'",
    "fish -C 'cd migrations' -c 'cd ../src' -c 'touch 001.sql'",
    "fish -C 'cd migrations' -c 'printf \"%s\" \"touch 001.sql\"'",
    "fish -C 'echo cd migrations' -c 'touch 001.sql'",
    "fish -C 'echo init' -c 'printf ok' -- -C 'cd migrations' -c 'touch 001.sql'",
    "fish -C 'cd migrations' script.sh -c 'touch 001.sql'",
    "fish -C 'cd migrations' -c 'pwd' arg -c 'touch 001.sql'",
    "fish -C 'cd migrations' -c 'pwd'; touch 001.sql",
    "fish -C 'cd migrations' -c 'echo ok' && fish -c 'touch 001.sql'",
    "fish -C 'cd migrations' -c 'cat 001.sql' -c 'printf ok'",
])
def test_readers_boundaries_and_independent_calls_stay_allowed(repo, line):
    for scope in (None, SCOPE):
        assert _check(repo, line, scope) is None, line


def test_scope_alone_protects_the_destination_and_unenrolled_repos_stay_allowed(repo):
    scope = {**SCOPE, "allowed_paths": ["001.sql", "src/**"]}
    line = "fish -C 'cd migrations' -c 'touch 001.sql'"
    assert "allowed_paths" in (_check(repo, line, scope, None) or "")
    assert _check(repo, line, None, None) is None


def test_earlier_conservative_check_still_applies(repo):
    line = "fish -C 'cd src' -c 'touch migrations/001.sql'"
    assert "protected" in (_check(repo, line) or "")


def test_extra_cwd_check_charges_the_original_character_allowance(repo):
    budget = [4096, 1]
    reason = _check(repo, "fish -C 'cd migrations' -c 'cat 001.sql'", budget=budget)
    assert reason and "Next:" in reason and budget[1] < 0, (reason, budget)


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
def test_failed_first_cd_keeps_the_known_benign_directory(repo, scope):
    assert _check(repo, "fish -C 'cd missing' -c 'touch 001.sql'", scope) is None


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
def test_directory_without_search_permission_does_not_move_the_shell(repo, scope, monkeypatch):
    import os

    access = os.access

    def denied(path, mode, **kwargs):
        if Path(path) == repo / "src" and mode == os.X_OK:
            return False
        return access(path, mode, **kwargs)

    monkeypatch.setattr(os, "access", denied)
    line = "fish -C 'cd migrations' -c 'cd ../src' -c 'touch 001.sql'"
    reason = _check(repo, line, scope)
    assert reason and "protected" in reason and "Next:" in reason, reason


def test_possible_prior_creation_keeps_the_new_directory_in_the_check(repo):
    line = "fish -C 'mkdir -p migrations/new' -c 'cd migrations/new' -c 'touch 001.sql'"
    reason = _check(repo, line)
    assert reason and "Next:" in reason, reason


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("line", [
    """fish -c 'echo ok' -c 'touch "$argv"' migrations/001.sql""",
    """fish --command='touch "$argv"' migrations/001.sql""",
    """fish -c'touch "$argv"' migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv[1]' migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv[2]' src/control migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv[-2]' migrations/001.sql src/control""",
    """fish -c 'echo ok' -c 'touch $argv[-1]' src/control migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv' -- '>' migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv' -- migrations/001.sql -c 'printf ok'""",
    """env fish -c 'echo ok' -c 'touch $argv' migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv' migrations/new.sql""",
])
def test_command_scripts_share_the_real_argument_tail(repo, scope, line):
    reason = _check(repo, line, scope)
    assert reason and "Next:" in reason and ("migrations" in reason or "positional" in reason), (line, reason)


@pytest.mark.parametrize("line", [
    """fish -c 'echo ok' -c 'cat $argv' migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv' src/control""",
    """fish -c 'echo ok' -c 'touch $argv[1]' src/control migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv[3]' src/control migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv[1]' src/control $UNUSED""",
    """fish -c 'echo ok' -c 'touch $argv[-1]' migrations/001.sql src/control""",
    """fish -c 'echo ok' -c 'touch src/control' migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch src/control; printf "%s" $argv' migrations/001.sql""",
    """fish -C 'touch $argv' -c 'printf ok' migrations/001.sql""",
    """fish -c 'echo ok' -c "touch '\\$argv'" migrations/001.sql""",
    """fish -c 'echo ok' -c 'touch $argv' 'src/x;echo'""",
])
def test_data_words_and_initializers_do_not_bind_unrelated_writes(repo, line):
    for scope in (None, SCOPE):
        assert _check(repo, line, scope) is None, line


def test_argv_is_checked_in_the_command_directory(repo):
    policy = {**POLICY, "protected_paths": ["migrations/001.sql"]}
    line = """fish -C 'cd migrations' -c 'echo ok' -c 'touch $argv' 001.sql"""
    reason = _check(repo, line, policy=policy)
    assert reason and "migrations/001.sql" in reason and "Next:" in reason, reason
    assert _check(repo, line.replace("cd migrations", "cd src"), policy=policy) is None
    assert _check(repo, line, None, None) is None


@pytest.mark.parametrize(("operand", "denied"), [('"$argv"', True), ("$argv", False)])
def test_only_quoted_argv_is_one_space_joined_path(repo, operand, denied):
    policy = {**POLICY, "protected_paths": ["migrations/keep me.sql"]}
    line = f"fish -c 'echo ok' -c 'touch {operand}' migrations/keep me.sql"
    reason = _check(repo, line, policy=policy)
    assert bool(reason) == denied, reason
    if denied:
        assert "keep me.sql" in reason and "Next:" in reason


def test_similar_variable_is_not_an_argument_reference(repo):
    line = """fish -c 'echo ok' -c 'touch "$argv_backup"' migrations/001.sql"""
    assert _check(repo, line) is None


def test_repeated_slot_checks_pay_for_each_argument(repo):
    budget = [8, 8192]
    reason = _check(repo, "fish -c 'echo ok' -c 'touch $argv' " + "src/control " * 20, budget=budget)
    assert reason and "Next:" in reason and budget[0] < 0, (reason, budget)


@pytest.mark.parametrize("line", [
    "fish -c 'rm $argv' migrations/001.sql",
    "fish -c 'echo ok' -c 'rm $argv' migrations/001.sql",
    "fish -C 'cd migrations' -c 'rm $argv' 001.sql",
])
def test_w18_removal_in_the_first_or_later_command(repo, line):
    reason = _check(repo, line)
    assert reason and "migrations" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("line", [
    "fish -c 'echo ok' -c 'touch $argv[2..-1]' src/control migrations/001.sql",
    "fish -c 'echo ok' -c 'touch $argv[2]' src/control $DEST",
])
def test_unresolved_write_argument_fails_closed(repo, line):
    reason = _check(repo, line)
    assert reason and "Next:" in reason, reason
    assert _check(repo, line.replace("touch", "cat")) is None
