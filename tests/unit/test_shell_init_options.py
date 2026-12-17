"""Shell option regressions from the W15 review. Command strings are only classified."""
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
    "lane": "plan", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    return init_git_repo(tmp_path_factory.mktemp("shell") / "repo", files={
        "src/control": "ok", "migrations/001.sql": "fixture", "script.sh": "echo ok",
    })


def _run(repo, cmd, scope, policy=POLICY):
    return _check_run_command(repo, repo, scope, cmd, set(), policy, check_write=guard._check_proposed_write)


@pytest.mark.parametrize("scope", [None, SCOPE], ids=["policy", "scope"])
@pytest.mark.parametrize("command", [
    "fish -C 'touch migrations/001.sql' -c 'echo ok'",
    "fish -C 'echo ok' -c 'touch migrations/001.sql'",
    "fish --init-command 'touch migrations/001.sql' -c 'echo ok'",
    "fish --init-command='touch migrations/001.sql'",
    "fish -C'touch migrations/001.sql' -c 'echo ok'",
    "fish -c 'echo ok' -C 'touch migrations/001.sql'",
    "fish -C 'echo init' -c 'echo ok' -c 'touch migrations/001.sql'",
    "fish -C 'echo init' --command='touch migrations/001.sql'",
    "fish -C 'touch migrations/001.sql' -- script.sh",
    "env fish -C 'echo init' -c 'touch migrations/001.sql'",
    "mksh -T /dev/pts/3 -c 'touch migrations/001.sql'",
    "mksh -T /dev/pts/3 -ec 'touch migrations/001.sql'",
    "mksh -T - -c 'touch migrations/001.sql'",
])
def test_init_and_command_scripts_are_checked(repo, scope, command):
    reason = _run(repo, command, scope)
    assert reason and "migrations/001.sql" in reason, reason


@pytest.mark.parametrize("command", [
    "fish -C 'echo init' -c 'touch src/control'",
    "fish -C 'cat migrations/001.sql' -c 'echo ok'",
    "fish -- -C 'touch migrations/001.sql'",
    "fish script.sh -C 'touch migrations/001.sql'",
    "fish -c 'echo ok' -- -C 'touch migrations/001.sql'",
    "mksh -T /dev/pts/3 -c 'echo ok'",
    "mksh -T /dev/pts/3 script.sh",
    "mksh -T /dev/pts/3 -c 'echo ok' x 'touch migrations/001.sql'",
])
def test_benign_scripts_and_arguments_stay_allowed(repo, command):
    for scope in (None, SCOPE):
        assert _run(repo, command, scope) is None


def test_unprotected_lane_stays_allowed(repo):
    assert _run(repo, "fish -C 'touch migrations/001.sql' -c 'echo ok'", None, None) is None


def test_nested_initializers_respect_the_wrapper_depth_limit(repo):
    import shlex

    cmd = "echo ok"
    for _ in range(5):
        cmd = f"fish -C {shlex.quote(cmd)}"
    reason = _run(repo, cmd, SCOPE)
    assert reason and "deeply nested" in reason
