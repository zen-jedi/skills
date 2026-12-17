"""W24 follow-ups. Only the hook sees these command strings."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

POLICY = {"protected_paths": ["migrations/**"], "locked_tests": []}
SCOPE = {
    "lane": "direct", "allowed_paths": ["docs/**"], "locked_test_paths": [],
    "max_nontest_files": 20, "tampered": None,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    root = init_git_repo(tmp_path_factory.mktemp("walk") / "repo", files={
        "docs/file": "", "src/app": "", "migrations/001.sql": "", "docs/list": "file\0",
    })
    (root / "src" / "link").symlink_to("../migrations", target_is_directory=True)
    return root


def check(repo, source, scope=None, policy=POLICY):
    return shell_guard._check_run_command(
        repo, repo, scope, source, set(), policy, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("options", [
    "-x ../migrations", "-d ../migrations", "-E ../migrations", "-s ../migrations",
    "-X ../migrations", "-EXdsx -- ../migrations", "-Hsx ../migrations",
    "-f ../migrations", "-f../migrations", "-xf../migrations", "-f file -f ../migrations",
    "-f file -s ../migrations", "-Ef ../migrations file", "-f - -f ../migrations",
])
@pytest.mark.parametrize("scope", [None, SCOPE])
def test_bsd_start_points_are_checked_at_effective_cwd(repo, options, scope):
    reason = check(repo, f"cd docs && find {options} -name '*.sql' -delete", scope)
    assert reason and "migrations" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "cd docs && find -files0-from list -delete",
    "cd docs && find -files0-from - -delete",
    "cd docs && find -maxdepth 1 -files0-from missing -name '*.sql' -delete",
    "cd docs && find -files0-from list -exec rm {} +",
    "cd docs && env find -files0-from list -delete",
    "cd docs && find -files0-from list -ok rm {} \\;",
])
@pytest.mark.parametrize("scope", [None, SCOPE])
def test_destructive_external_roots_are_opaque_even_when_list_looks_safe(repo, source, scope):
    reason = check(repo, source, scope)
    assert reason and "-files0-from" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "find -L src -delete", "find src -follow -delete",
    "find -L src -name '*.sql' -exec rm {} +", "find -xL src -delete",
    "busybox find -L src -delete", "env find src -follow -exec rm {} +",
])
def test_recursive_links_can_leave_the_literal_start(repo, source):
    reason = check(repo, source)
    assert reason and "follow" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    'cd "$X" && find repo -delete', 'cd "$X"; find ./repo/ -delete',
    'cd "$X" && find repo/migrations -delete', 'cd "$X" && find repo -name repo -exec rm -rf {} +',
    'cd "$X" && find repo -iname "*.SQL" -delete', 'cd "$X" && find r?po -delete',
])
def test_dynamic_directory_can_place_relative_start_at_repository(repo, source):
    reason = check(repo, source)
    assert reason and "dynamic" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "cd docs && find -f ../migrations -name '*.pyc' -delete",
    "cd docs && find -x -s file -delete", "cd docs && find -E ../migrations -print",
    "cd docs && find -files0-from list -print", "cd docs && find -files0-from - -exec cat {} +",
    "find src -name -files0-from -delete", "find src -name -follow -delete",
    "find src -printf -files0-from -delete", "find src -exec echo -files0-from {} \\; -delete",
    "find src -exec echo -follow {} + -delete", "find -L src -print", "find -L -P src -delete",
    "find -H src -delete", "find src -delete", "find repo -delete",
    'cd "$X" && find repo -name "*.pyc" -delete', 'cd "$X" && find docs -delete',
    'find "$TMPDIR" -delete', "find ~/.cache -delete",
])
def test_known_safe_readers_filters_and_literals(repo, source):
    assert check(repo, source) is None


def test_external_list_without_enrollment_keeps_existing_answer(repo):
    assert check(repo, "find -files0-from list -delete", policy=None) is None


def test_bsd_start_obeys_locked_test_without_policy(repo):
    scope = {**SCOPE, "allowed_paths": ["**"], "locked_test_paths": ["src/app"]}
    reason = check(repo, "cd docs && find -f ../src -delete", scope, None)
    assert reason and "locked test" in reason and "src/app" in reason, reason


@pytest.mark.parametrize("source", [
    "cd docs && find -files0-from list -name -delete -print",
    "cd docs && find -files0-from list -exec echo -delete {} +",
    "find -L src -name -delete -print",
    "find -L src -exec echo -delete {} +",
    "cd docs && find -x ../migrations -name -delete -print",
    "cd docs && find -f ../migrations -exec printf -delete {} +",
])
def test_action_spelling_inside_a_value_does_not_enroll_extra_roots(repo, source):
    assert check(repo, source) is None


def test_double_dash_in_scope_covers_the_explicit_start(repo):
    reason = check(repo, "cd docs && find -- ../src -delete", SCOPE)
    assert reason and "src/app" in reason and "outside allowed_paths" in reason, reason
