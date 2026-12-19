"""Scoped xargs can run a direct reader with the simple options from FOLLOWUPS."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
    "tampered": None, "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("readers") / "repo", files={"src/in": ""})


def check(repo, line, scope=SCOPE):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), None, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", [
    "xargs -0 cat < src/in", "xargs -r echo", "xargs -n1 wc -l",
    "xargs -I{} printf '%s' '{}'", "xargs -0 -r -n12 -- cat",
    "xargs -I'{}' echo '{}' touch", "xargs -0 cat > src/out",
])
def test_literal_xargs_readers(repo, line):
    assert check(repo, line) is None


@pytest.mark.parametrize("flag", ["-0", "-r", "-n1", "-I{}"])
@pytest.mark.parametrize("command", ["touch", "env touch", "busybox touch", "cat > out"])
def test_xargs_write_checks_still_apply(repo, flag, command):
    reason = check(repo, f"xargs {flag} {command}")
    expected = "outside allowed_paths" if command == "cat > out" else "touch"
    assert reason and expected in reason and "Next:" in reason


@pytest.mark.parametrize("line", [
    "parallel -0 cat", "xargs -0 -Q cat", "xargs -r env cat", "xargs -IITEM cat",
    "xargs -n1x echo", "xargs -0 -- -r cat", "xargs -r $READER", "xargs -n1",
])
def test_other_xargs_forms_keep_the_existing_refusal(repo, line):
    assert "Next:" in (check(repo, line) or "")
    assert check(repo, line, None) is None
