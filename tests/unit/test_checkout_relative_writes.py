"""W24b's checkout-name case also applies to explicit writes after an unknown cd."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

POLICY = {"protected_paths": ["migrations/**"], "locked_tests": []}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("parent") / "project", files={
        "migrations/001.sql": "", "src/main.py": "", "docs/index": "",
    })


def check(repo, source, policy=POLICY):
    return shell_guard._check_run_command(
        repo, repo, None, source, set(), policy, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", [
    "rm -rf project", "rm -rf ./project/", "rm -rf pr?ject", "rm -rf project/migrations",
    "rm project/migrations/001.sql", "rm project/.lcb-policy.json",
    "rm ./project/docs/../migrations/001.sql", "rm temp/../project/migrations/001.sql",
    "echo x > project/migrations/001.sql", "touch project/migrations/001.sql",
    "env rm -rf project", "bash -c 'rm -rf \"$1\"' _ project",
    "sh -s -- project/migrations/001.sql <<< 'rm \"$1\"'",
    "/usr/bin/time -o project/migrations/001.sql true",
    "find src -exec rm -rf project \\;", "find src -exec rm project/migrations/001.sql \\;",
    "find project -name project -exec rm -rf {} +",
    "find project/migrations -name '*.sql' -delete",
])
def test_parent_can_be_the_result_of_a_dynamic_directory_change(repo, line):
    reason = check(repo, 'cd "$location" && ' + line)
    assert reason and "protected" in reason and "Next:" in reason, reason


@pytest.mark.parametrize("line", [
    "rm -rf project/src", "rm -rf project/docs", "rm other/migrations/001.sql",
    "touch project/src/main.py", "touch project/001.sql", "rm -rf project-old",
    "echo project/migrations/001.sql", "cat project/migrations/001.sql",
    "find project/src -delete", "find project -name '*.pyc' -delete",
    "find project/docs -name project -exec rm -rf {} +",
    "bash -c 'cat \"$1\"' _ project", "/usr/bin/time -o project/output true",
])
def test_unrelated_prefix_or_read_stays_allowed(repo, line):
    assert check(repo, 'cd "$location" && ' + line) is None


def test_repo_name_is_not_a_special_path_when_cwd_is_known(repo):
    assert check(repo, "rm -rf project") is None
    assert check(repo, "cd docs && rm -rf project") is None
    assert check(repo, 'cd "$location" && rm -rf project', policy=None) is None
