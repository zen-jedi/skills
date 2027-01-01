"""P8.U5 is removed with the `worktree` command. See docs/adr/0004-what-stays.md."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))
import p4_helpers as h  # noqa: E402


@pytest.mark.parametrize("action", ["create", "status", "land-check", "remove"])
def test_the_worktree_command_is_gone(tmp_path, action):
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, answer = h.lcb(repo, "worktree", action)
    assert rc == 2 and answer["code"] == "cli_error" and "worktree" in answer["error"], answer
