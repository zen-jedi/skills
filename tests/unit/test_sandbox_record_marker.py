"""P6.U7. A host mount point at the record path alone does not enroll the project."""

from __future__ import annotations

import json
import os

import pytest

from conftest import init_git_repo
from lib import sandbox


@pytest.fixture
def repo(tmp_path):
    return init_git_repo(tmp_path / "repo", files={"src/app.py": "x = 1\n"})


def test_empty_record_mount_is_absent_for_both_root_checks(repo, monkeypatch):
    marker = repo / ".git/lcb"
    marker.touch(mode=0o444)
    before = marker.lstat()
    monkeypatch.setattr(sandbox, "run_git", lambda *_a, **_kw: pytest.fail("root lookup must not run Git"))
    assert sandbox.lcb_root_above(str(repo / "src")) is None
    assert not sandbox.inside_an_lcb_worktree(repo / "src")
    assert marker.lstat() == before


@pytest.mark.parametrize("kind", ["directory", "nonempty", "symlink", "dangling", "hardlink", "fifo"])
def test_actual_or_unusable_record_still_marks_the_root(repo, kind):
    marker = repo / ".git/lcb"
    empty = repo / "empty"
    empty.touch()
    if kind == "directory":
        marker.mkdir()
    elif kind == "nonempty":
        marker.write_text("x")
    elif kind == "hardlink":
        marker.hardlink_to(empty)
    elif kind == "fifo":
        os.mkfifo(marker)
    else:
        marker.symlink_to(empty if kind == "symlink" else repo / "missing")
    assert sandbox.lcb_root_above(str(repo / "src")) == repo.resolve()
    assert sandbox.inside_an_lcb_worktree(repo / "src")


@pytest.mark.parametrize("name", [".lcb-policy.json", ".lcb"])
def test_worktree_markers_remain_authoritative(repo, name):
    (repo / ".git/lcb").touch()
    (repo / name).touch()
    assert sandbox.lcb_root_above(str(repo / "src")) == repo.resolve()
    assert sandbox.inside_an_lcb_worktree(repo / "src")


@pytest.mark.parametrize("project", ["src", ".."])
@pytest.mark.parametrize("mode", ["hook-claude-pretool", "hook-claude-stop"])
def test_host_hooks_match_an_absent_record_during_the_mount(repo, project, mode, run_lcb):
    cwd = repo / "src"
    payload = {"cwd": str(cwd), "tool_name": "Write", "tool_input": {"file_path": "app.py", "content": "x"}}

    def invoke():
        result = run_lcb("guard", "--mode", mode, cwd=cwd, stdin=json.dumps(payload),
                         env={"CLAUDE_PROJECT_DIR": str((repo / project).resolve())})
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout or "{}")

    assert invoke() == {}
    marker = repo / ".git/lcb"
    marker.touch(mode=0o444)
    assert invoke() == {}
    marker.unlink()
    marker.mkdir()
    denied = invoke()
    if mode == "hook-claude-pretool":
        assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    else:
        assert denied["decision"] == "block"
