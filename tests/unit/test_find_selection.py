"""Only a statically selected find deletion changes the non-test file count."""

from __future__ import annotations

import subprocess

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 2,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("find_count") / "repo", files={
        "src/a.pyc": "", "src/nested/b.pyc": "", "src/c.PYC": "",
        "src/skipped.txt": "", "src/nested/readme": "",
    })


def check(repo, expr, *, scope=SCOPE, existing=None, budget=None):
    return shell_guard._check_run_command(
        repo, repo, scope, f"find src {expr}", set() if existing is None else existing,
        check_write=guard._check_proposed_write, _work_budget=budget,
    )


@pytest.mark.parametrize(("predicate", "pattern", "count"), [
    ("-name", "*.pyc", 2), ("-iname", "A.PYC", 1), ("-name", "?.PYC", 1),
    ("-name", "*.absent", 0), ("-iname", "*.pyc", 3),
])
def test_compare_count_to_find_without_deleting(repo, predicate, pattern, count):
    matches = subprocess.check_output(
        ["find", "src", predicate, pattern, "-print0"], cwd=repo,
    ).split(b"\0")[:-1]
    assert len(set(matches)) == count
    expr = f"{predicate} '{pattern}' -delete"
    assert (check(repo, expr) is None) == (count <= 2)
    if count:
        assert "cap" in check(repo, expr, scope={**SCOPE, "max_nontest_files": count - 1})


def test_count_distinct_modified_paths_without_mutating_the_caller(repo):
    existing = {"src/a.pyc"}
    assert check(repo, "-name '*.pyc' -delete", existing=existing) is None
    assert existing == {"src/a.pyc"}
    assert "cap" in check(repo, "-name '*.pyc' -delete", existing={"src/skipped.txt"})
    assert "exceed cap" in check(repo, "-name '*.absent' -delete", existing={"a", "b", "c"})


@pytest.mark.parametrize("expr", [
    "-delete", "! -name '*.pyc' -delete", "-not -name '*.pyc' -delete",
    "-name '*.pyc' -o -delete", "-delete -name '*.pyc'", "-name '[a].pyc' -delete",
    "-name *.pyc -delete", "-name '$pattern' -delete", "-name '*.pyc' -exec rm {} +",
])
def test_uncertain_selection_keeps_the_full_charge(repo, expr):
    assert "cap" in (check(repo, expr) or "")


def test_every_entry_still_consumes_work_and_must_be_in_scope(repo):
    expr = "-name '*.absent' -delete"
    assert "too many files" in check(repo, expr, budget=[2])
    limited = {**SCOPE, "allowed_paths": ["src/*.pyc", "src/nested/**"]}
    assert "outside allowed_paths" in check(repo, expr, scope=limited)
    locked = {**SCOPE, "locked_test_paths": ["src/skipped.txt"]}
    assert "locked" in check(repo, expr, scope=locked)
