"""A name filter on a find deletion does not clear the entries under the start point."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("find_selection") / "repo", files={
        "src/a.pyc": "", "src/nested/b.pyc": "", "src/c.PYC": "",
        "src/skipped.txt": "", "src/nested/readme": "",
    })


def check(repo, expr, *, scope=SCOPE, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, f"find src {expr}",
        check_write=guard._check_proposed_write, _work_budget=budget,
    )


def test_every_entry_still_consumes_work_and_must_be_in_scope(repo):
    expr = "-name '*.absent' -delete"
    assert "too many files" in check(repo, expr, budget=[2])
    limited = {**SCOPE, "allowed_paths": ["src/*.pyc", "src/nested/**"]}
    assert "outside allowed_paths" in check(repo, expr, scope=limited)
    locked = {**SCOPE, "locked_test_paths": ["src/skipped.txt"]}
    assert "locked" in check(repo, expr, scope=locked)
