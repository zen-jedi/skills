"""Keep revision arguments separate from the paths checked by the scoped shell guard."""
from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard
from lib.shell_commands import _git_path_restore_operands
from lib.shell_guard import _check_run_command


@pytest.mark.parametrize(("args", "paths"), [
    (["-s", "HEAD~1", "src/a.py"], ["src/a.py"]),
    (["--source", "v1", "src/a.py", "docs/b.py"], ["src/a.py", "docs/b.py"]),
    (["-s", "src/a.py", "src/a.py"], ["src/a.py"]),
    (["--source=main", "docs/b.py"], ["docs/b.py"]),
    (["-sHEAD", "docs/b.py"], ["docs/b.py"]),
    (["--", "-s", "docs/b.py", "--source"], ["-s", "docs/b.py", "--source"]),
    (["-s", "HEAD", "--", "-s", "docs/b.py"], ["-s", "docs/b.py"]),
    (["-s", "$REF", "src/a.py"], ["$REF", "src/a.py"]),
    (["-s", "refs/*", "src/a.py"], ["refs/*", "src/a.py"]),
    (["-s", "HEAD", "-p"], ["HEAD"]),
    (["-s"], []),
])
def test_restore_operands(args, paths):
    assert _git_path_restore_operands("restore", args) == paths


@pytest.fixture(scope="module")
def checkout(tmp_path_factory):
    return init_git_repo(
        tmp_path_factory.mktemp("restore") / "repo",
        files={"src/a.py": "one", "docs/b.py": "two", "tests/test_pin.py": "three"},
    )


@pytest.mark.parametrize(("command", "blocked_path"), [
    ("git restore -s HEAD~1 src/a.py", None),
    ("git restore --source refs/heads/dev src/a.py", None),
    ("git restore -s HEAD~1 src/a.py docs/b.py", "docs/b.py"),
    ("git restore --source HEAD~1 tests/test_pin.py", "tests/test_pin.py"),
    ("git restore --source HEAD~1 -- docs/b.py", "docs/b.py"),
    ("git restore -p -s HEAD~1", "HEAD~1"),
])
def test_scoped_restore(checkout, command, blocked_path):
    scope = {
        "lane": "plan", "locked_test_paths": ["tests/test_pin.py"], "tampered": None,
        "max_nontest_files": 10, "allowed_paths": ["src/**", "tests/**"],
    }
    denial = _check_run_command(
        checkout, checkout, scope, command, set(), None, check_write=guard._check_proposed_write,
    )
    if blocked_path is None:
        assert denial is None
    else:
        assert denial and blocked_path in denial
