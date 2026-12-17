"""Check direct rm directory entries without executing any of the commands."""
from __future__ import annotations

from pathlib import Path

import pytest

from conftest import git_run, init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

PAGE = "app/users/[id]/page.tsx"
LINK = "app/users/d/page.tsx"
SCOPE = {
    "lane": "plan", "locked_test_paths": [], "tampered": None, "max_nontest_files": 10,
    "allowed_paths": [PAGE], "literal_paths": [PAGE],
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = init_git_repo(
        tmp_path_factory.mktemp("entries") / "repo",
        files={PAGE: "literal", "app/users/i/other": "class", "src/control": "control"},
    )
    (root / LINK).parent.mkdir()
    (root / LINK).symlink_to("../[id]/page.tsx")
    (root / "src/alias").symlink_to("../app/users/d")
    git_run(root, "add", "-A")
    git_run(root, "commit", "-m", "tracked links")
    return root


def _run(repo, cmd, scope=SCOPE):
    return _check_run_command(repo, repo, scope, cmd, set(), None, check_write=guard._check_proposed_write)


@pytest.mark.parametrize("cmd", [
    f"rm {LINK}", f"rm -f {LINK}", "cd app/users && rm d/page.tsx",
    "rm src/alias/page.tsx", "rm app/users/i/../d/page.tsx", f"env rm -- {LINK}",
])
def test_rm_checks_the_direct_link_name(repo, cmd):
    reason = _run(repo, cmd)
    assert reason and "outside allowed_paths" in reason and LINK in reason, reason


def test_rm_keeps_locked_link_names(repo):
    scope = {**SCOPE, "allowed_paths": ["**"], "locked_test_paths": [LINK]}
    reason = _run(repo, f"rm {LINK}", scope)
    assert reason and "locked test" in reason, reason


def test_rm_checks_existing_literal_even_with_class_matches(repo):
    scope = {**SCOPE, "allowed_paths": ["app/users/i", "app/users/d"], "literal_paths": []}
    reason = _run(repo, "rm -rf 'app/users/[id]'", scope)
    assert reason and "app/users/[id]" in reason, reason
    assert _run(repo, "rm -rf app/users/i", scope) is None


def test_rm_literal_target_and_allowed_link_are_not_confused(repo):
    assert _run(repo, f"rm -f '{PAGE}'") is None
    assert _run(repo, f"rm -f {LINK}", {**SCOPE, "allowed_paths": [PAGE, LINK]}) is None
    assert _run(repo, f"rm {LINK}", None) is None
    assert _run(repo, f"cat {LINK}") is None


def test_ordinary_glob_without_a_literal_entry_stays_allowed(repo):
    assert _run(repo, "rm app/users/[ij]/other", {**SCOPE, "allowed_paths": ["app/users/i"]}) is None


def test_rm_cannot_silently_exhaust_the_entry_budget(repo):
    reason = _check_run_command(
        repo, repo, {**SCOPE, "allowed_paths": ["**"]}, "rm src/control", set(), None,
        check_write=guard._check_proposed_write, _work_budget=[0],
    )
    assert reason and "rm directory entries" in reason


def test_non_removal_commands_keep_their_normal_target_semantics(repo):
    assert _run(repo, f"touch {LINK}") is None


@pytest.fixture(scope="module")
def linked_dir(tmp_path_factory):
    root = init_git_repo(
        tmp_path_factory.mktemp("directory") / "repo",
        files={"src/deep/data": "x", "docs/readme": "docs"},
    )
    (root / "docs/latest").symlink_to("../src/deep")
    git_run(root, "add", "-A")
    git_run(root, "commit", "-m", "directory link")
    return root


@pytest.mark.parametrize("cmd", [
    "rm -rf docs/latest/", "rm -rf docs/latest///", "rm -rf docs/latest/.",
    "cd docs && rm -rf latest/",
])
def test_rm_directory_suffix_does_not_unlink_the_link(linked_dir, cmd):
    scope = {**SCOPE, "allowed_paths": ["src/**"], "literal_paths": []}
    assert _run(linked_dir, cmd, scope) is None
    assert _run(linked_dir, cmd, {**scope, "allowed_paths": ["docs/**"]}) is not None
    reason = _run(linked_dir, "rm -rf docs/latest", scope)
    assert reason and "docs/latest" in reason, reason
