"""P13.U15 resolution must preserve both the file identity and the scope semantics."""

import os

import pytest

from conftest import init_git_repo
from lib.git_ops import LcbError
from lib.triage import _resolve_targets, _widening_patterns


@pytest.mark.parametrize("ordinary", ["src", "src/*", "src/a.py", "./src/[ab].py"])
def test_ordinary_grants_conflict_with_a_declared_alias(tmp_path, ordinary):
    repo = init_git_repo(tmp_path / "repo", files={"src/a.py": "pass\n"})
    (repo / "alias").symlink_to("src/a.py")
    with pytest.raises(LcbError) as error:
        _resolve_targets(repo, [ordinary], ["src/a.py"], literal_targets=["alias"])
    assert (error.value.exit_code, error.value.code) == (2, "invalid_target")


@pytest.mark.parametrize("name", ["pipe", "cycle", "link-to-wildcard", "file/child"])
def test_non_files_and_ambiguous_resolutions_are_not_planned(tmp_path, name):
    repo = init_git_repo(tmp_path / "repo", files={"file": "data"})
    os.mkfifo(repo / "pipe")
    (repo / "cycle").symlink_to("cycle")
    (repo / "link-to-wildcard").symlink_to("planned?.txt")
    with pytest.raises(LcbError) as error:
        _resolve_targets(repo, [], ["file"], literal_targets=[name])
    assert (error.value.exit_code, error.value.code) == (2, "invalid_target")


def test_retriage_distinguishes_only_patterns_that_could_change_meaning(tmp_path):
    paths = ["src/a.py", "src/[a].py"]
    assert _widening_patterns(tmp_path, paths, paths, paths, current_literal=paths) == ["src/[a].py"]
