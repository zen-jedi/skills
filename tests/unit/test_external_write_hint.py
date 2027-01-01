"""A denied write should suggest only remedies that its tool can use."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard
from lib.shell_guard import _check_run_command

ENV = "LCB_ALLOW_EXTERNAL_WRITE_PATHS"
# The shell treats /tmp specially. These are hook inputs only, never opened or executed.
OUTSIDE = "/external-notes"


@pytest.fixture(scope="module")
def checkout(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("hint") / "repo", files={"src/a.py": "one", "docs/b.md": "two"})


@pytest.fixture
def scope():
    return {
        "lane": "plan", "allowed_paths": ["src/**"], "locked_test_paths": [],
        "max_nontest_files": 10, "tampered": None,
    }


@pytest.mark.parametrize("configured", [False, True])
@pytest.mark.parametrize(("command", "target"), [
    (f"echo note > {OUTSIDE}/a.txt", f"{OUTSIDE}/a.txt"),
    (f"cp -R src {OUTSIDE}/copy", f"{OUTSIDE}/copy"),
    (f"git -C {OUTSIDE} restore -- a.txt", OUTSIDE),
])
def test_shell_hint_uses_an_in_repo_path(checkout, scope, monkeypatch, configured, command, target):
    if configured:
        monkeypatch.setenv(ENV, OUTSIDE)
    else:
        monkeypatch.delenv(ENV, raising=False)
    denial = _check_run_command(
        checkout, checkout, scope, command, set(), None, check_write=guard._check_proposed_write,
    )
    assert denial
    reason, separator, hint = denial.partition(". Next: ")
    assert target in reason and "escaping repository root" in reason
    assert separator and "inside the repository" in hint and ENV not in hint


def test_structured_write_can_still_use_the_external_directory(checkout, scope, monkeypatch):
    def check(target):
        return guard._check_proposed_write(checkout, checkout, scope, target, set(), allow_external_memory=True)

    monkeypatch.delenv(ENV, raising=False)
    denial = check(f"{OUTSIDE}/a.txt")
    assert denial and ENV in denial.partition(". Next: ")[2]
    monkeypatch.setenv(ENV, OUTSIDE)
    assert check(f"{OUTSIDE}/a.txt") is None
    assert check(f"{OUTSIDE}-other/a.txt")
    assert check("docs/b.md")
