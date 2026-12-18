"""W15. Project mksh terminal options without running the submitted script."""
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
    "mksh -eT /dev/pts/3 -c 'touch migrations/001.sql'",
    "mksh -ueT /dev/pts/3 -ec 'touch migrations/001.sql'",
    "mksh -eT - -c 'touch migrations/001.sql'",
    "mksh -o vi -xT /dev/pts/3 -c 'touch migrations/001.sql'",
    "mksh -eT /dev/pts/3 -o vi -ec 'touch migrations/001.sql'",
    "mksh -eT /dev/pts/3 -c -x 'touch migrations/001.sql'",
    "mksh -T /dev/pts/3 -c -- 'touch migrations/001.sql'",
    "mksh -cT /dev/pts/3 'touch migrations/001.sql'",
    "mksh -ecT /dev/pts/3 'touch migrations/001.sql'",
    "mksh -T /dev/pts/3 -c 'touch \"$1\"' x migrations/001.sql",
    "mksh -eT /dev/pts/3 -c 'touch \"$1\"' x migrations/001.sql",
    "env mksh -eT /dev/pts/3 -c 'echo text > migrations/001.sql'",
    "cd migrations && mksh -eT /dev/pts/3 -c 'touch 001.sql'",
    "xargs mksh -eT /dev/pts/3 -c 'touch \"$1\"' x",
    "find src -exec mksh -eT /dev/pts/3 -c 'touch \"$1\"' x {} \\;",
])
def test_terminal_option_does_not_hide_writes(repo, scope, line):
    reason = _check(repo, line, scope)
    assert reason and "Next:" in reason and ("migrations" in reason or "argument" in reason), (line, reason)


@pytest.mark.parametrize("line", [
    "mksh -eT /dev/pts/3 -c 'cat migrations/001.sql'",
    "mksh -eT /dev/pts/3 -c 'touch src/control'",
    "mksh -ueT /dev/pts/3 -c 'cat \"$1\"' x migrations/001.sql",
    "mksh -eT /dev/pts/3 -c 'echo ok' x 'touch migrations/001.sql'",
    "mksh -eT /dev/pts/3 script.sh -c 'touch migrations/001.sql'",
    "mksh -eT /dev/pts/3 -- script.sh -c 'touch migrations/001.sql'",
    "mksh -eT /dev/pts/3 -c 'cat 001.sql' -T 'touch migrations/001.sql'",
    "mksh -eT /dev/pts/3 -c 'echo ok' -- -c 'touch migrations/001.sql'",
    "mksh -eT/dev/pts/3 -c 'cat migrations/001.sql'",
    "mksh -eT /dev/pts/3 -c 'touch \"$1\"' x src/control",
    "mksh script.sh -eT /dev/pts/3 -c 'touch migrations/001.sql'",
])
def test_reader_script_file_and_literal_arguments_are_not_commands(repo, line):
    for scope in (None, SCOPE):
        assert _check(repo, line, scope) is None, line


def test_scope_only_checks_the_actual_script_and_unenrolled_stays_allowed(repo):
    narrow = {**SCOPE, "allowed_paths": ["src/**"]}
    line = "mksh -eT /dev/pts/3 -c 'touch migrations/001.sql'"
    assert "allowed_paths" in (_check(repo, line, narrow, None) or "")
    assert _check(repo, line, None, None) is None


def test_extra_script_uses_existing_work_counter(repo):
    budget = [0, 8192]
    reason = _check(repo, "mksh -eT /dev/pts/3 -c 'echo ok'", budget=budget)
    assert reason and "Next:" in reason and budget[0] < 0


@pytest.mark.parametrize("prefix", ["-cT /dev/pts/3", "-ecT /dev/pts/3", "-eT /dev/pts/3 -c --"])
def test_creation_slots_follow_the_selected_occurrence(prefix):
    from lib import shell_tokens as shell
    from lib.positional_params import creation_arguments

    argv = list(shell.program(f"mksh {prefix} 'touch \"$1\"' tag 'touch \"$1\"'").commands[0].argv)
    assert creation_arguments(argv, argv[-3]) == ["tag", 'touch "$1"']
    assert creation_arguments(argv, argv[-1]) == []


@pytest.mark.parametrize("line", [
    "mksh -eT /dev/pts/3 -c 'touch \"$1\"' tag migrations/new.sql",
    "mksh -T /dev/pts/3 -c -- 'touch \"$1\"' tag migrations/new.sql",
])
def test_new_leaf_uses_the_true_slot(repo, line):
    reason = _check(repo, line)
    assert reason and "migrations/new.sql" in reason and "Next:" in reason, reason
