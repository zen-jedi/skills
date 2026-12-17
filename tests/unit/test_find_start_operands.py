"""GNU find starting points from the W24b review. Command strings are never run."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("start-points") / "repo", files={
        "migrations/001.sql": "", "docs/guide": "", "docs/-/x": "",
        "docs/,/x": "", "docs/)/x": "", "src/app": "",
    })


def check(repo, source, scope=None):
    return shell_guard._check_run_command(
        repo, repo, scope, source, set(), {"protected_paths": ["migrations/**"], "locked_tests": []},
        check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("prefix", ["-", ",", "')'", "guide -", "-H -- -", "- , ')'"])
@pytest.mark.parametrize("action", ["-delete", "-name '*.sql' -exec rm {} +"])
def test_start_after_punctuation_is_not_lost(repo, prefix, action):
    reason = check(repo, f"cd docs && find {prefix} ../migrations {action}")
    assert reason and "migrations/001.sql" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("source", [
    "cd docs && find - ../migrations -name '*.pyc' -delete",
    "cd docs && find ',' ../migrations -type d -delete",
    "cd docs && find ')' ../migrations -print",
    "cd docs && find '-' ../src -delete",
    "find . -name repo -exec rm -rf {} +",
    "find ../repo/. -name repo -exec rm -rf {} +",
    "find docs/.. -name repo -exec rm -rf {} +",
    "find ../repo -name '*.pyc' -delete",
    "find ../repo -name repo -print",
    "find ../repo -name repo -exec cat {} +",
])
def test_preserves_filters_and_spelling_of_dot_components(repo, source):
    assert check(repo, source) is None


@pytest.mark.parametrize("source", [
    "find ../repo -name repo -exec rm -rf {} +",
    "find ../repo/ -iname REPO -exec rm -rf {} +",
    "cd docs && find ../../repo -name 'r*' -exec rm -rf {} +",
    "find {root} -name repo -exec rm -rf {{}} +",
])
def test_explicit_root_basename_is_a_candidate(repo, source):
    reason = check(repo, source.format(root=repo) if "{root}" in source else source)
    assert reason and "repository itself" in reason and "Next:" in reason, reason


def test_keep_earlier_implicit_root_denial(repo):
    assert check(repo, "find - -name '*.pyc' -delete")


@pytest.mark.parametrize("prefix", ["-", "')'", "-- -"])
def test_scope_checks_the_other_explicit_start_points(repo, prefix):
    scope = {
        "lane": "direct", "allowed_paths": ["docs/**"], "locked_test_paths": [],
        "max_nontest_files": 10, "tampered": None,
    }
    reason = check(repo, f"cd docs && find {prefix} ../src -delete", scope)
    assert reason and "outside allowed_paths" in reason and "src/app" in reason, reason


def test_scope_does_not_gain_an_implicit_dot_for_an_existing_comma_operand(repo):
    scope = {
        "lane": "direct", "allowed_paths": ["docs/,/**"], "locked_test_paths": [],
        "max_nontest_files": 10, "tampered": None,
    }
    assert check(repo, "cd docs && find , -delete", scope) is None
