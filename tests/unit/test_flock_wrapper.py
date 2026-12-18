"""W18. A util-linux lock can guard an argv, one shell source, or an open descriptor."""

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
    return init_git_repo(tmp_path_factory.mktemp("flock") / "repo", files={
        "src/lock": "", "src/out": "", "src/001.sql": "", "migrations/001.sql": "",
        "migrations/keep me.sql": "", "9": "", "001.sql": "",
    })


def check(repo, line, scope=None, policy=POLICY, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), policy, check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize("prefix", [
    "flock src/lock", "/usr/bin/flock -n src/lock", "flock -s -- src/lock",
    "flock -sxw0 src/lock", "flock -w 1 -E 7 src/lock", "flock -nE7 src/lock",
    "flock --timeout=0.2 src/lock", "flock --time 1 src/lock", "flock --wait 1 src/lock",
    "flock --conflict-exit-code=7 --nonblock src/lock", "flock --conf 7 --nonblocking src/lock",
    "flock --shared --close src/lock", "flock --exclusive --no-fork src/lock",
    "flock -xF src/lock", "flock -so src/lock", "flock --fcntl --verbose src/lock",
    "flock --unlock src/lock", "flock src", "flock 9", "flock 'src/my lock'",
])
def test_lock_operand_precedes_exact_argv(repo, prefix):
    for scope, policy in ((None, POLICY), (SCOPE, None)):
        denied = check(repo, f"{prefix} touch migrations/001.sql", scope, policy)
        assert denied and "Next:" in denied and "migrations" in denied
        assert check(repo, f"{prefix} cat migrations/001.sql", scope, policy) is None
        assert check(repo, f"{prefix} touch src/out", scope, policy) is None


@pytest.mark.parametrize("option", ["-c", "--command"])
@pytest.mark.parametrize("script", [
    "touch migrations/001.sql", "cd migrations && touch 001.sql",
    "printf ok > migrations/001.sql", "touch \"migrations/keep me.sql\"",
    "true && taskset 1 chrt -o 0 touch migrations/001.sql",
])
def test_explicit_shell_source(repo, option, script):
    for scope in (None, SCOPE):
        reason = check(repo, f"flock -n src/lock {option} '{script}'", scope)
        assert reason and "Next:" in reason
        assert check(repo, f"""flock src/lock {option} 'printf "touch migrations/001.sql"'""", scope) is None


@pytest.mark.parametrize("line", [
    """flock src/lock sh -c 'touch "$2"' name '' migrations/001.sql""",
    """env flock src/lock sh -c 'touch "$2"' name '>' migrations/001.sql""",
    """flock src/lock sh -s migrations/001.sql <<<'touch "$1"'""",
    """taskset 1 flock src/lock sh -s migrations/001.sql <<'EOF'\ntouch "$1"\nEOF""",
    "cd migrations && flock ../src/lock touch 001.sql",
    "env -C migrations flock ../src/lock touch 001.sql",
    "flock src/lock env -C migrations touch 001.sql",
    "flock src/lock time -o migrations/001.sql true",
    "env -S 'flock -w 0 src/lock touch' migrations/001.sql",
    "find src -exec flock src/lock touch migrations/001.sql \\;",
    "chrt -o 0 flock src/lock touch 'migrations/keep me.sql'",
    "flock src/lock chrt -o 0 touch migrations/new.sql",
    "flock src/lock -c 'flock src/lock touch migrations/001.sql'",
])
def test_nested_command_keeps_directory_words_and_input(repo, line):
    reason = check(repo, line)
    assert reason and "Next:" in reason, line


@pytest.mark.parametrize("line", [
    "flock 9", "flock -un 9", "flock --shared --timeout 1 9", "flock -n 9 9<src/lock",
    "flock src/lock printf '%s' 'touch migrations/001.sql'", "flock src/lock echo '>' migrations/001.sql",
    "flock src/lock printf '%s' 'a; touch migrations/001.sql'", "flock src/lock cat 'migrations/keep me.sql'",
    "flock src/lock -c 'cat migrations/001.sql'", "flock src/lock --command 'touch src/out'",
    "flock src/lock sh -c 'printf ok' x migrations/001.sql", "echo flock src/lock touch migrations/001.sql",
    "flock migrations/001.sql true", "flock migrations true", "flock src/new.lock true",
    "flock -- /tmp/lcb-unit-flock.lock true",
])
def test_descriptor_existing_locks_and_inert_data(repo, line):
    for scope in (None, SCOPE):
        assert check(repo, line, scope) is None, line


