"""W14. A solitary sudo -h requests help. With arguments -h may consume a host."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("sudo-help") / "repo", files={"src/app": "", "db/in": ""})


def check(repo, line, scoped):
    scope = {
        "lane": "direct", "locked_test_paths": [], "allowed_paths": ["src/**"],
        "tampered": None, "max_nontest_files": 10,
    } if scoped else None
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), {"protected_paths": ["db/**"]},
        check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("line", ["sudo -h", "/usr/bin/sudo -h", "env sudo -h", "sudo --help", "sudo -h > src/log"])
def test_help_has_no_child(repo, line):
    for scoped in (False, True):
        assert check(repo, line, scoped) is None


@pytest.mark.parametrize("line", [
    "sudo -h > db/out", "sudo -h && touch db/out", "sudo -h host touch db/out",
    "sudo -hhost touch db/out", "sudo --host host touch db/out",
    "sudo -h host -D db touch out", "sudo --host", "sudo -u", "sudo -D",
])
def test_redirections_commands_and_missing_values_keep_their_checks(repo, line):
    for scoped in (False, True):
        assert "Next:" in (check(repo, line, scoped) or "")


def test_host_operand_and_help_remain_distinct_in_the_option_reader():
    seen = []
    options = shell_guard._read_wrapper_options(["sudo", "-h"], observe=lambda flag, value: seen.append((flag, value)))
    assert options == (None, None, None, 1)
    assert seen == [("-h", None)]
    assert shell_guard._read_wrapper_options(["sudo", "-h", "host", "true"]) == (None, None, None, 2)
    assert shell_guard._read_wrapper_options(["sudo", "--host"]) is None


@pytest.mark.parametrize("line", ["sudo -h host cat db/in", "sudo --host host cat db/in", "sudo -hhost cat db/in"])
def test_explicit_hosts_preserve_read_commands(repo, line):
    for scoped in (False, True):
        assert check(repo, line, scoped) is None
