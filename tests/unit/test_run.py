"""The build journal's derived status and the crash points its recovery tests use."""

import signal

import pytest

from lib import git_ops, run


@pytest.mark.parametrize(
    ("step", "completed", "status"),
    [
        ({"action": "claim", "task": "a"}, {}, "running"),
        ({"action": "dispatch", "task": "a"}, {}, "running"),
        ({"action": "stop", "reason": "head_diverged"}, {}, "waiting_for_input"),
        ({"action": "stop", "reason": "budget_exhausted"}, {"a": {}}, "partial"),
        ({"action": "stop", "reason": "budget_exhausted"}, {}, "failed"),
        ({"action": "done"}, {"a": {}}, "accepted"),
    ],
)
def test_status_is_derived_from_the_next_step_and_the_evidence(step, completed, status):
    assert run._status(step, {"completed": completed}) == status


@pytest.mark.parametrize(("gate", "fires"), [("1", True), (None, False), ("0", False), ("yes", False)])
def test_crash_point_needs_the_test_hooks_gate(monkeypatch, gate, fires):
    kills = []
    monkeypatch.setattr(git_ops.os, "kill", lambda pid, sig: kills.append(sig))
    monkeypatch.setenv("LCB_CRASH_AT", "run-before-publish")
    if gate is None:
        monkeypatch.delenv("LCB_TEST_HOOKS", raising=False)
    else:
        monkeypatch.setenv("LCB_TEST_HOOKS", gate)
    git_ops.crash_point("run-after-publish")
    git_ops.crash_point("run-before-publish")
    assert kills == ([signal.SIGKILL] if fires else [])
    env = git_ops.without_crash_hook({"LCB_CRASH_AT": "x", "LCB_TEST_HOOKS": "1", "KEEP": "1"})
    assert env == {"KEEP": "1"}
