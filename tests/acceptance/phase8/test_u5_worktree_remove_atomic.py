"""P8.U5: removing a worktree waits until its sandbox mount points are gone. See docs/specs/phase-8.md."""
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))
import p4_helpers as h  # noqa: E402


@pytest.fixture
def linked(tmp_path):
    repo = h.make_repo(tmp_path, with_policy=h.policy(protected_paths=["deploy/"]))
    rc, answer = h.lcb(repo, "worktree", "create", "alpha")
    assert rc == 0, answer
    wt = Path(answer["path"])
    state = wt / ".lcb" / "notes" / "checkpoint"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_bytes(b"saved\x00state\n")
    return repo, wt, state


def check_refusal(rc, answer, repo, wt, state):
    assert rc == 3, answer
    assert answer["removed"] is False and answer["ok"] is False
    assert state.read_bytes() == b"saved\x00state\n"
    assert answer["lcb_cleaned"] is False
    assert answer["reasons"] == ["worktree_not_clean_for_removal"]
    rc, status = h.lcb(repo, "worktree", "status", "--path", str(wt))
    assert rc == 0 and [e["path"] for e in status["worktrees"]] == [str(wt)]


def check_retry(repo, wt):
    rc, answer = h.lcb(repo, "worktree", "remove", "--path", str(wt))
    assert (rc, answer.get("removed"), answer.get("lcb_cleaned")) == (0, True, True), answer
    assert not os.path.lexists(wt)
    assert h.git(repo, "show-ref", "--verify", "refs/heads/lcb/alpha").returncode == 0


@pytest.mark.parametrize("name,mode", [(".bash_profile", 0o444), ("pkg/.vscode", 0o644), ("deploy", 0o444)])
def test_refusal_preserves_state_and_mount_point_then_retry(linked, name, mode):
    repo, wt, state = linked
    target = wt / name
    target.parent.mkdir(exist_ok=True)
    target.touch(mode=mode)
    target.chmod(mode)
    before = target.stat()
    rc, land = h.lcb(repo, "worktree", "land-check", "--path", str(wt))
    assert (rc, land["dirty_count"], land["reasons"]) == (0, 0, [])
    for _ in range(2):
        rc, answer = h.lcb(repo, "worktree", "remove", "--path", str(wt))
        check_refusal(rc, answer, repo, wt, state)
        after = target.stat()
        assert (after.st_ino, after.st_mode, after.st_size) == (before.st_ino, before.st_mode, 0)
    target.unlink()
    check_retry(repo, wt)


def test_live_bind_is_left_for_the_mount_owner(tmp_path, linked):
    if not h.namespaces_work(tmp_path):
        pytest.skip("unshare -rm unavailable")
    repo, wt, state = linked
    rc, answer = h.lcb_with(repo, [wt / ".bash_profile"], "worktree", "remove", "--path", str(wt))
    check_refusal(rc, answer, repo, wt, state)
    check_retry(repo, wt)


def test_ordinary_dirty_file_keeps_its_land_check_reason(linked):
    repo, wt, state = linked
    (wt / ".bash_profile").write_bytes(b"x")
    rc, answer = h.lcb(repo, "worktree", "remove", "--path", str(wt))
    assert (rc, answer["removed"], answer["reasons"]) == (3, False, ["dirty_worktree"])
    assert state.read_bytes() == b"saved\x00state\n"
    assert (wt / ".bash_profile").read_bytes() == b"x"


def test_clean_worktree_with_state_removes_normally(linked):
    repo, wt, _ = linked
    check_retry(repo, wt)
