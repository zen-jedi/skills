"""A destructive find checks the symlink itself as well as its resolved target."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[sys.executable, "-m", "pytest"]],
    "ci_commands": [[sys.executable, "-m", "pytest"]],
    "protected_paths": ["migrations/**"],
    "locked_tests": [],
    "approvers": [],
}

SCOPE: dict[str, Any] = {
    "lane": "plan",
    "locked_test_paths": [],
    "allowed_paths": ["src/**"],
    "tampered": None,
    "max_nontest_files": 10,
}


def _run(root: Path, cmd: str, scope: dict[str, Any] | None, policy: dict[str, Any] | None = None) -> str | None:
    # The real write check, so allowed_paths/protected-path decisions are exercised as on the hook.
    return _check_run_command(root, root, scope, cmd, set(), policy, check_write=guard._check_proposed_write)


def _make_link(root: Path, link: str, target: str) -> None:
    path = root / link
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(target)


@pytest.fixture(scope="module")
def repo(tmp_path_factory) -> Path:
    root = init_git_repo(
        tmp_path_factory.mktemp("symlinks") / "repo",
        files={"README.md": "# r\n", "src/a.txt": "a\n", "src/deep/b.txt": "b\n", "migrations/001.sql": "s\n"},
    )

    _make_link(root, "app/link", "../src/a.txt")
    _make_link(root, "app/dir", "../src/deep")
    _make_link(root, "app/[id]", "../src/a.txt")
    _make_link(root, "app/i", "../src/a.txt")
    _make_link(root, "app/nested/inner", "../../src/a.txt")
    _make_link(root, "src/in_scope", "a.txt")
    _make_link(root, "src/to_readme", "../README.md")
    _make_link(root, "src/alias", "../app/nested")
    git_run(root, "add", "-A")
    git_run(root, "commit", "-m", "links")
    return root


@pytest.mark.parametrize(("cmd", "path"), [
    ("find app/link -delete", "app/link"),
    ("find app/dir -delete", "app/dir"),
    ("find 'app/[id]' -delete", "app/[id]"),
    ("cd app && find link -delete", "app/link"),
    ("find app/nested/inner -delete", "app/nested/inner"),
    ("find src/alias/inner -delete", "app/nested/inner"),
    ("find src/../app/link -delete", "app/link"),
    ("find app/l* -delete", "app/link"),
])
def test_link_path_is_checked_at_the_effective_cwd(repo, cmd, path):
    reason = _run(repo, cmd, SCOPE)
    assert reason and "outside allowed_paths" in reason and path in reason, reason


def test_resolved_target_still_checked(repo):
    reason = _run(repo, "find src/to_readme -delete", SCOPE)
    assert reason and "README.md" in reason


def test_absolute_start(repo):
    reason = _run(repo, f"find {repo / 'app/link'} -delete", SCOPE)
    assert reason and "app/link" in reason


def test_literal_file_name_cannot_admit_a_class_sibling(repo):
    scope = {**SCOPE, "allowed_paths": ["src/**", "app/[id]"]}
    assert _run(repo, "find app/i -delete", scope) is None
    literal = {**scope, "literal_paths": ["app/[id]"]}
    reason = _run(repo, "find app/i -delete", literal)
    assert reason and "app/i" in reason


def test_locked_link(repo):
    scope = {**SCOPE, "locked_test_paths": ["app/link"], "allowed_paths": ["**"]}
    reason = _run(repo, "find app/link -delete", scope)
    assert reason and "locked test" in reason


def test_allowed_link_and_read_only_controls(repo):
    assert _run(repo, "find src/in_scope -delete", SCOPE) is None
    assert _run(repo, "find app/link -print", SCOPE) is None
    assert _run(repo, "find app/link -delete", None, POLICY) is None
    assert _run(repo, "find app/link -delete", None) is None


@pytest.mark.parametrize("cmd", [
    "find app/dir/ -delete",
    "find app/dir/. -delete",
    "find app/dir/// -delete",
    "find app/di*/ -delete",
    "find app/di*/. -delete",
    "cd app && find dir/ -delete",
])
def test_directory_suffix_traverses_target_without_unlinking_start(repo, cmd):
    assert _run(repo, cmd, SCOPE) is None
    # The traversal still needs permission for the file under the resolved directory.
    reason = _run(repo, cmd, {**SCOPE, "allowed_paths": ["app/**"]})
    assert reason and "src/deep/b.txt" in reason, reason
