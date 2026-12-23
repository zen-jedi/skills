"""Regression cases from the W12, W21 and W23 reviews. Never run the submitted commands."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard, shell_commands, shell_guard, shell_tokens

POLICY = {"protected_paths": ["migrations/**"], "locked_tests": []}
SCOPE = {
    "lane": "direct", "allowed_paths": ["src/**"], "locked_test_paths": [],
    "max_nontest_files": 10, "tampered": None,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = init_git_repo(
        tmp_path_factory.mktemp("targets") / "repo",
        files={
            "src/i/001.sql": "", "src/ii/001.sql": "", "src/bi/001.sql": "",
            "src/n/i/001.sql": "", "src/log": "", "app/users/i/new": "",
            "migrations/001.sql": "", "app/users/i/page": "", "app/users/[id]/page": "",
        },
    )
    for name in ("[id]", "ab", "a"):
        (root / "src" / name).symlink_to("../migrations")
    (root / "src/n/[^i]").symlink_to("../../migrations")
    return root


def check(repo, source, scope=None, policy=POLICY):
    return shell_guard._check_run_command(
        repo, repo, scope, source, set(), policy, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("source", [
    "tee 'src/[id]/001.sql'",
    "touch src/\"[id]\"/001.sql",
    r"cp src/log src/\[id\]/001.sql",
    "echo data > 'src/[id]/001.sql'",
    "tee src/'[id]'/*.sql",
    "cd src && tee '[id]'/*.sql",
    "tee src/[^i]/001.sql",
    "tee src/n/[^i]/001.sql",  # Bash has no match and passes the literal name.
    "tee src/[^i][^i]/001.sql",
    "tee src/[[:alpha:]]/001.sql",
    "tee src/[x[:lower:]]/001.sql",
    "tee src/[![:digit:]]/001.sql",
    "time {fd}>/dev/null -o migrations/001.sql true",
    "/usr/bin/time {fd}>>src/log --output=migrations/001.sql true",
    "env time {fd}<src/log -o migrations/001.sql true",
    "time {-o,migrations/001.sql,true}",
    """time {-o,"migrations/001.sql",true}""",
    "time {-o,{migrations/001.sql,src/log},true}",
    "/usr/bin/time {--output,migrations/001.sql} true",
    "command time {fd}>/dev/null {-o,migrations/001.sql,true}",
    "time <<< word -o migrations/001.sql true",
    "true |& sh -c 'rm migrations/001.sql; true'",
    "true |&>/tmp/x sh -c 'rm migrations/001.sql'",
    "true |&>| migrations/001.sql",
])
def test_checks_actual_write(repo, scope, source):
    reason = check(repo, source, scope)
    assert reason and "Next:" in reason, (source, reason)
    assert "migrations" in reason or "POSIX" in reason, reason


@pytest.mark.parametrize("source", [
    "rm -rf 'app/users/[id]'", "touch 'app/users/[id]/page'",
    "tee app/users/'[id]'/*", "echo x > 'app/users/[id]/new'",
])
def test_literal_outside_allowed_sibling(repo, source):
    scope = {**SCOPE, "allowed_paths": ["app/users/i", "app/users/i/**"]}
    reason = check(repo, source, scope)
    assert reason and "outside allowed_paths" in reason, reason


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("source", [
    "tee src/[id]/001.sql", "tee 'src'/[id]/*.sql", "tee src/i/*.sql",
    "tee src/i/[^x]*", "cat src/[[:alpha:]]/001.sql", "echo 'src/[id]/001.sql'",
    "tee 'src/[[:digit:]]/new'", "time {fd}>/dev/null -o src/log true",
    "time {-o,src/log,true}", "time '{-o,migrations/001.sql,true}'",
    r"time \{-o,migrations/001.sql,true\}",
    "time '{fd}'>/dev/null -o migrations/001.sql true",
    "time {fd} >/dev/null -o migrations/001.sql true",
    "time {name}2>/dev/null -o migrations/001.sql true",
    "time {name}>/dev/null -o src/log true",
    "time <<< word -o src/log true", "true |& sh -c 'cat migrations/001.sql; true'",
])
def test_keeps_safe_commands(repo, scope, source):
    assert check(repo, source, scope) is None


def test_argv_is_not_reparsed(repo):
    source = shell_tokens.from_argv(["time", "{-o,migrations/001.sql,true}"])
    assert check(repo, source) is None


def test_union_has_one_limit(repo, monkeypatch):
    monkeypatch.setattr(shell_commands, "_MAX_GLOB_EXPANSION", 1)
    reason = check(repo, "tee src/[^i]i*/001.sql")
    assert reason and "oversized" in reason, reason

def test_union_deduplicates_matches(repo, monkeypatch):
    monkeypatch.setattr(shell_commands, "_MAX_GLOB_EXPANSION", 1)
    assert check(repo, "tee src/i/[^x]*") is None


def test_no_enrollment_does_not_gain_a_glob_policy(repo):
    assert check(repo, "tee src/[[:alpha:]]/001.sql", policy=None) is None


def test_list_projection_is_bounded(repo):
    line = "time {" + ",".join(["x"] * 5000) + "}"
    reason = check(repo, line)
    assert reason and "brace" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "dd if=src/log of='src/[id]/001.sql'",
    shell_tokens.from_argv(["tee", "src/[id]/001.sql"]),
])
def test_cooked_operands_cannot_skip_the_literal(repo, source):
    reason = check(repo, source)
    assert reason and "migrations" in reason, reason


def test_cwd_glob_characters_do_not_hide_the_literal_directory(repo):
    reason = check(repo, "cd 'src/[id]' && tee *.sql")
    assert reason and "migrations" in reason, reason


@pytest.mark.parametrize("source", [
    "command cd migrations && time -o 001.sql true",
    "builtin cd migrations && env time --output=untracked.sql true",
    "command cd migrations && /usr/bin/time -ao another.sql true",
    "pushd migrations && time -o 001.sql true",
    "time -o src/[^i]/001.sql true",
])
def test_time_output_in_possible_directories(repo, source):
    reason = check(repo, source)
    assert reason and "time" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "command cd src && time -o log true", "pushd src && time -o log true",
    "command cd migrations && time -f 001.sql true",
])
def test_time_allows_safe_outputs_and_formats(repo, source):
    assert check(repo, source) is None


def test_posix_refusal_preserves_existing_scope_diagnostic(repo):
    reason = check(repo, "rm app/users/[[:alpha:]]*/page", SCOPE)
    assert reason and "outside allowed_paths" in reason, reason
