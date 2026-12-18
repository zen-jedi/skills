"""W18. touch can change timestamps or create files named by items from stdin."""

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
    return init_git_repo(tmp_path_factory.mktemp("items") / "repo", files={"src/in": "", "src/out": ""})


def check(repo, line, scope=SCOPE):
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), None, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", [
    "xargs touch", "xargs -n 1 /usr/bin/touch", "xargs -- touch -c",
    "xargs -I ITEM touch ITEM", "xargs -a src/in touch", "xargs env touch",
    "xargs busybox touch", "xargs env -S 'touch -c'", "xargs taskset 1 touch",
    "xargs flock src/in touch", "chrt -o 0 xargs touch", "parallel touch ::: src/out",
])
def test_scope_requires_known_touch_destinations(repo, line):
    assert "Next:" in (check(repo, line) or "")
    assert check(repo, line, None) is None


@pytest.mark.parametrize("line", [
    "xargs cat", "xargs -I touch echo touch", "xargs printf '%s' touch",
    "xargs env -S 'cat -n' touch", "parallel echo touch ::: src/in",
    "xargs busybox cat", "xargs taskset 1 cat", "touch src/out",
])
def test_readers_data_and_literal_touch_remain_allowed(repo, line):
    assert check(repo, line) is None