@pytest.mark.parametrize("line", [
    "flock migrations/new.lock true", "flock --shared migrations/new.lock cat src/out",
    "flock migrations/new.lock -c 'printf ok'", "cd migrations && flock new.lock true",
    "env -C migrations flock new.lock true", "flock 9 9>migrations/new.lock",
])
def test_missing_lock_and_outer_output_are_write_targets(repo, line):
    for scope, policy in ((None, POLICY), (SCOPE, None)):
        reason = check(repo, line, scope, policy)
        assert reason and "Next:" in reason
    assert not (repo / "migrations/new.lock").exists()


@pytest.mark.parametrize("line", [
    "flock --no src/lock true", "flock --unknown src/lock true", "flock -E",
    "flock src/lock -c", "flock src/lock --command true extra", 'flock "$lock" true',
    'flock src/lock -c "$script"',
])
def test_unreadable_invocations_refuse_only_when_enrolled(repo, line):
    assert "Next:" in (check(repo, line) or "")
    assert check(repo, line, None, None) is None


def test_shared_budget_and_depth(repo):
    budget = [1, 8192]
    assert "Next:" in (check(repo, "flock src/lock chrt -o 0 true", budget=budget) or "")
    assert budget[0] < 0
    assert "deeply nested" in (check(repo, "flock src/lock " * 5 + "true") or "")
    assert check(repo, "flock src/lock " * 5 + "true", None, None) is None


def test_xargs_checks_the_child_command(repo):
    assert "Next:" in (check(repo, "xargs flock src/lock rm", SCOPE, None) or "")
    assert check(repo, "xargs flock src/lock cat", SCOPE, None) is None


@pytest.mark.parametrize("line", [
    "flock src/new.lock touch src/out",
    "flock src/new.lock --command 'touch src/out'",
    "flock src/new.lock chrt -o 0 touch src/out",
])
def test_new_lock_and_child_share_scope_file_limit(repo, line):
    single = dict(SCOPE, max_nontest_files=1)
    reason = check(repo, line, single)
    assert reason and "cap 1" in reason
    assert check(repo, line.replace("new.lock", "lock"), single) is None
    assert check(repo, line.replace("src/out", "src/new.lock"), single) is None


def test_descriptor_and_numeric_path_are_distinct(repo):
    assert check(repo, "flock -n 8", SCOPE, None) is None
    assert "allowed_paths" in (check(repo, "flock -n 8 true", SCOPE, None) or "")


@pytest.mark.parametrize("line", [
    "flock --wait 0 src/lock printf '%s' --command",
    "flock --non src/lock cat migrations/001.sql",
    "flock --wait=1 src/lock printf '%s' -c",
    "flock src/lock -c 'printf ok'",
])
def test_option_boundaries(repo, line):
    assert check(repo, line, SCOPE) is None


def test_lock_expansion_must_preserve_the_command_boundary(repo):
    assert "Next:" in (check(repo, "flock src/* cat src/out") or "")
    assert check(repo, "flock 'src/*' cat src/out") is None


def test_dangling_lock_target_is_a_possible_creation(repo, tmp_path):
    path = tmp_path / "locks"
    path.mkdir()
    (path / "link").symlink_to(repo / "migrations/new.lock")
    assert "Next:" in (check(repo, f"flock {path / 'link'} true") or "")


def test_new_lock_after_directory_change(repo):
    policy = dict(POLICY, protected_paths=["migrations/*.sql"])
    assert "Next:" in (check(repo, 'cd "$DIR" && flock new.sql true', policy=policy) or "")
    assert check(repo, "cd src && flock new.sql true", policy=policy) is None
