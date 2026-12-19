"""Legacy git config read actions take a value pattern after their key."""

from __future__ import annotations

import pytest

from conftest import git_run, init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("config-reads") / "repo")


def check(repo, *args):
    return shell_guard._check_run_command(
        repo, repo, SCOPE, "git config " + " ".join(args), set(), None,
        check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("verb", ["--get", "--get-all", "--get-regexp"])
@pytest.mark.parametrize("marker", [(), ("--",)])
@pytest.mark.parametrize("pattern", ["--rename-sec", "--copy-section"])
def test_git_reads_a_section_like_pattern_as_data(repo, verb, marker, pattern):
    args = (verb, *marker, "example.value", pattern)
    # Supply a value for this process only. Git itself confirms that the pattern is data.
    result = git_run(repo, "-c", f"example.value={pattern}", "config", *args)
    assert result.stdout.split()[-1] == pattern
    assert check(repo, *args) is None


@pytest.mark.parametrize("args", [
    "--rename-sec include core", "--copy-sec include core",
    "--get --rename-sec include core", "--get --copy-section include core",
    "--file -- --rename-sec include core",
])
def test_actions_and_other_write_checks_remain_in_force(repo, args):
    reason = check(repo, *args.split())
    assert reason and "rename/copy-section" in reason and "Next:" in reason


def test_protected_keys_and_output_destinations_still_have_their_own_checks(repo):
    assert "core.worktree" in (check(repo, "--get", "--", "core.worktree", "--rename-sec") or "")
    assert "outside allowed_paths" in (check(repo, "--get", "example.value", "--rename-sec", ">", "out") or "")
