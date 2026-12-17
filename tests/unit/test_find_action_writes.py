"""Explicit write operands in find actions are independent of the selected path."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct", "allowed_paths": ["src/**"], "locked_test_paths": [],
    "max_nontest_files": 10, "tampered": None,
}
POLICY = {"protected_paths": ["migrations/**"], "locked_tests": []}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("actions") / "repo", files={
        "src/app": "", "src/other": "", "docs/file": "", "migrations/001.sql": "",
    })


def check(repo, source, scope=None, budget=None, policy=POLICY):
    return shell_guard._check_run_command(
        repo, repo, scope, source, set(), policy, check_write=guard._check_proposed_write,
        _work_budget=budget,
    )


@pytest.mark.parametrize("action", ["-exec", "-ok", "-execdir", "-okdir"])
@pytest.mark.parametrize("scope", [None, SCOPE])
@pytest.mark.parametrize("payload", [
    "rm -rf migrations", "rm -f {} migrations/001.sql", "touch migrations/new.sql",
    "env rm -rf migrations", "rm -rf {}/../migrations", "rm 'prefix/{}'",
])
def test_write_paths_are_checked_apart_from_the_selected_name(repo, action, scope, payload):
    reason = check(repo, f"find src -name app {action} {payload} \\;", scope)
    assert reason and "Next:" in reason and "failed" not in reason.lower(), reason


@pytest.mark.parametrize("source", [
    "find . -name '*.pyc' -exec rm -rf migrations \\;",
    "find . -name src -exec rm -rf {}/../migrations \\;",
    "find . -name src -execdir rm -rf {}/../migrations \\;",
    "find src -exec rm -rf migrations {} +",
    "find src -exec echo {} \\; -exec rm -f migrations/001.sql \\;",
    "find src -exec rm + migrations/001.sql \\;",
    "find src -exec rm '\\' migrations/001.sql \\;",
    "find src -exec sh -c 'rm migrations/001.sql' \\;",
    "find src -exec env -C migrations touch new.sql \\;",
    "find src -exec dd if=/dev/null of=migrations/001.sql \\;",
    "find src -exec mv migrations/001.sql src/out \\;",
    "find src -exec rm .lcb/scope.json \\;",
    "find src -exec touch migrations/'new file.sql' \\;",
    "cd docs && find . -exec rm ../migrations/001.sql \\;",
    "busybox find src -exec rm migrations/001.sql \\;",
    "timeout 5 find src -exec unlink migrations/001.sql \\;",
    "find src -execdir rm ../migrations/001.sql \\;",
    "find src -execdir rm 001.sql \\;",
    "find src -exec sudo rm -f {}/temp \\;",
])
def test_policy_cannot_be_cleared_by_disjoint_filter_or_start(repo, source):
    reason = check(repo, source)
    assert reason and "Next:" in reason and "failed" not in reason.lower(), reason


@pytest.mark.parametrize("source", [
    "find src -exec rm docs/file \\;",
    "find src -exec rm -f {} docs/file \\;",
    "find src -execdir rm src/app \\;",
    "find src -exec rm -f {}/../docs/file \\;",
    "find src -exec touch docs/new \\;",
    "find src -exec touch src/one \\; -exec touch src/two \\;",
])
def test_scope_applies_to_all_payload_writes_without_a_policy(repo, source):
    reason = check(repo, source, {**SCOPE, "max_nontest_files": 3}, policy=None)
    assert reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "find src -exec rm {} +", "find src -execdir rm -f {} \\;",
    "find src -exec cat migrations/001.sql \\;",
    "find src -exec echo 'rm migrations/001.sql' \\;",
    "find src -exec grep -l 'migrations/001.sql' {} +",
    "find src -exec printf '%s' '{}/../migrations' \\;",
    "find src -exec cat {} \\; -exec rm -f src/other \\;",
    "find src -exec rm 'src/literal; rm migrations/001.sql' \\;",
    "find src -exec touch 'src/one word' \\;",
    "find src -exec cp migrations/001.sql src/out \\;",
    "find src -exec cp '{}.txt' src/copy \\;",
    "find src -exec sh -c 'echo \"$1\"' _ {} \\;",
    "find src -exec rm src/other \\; && touch src/after",
    "find src -execdir rm {} \\; && touch src/after",
])
@pytest.mark.parametrize("scope", [None, SCOPE])
def test_readers_selected_paths_literal_argv_and_context_restoration(repo, source, scope):
    assert check(repo, source, scope) is None


def test_old_traversal_denial_takes_priority(repo):
    reason = check(repo, "find migrations -exec rm migrations/001.sql \\;")
    assert reason and "traversal" in reason and "001.sql" in reason


def test_no_enrollment_preserves_existing_behavior(repo):
    assert check(repo, "find src -exec rm migrations/001.sql \\;", policy=None) is None


def test_many_independent_action_checks_share_the_outer_limit(repo):
    line = "find src" + " -exec touch src/app \\;" * 10
    reason = check(repo, line, budget=[5])
    assert reason and "cannot check" in reason and "Next:" in reason, reason


def test_one_new_target_within_the_scope_limit_passes(repo):
    scope = {**SCOPE, "max_nontest_files": 3}
    assert check(repo, "find src -exec touch src/one \\;", scope, policy=None) is None
