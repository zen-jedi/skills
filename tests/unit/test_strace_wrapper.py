"""W18. strace takes an argv and can write a separate trace file."""

from __future__ import annotations

from pathlib import Path

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

POLICY = {"protected_paths": ["migrations/**"], "locked_tests": []}
SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return init_git_repo(tmp_path_factory.mktemp("trace") / "repo", files={
        "src/lock": "", "src/out": "", "src/001.sql": "", "migrations/001.sql": "",
        "migrations/keep me.sql": "", "001.sql": "",
    })


def check(repo, line, scope=None, policy=POLICY, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("prefix", [
    "strace", "/usr/bin/strace --", "strace -c", "strace -Cw", "strace -fqq",
    "strace -tttT -yy -s 80", "strace -fqs128 -e trace=none", "strace -eopenat,close",
    "strace -e trace=none --", "strace -P migrations/001.sql", "strace -E LANG=C",
    "strace -a 20 -X abbrev", "strace -c -O 1 -S calls -U calls",
    "strace --trace=none --string-limit 10", "strace --trace-path migrations/001.sql",
    "strace --trace-fds=0", "strace --summary-only", "strace --status successful",
    "strace --relative-timestamps --decode-fds", "strace --absolute-timestamps=unix",
    "strace --decode-pids comm", "strace -o src/trace", "strace -fo./src/trace",
    "strace --output=src/trace --", "strace --output-append-mode --output src/trace",
])
def test_preserve_command_boundary(repo, prefix):
    for scope, policy in ((None, POLICY), (SCOPE, None)):
        reason = check(repo, f"{prefix} touch migrations/001.sql", scope, policy)
        assert reason and "Next:" in reason and "migrations" in reason
        assert check(repo, f"{prefix} cat migrations/001.sql", scope, policy) is None
        assert check(repo, f"{prefix} touch src/out", scope, policy) is None


@pytest.mark.parametrize("line", [
    "strace -o migrations/001.sql true", "strace -omigrations/001.sql true",
    "strace -qfo'migrations/keep me.sql' true", "strace -A --output=migrations/new.sql true",
    "strace --output migrations/001.sql true", "strace -o src/out -o migrations/001.sql true",
    "cd migrations && strace -o 001.sql true", "env -C migrations strace -o 001.sql true",
    "flock src/lock strace -o migrations/001.sql true", "strace -o migrations/001.sql -c true",
])
def test_trace_destination_is_independent_of_child(repo, line):
    for scope, policy in ((None, POLICY), (SCOPE, None)):
        reason = check(repo, line, scope, policy)
        assert reason and "Next:" in reason


@pytest.mark.parametrize("line", [
    """strace -c sh -c 'touch "$2"' name '' migrations/001.sql""",
    """strace -e trace=none sh -c 'touch "$2"' name '>' migrations/001.sql""",
    """strace sh -s migrations/001.sql <<<'touch "$1"'""",
    """taskset 1 strace sh -s migrations/001.sql <<'EOF'\ntouch "$1"\nEOF""",
    "strace -f chrt -o 0 touch 'migrations/keep me.sql'",
    "strace env -C migrations touch 001.sql", "cd migrations && strace touch 001.sql",
    "env -S 'strace -e trace=none touch' migrations/001.sql",
    "find src -exec strace -f touch migrations/001.sql \\;",
    "strace time -o migrations/001.sql true", "strace flock src/lock -c 'touch migrations/001.sql'",
])
def test_nested_command_keeps_input_and_directory(repo, line):
    assert "Next:" in (check(repo, line) or "")


@pytest.mark.parametrize("line", [
    "strace -c printf '%s' 'touch migrations/001.sql'", "strace cat 'migrations/keep me.sql'",
    "strace -qq printf '%s' -o migrations/001.sql", "strace echo '>' migrations/001.sql",
    "strace -o migrations/001.sql --output=src/out true", "strace -p 1234",
    "strace -ff true", "strace --follow-forks --follow-forks -o src/log true",
    "strace --output=/dev/null cat migrations/001.sql", "echo strace -o migrations/001.sql",
    "strace -s64 -- sh -c 'printf ok' _ migrations/001.sql",
])
def test_controls_and_literal_arguments(repo, line):
    assert check(repo, line) is None
    assert check(repo, line, SCOPE) is None


@pytest.mark.parametrize("line", [
    "strace -o", "strace --unknown true", "strace --out src/log true",
    "strace -ff -o src/log true", "strace -f -f --output=src/log true",
    "strace --output-separately -o src/log true", "strace --output-sep -o src/log true",
    "strace -o '|cat' true", "strace --output='!cat' true", 'strace -o "$LOG" true',
    'strace -o"$LOG" true', 'strace --output="$LOG" true',
])
def test_indeterminate_output_or_grammar_refused_only_when_enrolled(repo, line):
    assert "Next:" in (check(repo, line) or "")
    assert check(repo, line, None, None) is None


def test_trace_counts_against_child_limit_and_checks_dynamic_directories(repo):
    single = dict(SCOPE, max_nontest_files=1)
    assert "cap 1" in (check(repo, "strace -o src/log touch src/out", single) or "")
    assert check(repo, "strace -o src/log touch src/log", single) is None
    assert "Next:" in (check(repo, 'cd "$DIR" && strace -o new.sql true') or "")


def test_nested_wrappers_share_budgets(repo):
    budget = [1, 8192]
    assert "Next:" in (check(repo, "strace flock src/lock true", budget=budget) or "")
    assert budget[0] < 0
    assert "deeply nested" in (check(repo, "strace " * 5 + "true") or "")
    assert check(repo, "strace " * 5 + "true", None, None) is None


def test_existing_output_overwrites_content_but_existing_lock_does_not(tmp_path):
    repo = init_git_repo(tmp_path / "project", files={"migrations/data": "", "src/out": ""})
    (repo / "src/trace").hardlink_to(repo / "migrations/data")
    assert "Next:" in (check(repo, "strace -o src/trace true") or "")
    assert check(repo, "flock src/trace true") is None
