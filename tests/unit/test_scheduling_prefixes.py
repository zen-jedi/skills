"""W18. Scheduling options and operands precede an argv, never shell source."""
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
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return init_git_repo(tmp_path_factory.mktemp("prefix") / "repo", files={
        "src/control": "ok", "src/001.sql": "local", "migrations/001.sql": "fixture",
        "migrations/keep me.sql": "data", "001.sql": "local",
    })


def _check(repo, line, scope=None, policy=POLICY, budget=None):
    return _check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("prefix", [
    "taskset 400", "/usr/bin/taskset -c 10", "taskset -ac 10", "taskset --cpu-list 10-11",
    "taskset --cpu 10", "taskset -c -- 10", "taskset -- 0x400",
    "chrt -o 0", "/usr/bin/chrt --other 0", "chrt --oth 0", "chrt -b 0", "chrt -o 0 --",
    "chrt -o -- 0 --", "chrt -oT0 0", "chrt -oT 0 0", "chrt --other --sched-r 0 0",
    "chrt --other --sched-period=0 0", "chrt -o -D 0 -D 0 0", "chrt -vbo 0",
])
def test_scheduling_operand_is_not_the_executable(repo, prefix):
    for scope, policy in ((None, POLICY), (SCOPE, None)):
        reason = _check(repo, f"{prefix} touch migrations/001.sql", scope, policy)
        assert reason and "Next:" in reason and "migrations" in reason, (prefix, reason)
        assert _check(repo, f"{prefix} cat migrations/001.sql", scope, policy) is None
        assert _check(repo, f"{prefix} touch src/control", scope, policy) is None


@pytest.mark.parametrize("prefix", ["taskset -c 10", "chrt -o 0"])
@pytest.mark.parametrize("command", [
    """bash -c 'touch "$1"' x migrations/001.sql""",
    """sh -c 'touch "$2"' x '>' migrations/001.sql""",
    """sh -s migrations/001.sql <<<'touch "$1"'""",
    """sh -s migrations/001.sql <<'EOF'\ntouch "$1"\nEOF""",
    "env -C migrations touch 001.sql",
    "time -o migrations/001.sql true",
    "touch 'migrations/keep me.sql'",
    "touch migrations/new.sql",
])
def test_inner_command_keeps_its_operands_and_input(repo, prefix, command):
    line = f"{prefix} {command}"
    for scope in (None, SCOPE):
        reason = _check(repo, line, scope)
        assert reason and "Next:" in reason, (line, reason)


@pytest.mark.parametrize("line", [
    "env taskset -c 10 chrt -b 0 touch migrations/001.sql",
    "nice -n 10 chrt -o 0 taskset 400 touch migrations/001.sql",
    "cd migrations && taskset 400 touch 001.sql",
    "cd migrations && chrt -o 0 touch 001.sql",
    "env -C migrations chrt -o 0 touch 001.sql",
    "env -S 'taskset -c 10 touch' migrations/001.sql",
    "find src -exec taskset -c 10 touch migrations/001.sql \\;",
    "true |& chrt -b 0 touch migrations/001.sql",
    "true & taskset 400 touch migrations/001.sql",
])
def test_prefixes_and_segment_locations(repo, line):
    reason = _check(repo, line)
    assert reason and "Next:" in reason, (line, reason)


@pytest.mark.parametrize("line", [
    "taskset -pc 1234", "chrt -p 1234", "chrt -p 0 1234", "taskset -c 10 printf 'touch migrations/001.sql'",
    "taskset -c 10 echo '>' migrations/001.sql", "chrt -o 0 printf '%s' 'X; touch migrations/001.sql'",
    "chrt --other 0 bash -c 'printf ok' x migrations/001.sql",
    "taskset 400 cat 'migrations/keep me.sql'", "chrt -o 0 true", "echo chrt -o 0 touch migrations/001.sql",
    "taskset -c 10 cat migrations/001.sql > src/control",
    "taskset 400 chrt -o 0 echo ok",
])
def test_readers_and_data_remain_allowed(repo, line):
    for scope in (None, SCOPE):
        assert _check(repo, line, scope) is None, line


@pytest.mark.parametrize("line", ["xargs taskset -c 10 rm", "xargs chrt -o 0 rm"])
def test_unknown_input_writes_under_scope(repo, line):
    assert "Next:" in (_check(repo, line, SCOPE, None) or "")
    assert _check(repo, line.replace("rm", "cat"), SCOPE, None) is None


@pytest.mark.parametrize("line", ["taskset --unknown 10 true", "chrt --sched 0 0 true", "chrt -oT"])
def test_unreadable_options_refuse_only_when_enrolled(repo, line):
    assert "Next:" in (_check(repo, line) or "")
    assert _check(repo, line, None, None) is None


@pytest.mark.parametrize("prefix", ["taskset -c 10", "chrt -o 0"])
def test_scoped_config_edit_is_still_checked(repo, prefix):
    line = f"{prefix} git -C . config --edit"
    assert "Next:" in (_check(repo, line, SCOPE, None) or "")
    assert _check(repo, line) is None


def test_nested_wrappers_share_depth_and_work(repo):
    line = "taskset -c 10 chrt -o 0 true"
    budget = [1, 8192]
    assert "Next:" in (_check(repo, line, budget=budget) or "") and budget[0] < 0
    assert "deeply nested" in (_check(repo, "taskset 400 " * 5 + "true") or "")
    assert _check(repo, "taskset 400 " * 5 + "true", None, None) is None
