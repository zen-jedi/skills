"""TAR_OPTIONS belongs to tar. Keep cpio's member and destination checks independent."""

from __future__ import annotations

import pytest

from conftest import init_git_repo
from lib import guard, shell_guard

SCOPE = {
    "lane": "direct",
    "allowed_paths": ["src/**"],
    "locked_test_paths": [],
    "tampered": None,
    "max_nontest_files": 10,
}


@pytest.fixture(scope="module")
def repo(tmp_path_factory):
    return init_git_repo(tmp_path_factory.mktemp("archives") / "repo", files={"src/file": "data"})


def check(repo, line, scope=SCOPE):
    # Parse only. No archive is opened and none of the shell commands is executed.
    return shell_guard._check_run_command(
        repo, repo, scope, line, set(), None, check_write=guard._check_proposed_write,
    )


@pytest.mark.parametrize("prefix", [
    "TAR_OPTIONS=--verbose ",
    "TAR_OPTIONS=-P ",
    "export TAR_OPTIONS=-P; ",
    "env TAR_OPTIONS=--verbose ",
])
def test_tar_environment_does_not_change_a_bounded_cpio_extraction(repo, prefix):
    command = "cpio -i --no-absolute-filenames < archive.cpio"
    assert check(repo, "cd src && " + command) is None
    assert check(repo, "cd src && " + prefix + command) is None


@pytest.mark.parametrize("line", [
    "cd src && TAR_OPTIONS=--verbose cpio -i < archive.cpio",
    "cd src && export TAR_OPTIONS=-P; cpio --extract < archive.cpio",
    "TAR_OPTIONS=-P cpio -i --no-absolute-filenames < archive.cpio",
])
def test_cpio_still_checks_its_own_options_and_the_destination(repo, line):
    reason = check(repo, line)
    expected = "LCB state" if "--no-absolute-filenames" in line else "without --no-absolute-filenames"
    assert reason and expected in reason and "Next:" in reason


def test_stop_lane_still_blocks_cpio_writes(repo):
    command = "cd src && TAR_OPTIONS=-P cpio -i --no-absolute-filenames < archive.cpio"
    reason = check(repo, command, {**SCOPE, "lane": "stop_for_human"})
    assert reason and "stop_for_human" in reason and "Next:" in reason


@pytest.mark.parametrize("tar", ["tar", "bsdtar", "gtar"])
def test_tar_still_reads_its_options_after_cpio(repo, tar):
    prefix = "export TAR_OPTIONS=-P; cd src && cpio -i --no-absolute-filenames < archive.cpio"
    command = f"{prefix} && {tar} -xf archive.tar"
    reason = check(repo, command)
    assert reason and f"`{tar}`" in reason and "TAR_OPTIONS" in reason and "Next:" in reason
