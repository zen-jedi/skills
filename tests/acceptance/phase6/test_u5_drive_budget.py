"""P6.U5: the drive's wait budget bounds only the wait for OpenCode. See docs/specs/phase-6.md.

Every budget runs on phase 6's controlled clock (`p6_helpers.Clock`, `p6_helpers.drive`). It moves only when the
coordinator sleeps or when a test moves it at a precise point: during the drive's first status read, inside its
claim, inside `_receive` after the answer, or at the end of a verify command. No case depends on the machine's load.
Loopback networking only: phase 5's fake OpenCode server (`p6_helpers.FakeOpenCode`), no live server or model. The
build case runs the real candidate checks, which need bubblewrap, as phase 5's and P6.U3's hosted build tests do.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import p6_helpers as h
import pytest

import lcb
from lib import build, coordinator, opencode, run, verify_budget

BUDGET = 30
START = h.Clock().now
ANSWER = [h.PY, "-c", "import sys; assert sys.stdin.read() == '73'"]
STORE = "import json\n\ndef load(path):\n    return json.loads(path.read_text()) if path.exists() else []\n\n" \
        "def save(path, rows):\n    path.write_text(json.dumps(rows))\n"
SESSION = re.compile(r"ses_[0-9a-f]{32}")
MESSAGE = re.compile(r"msg_[0-9a-f]{32}")


def _start(tmp_path: Path, server: str, *tasks: str, verify: list[str] | None = None) -> Path:
    """A started OpenCode review run (id `default`) with one task per id, in order, each accepting the reply `73`."""
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    plan = {"goal": "Review", "mode": "review", "opencode": {"server": server, "max_attempts": 1},
            "tasks": [{"id": task, "prompt": "Reply 73.", "verify": verify or ANSWER} for task in tasks or ("only",)]}
    path = tmp_path / "review.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    rc, out = h.lcb(repo, "run", "start", "--plan", str(path))
    assert rc == 0 and out["event"] == "started", out
    return repo


def _late_in(monkeypatch: pytest.MonkeyPatch, clock: h.Clock, operation: str) -> list[float]:
    """The drive's first `run.transition` for `operation` ("status": its first status read; "resume": its claim)
    takes longer than the whole budget: the clock passes the deadline inside that call. Returns when it moved."""
    real = run.transition
    moved: list[float] = []

    def transition(args: Any, *rest: Any, **kwargs: Any) -> dict[str, Any]:
        result = real(args, *rest, **kwargs)
        if args.operation == operation and not moved:
            moved.append(clock.now)
            clock.now += BUDGET + 1
        return result

    monkeypatch.setattr(run, "transition", transition)
    return moved


def _answer_late(monkeypatch: pytest.MonkeyPatch, clock: h.Clock) -> list[tuple[str, str]]:
    """Inside the drive's first `_receive`, after the answer has arrived, the clock passes the drive's deadline: the
    reply came at the last moment. Returns (session, outcome) for every `_receive`."""
    real = coordinator._receive
    seen: list[tuple[str, str]] = []

    def receive(server: str, root: Path, attempt: dict[str, Any], deadline: float) -> tuple[str, dict[str, Any]]:
        outcome, data = real(server, root, attempt, deadline)
        seen.append((attempt["session"], outcome))
        if len(seen) == 1:
            assert clock.now < deadline, "the answer arrived within the budget"
            clock.now = deadline + 1
        return outcome, data

    monkeypatch.setattr(coordinator, "_receive", receive)
    return seen


class _SlowVerify:
    """`verify_budget` for `coordinator` only. When the `lcb verify` process ends, the clock moves by the seconds
    its verify command wrote to `took`: a verify command that ran that long (TD-28 moved the launch to
    `verify_budget.run_bounded`; the seam follows it)."""

    def __init__(self, clock: h.Clock, took: Path) -> None:
        self.clock = clock
        self.took = took

    def run_bounded(self, argv: Any, timeout: Any, **kwargs: Any) -> tuple[int, str, str, bool]:
        proc = subprocess.run(argv, input=kwargs.get("input_bytes"), capture_output=True, cwd=kwargs.get("cwd"),
                              pass_fds=kwargs.get("pass_fds", ()))  # noqa: PLW1510 (the coordinator's own arguments)
        if self.took.exists():
            self.clock.now += float(self.took.read_text(encoding="utf-8"))
            self.took.unlink()
        return (proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace"),
                False)

    def __getattr__(self, name: str) -> Any:
        return getattr(verify_budget, name)


def _posts(host: h.FakeOpenCode) -> list[str]:
    return [path for method, path, _auth in host.requests if method == "POST"]


def _saved(repo: Path) -> dict[str, Any]:
    """The run as the journal records it (a separate `run status` process; exit 4 at a stop)."""
    rc, out = h.lcb(repo, "run", "status")
    assert rc in (0, 4) and "run" in out, out
    return out["run"]


def _assert_expired_at_dispatch(rc: int, out: dict[str, Any], task: str, remaining: list[str]) -> dict[str, Any]:
    """What an expired dispatch returns: exit 4, `running`, `wait_timeout`, and a pending attempt with its session,
    message and `last_wait`. Returns that attempt."""
    assert rc == 4, out
    assert (out["ok"], out["status"], out["reason"]) == (False, "running", "wait_timeout"), out
    assert out["next"] == {"action": "dispatch", "task": task}, out
    assert out["remaining_tasks"] == remaining, out
    claim = out["run"]["claim"]
    assert claim["task"] == task and claim["worker"] == opencode.WORKER, claim
    attempt = claim["attempts"][-1]
    assert attempt["status"] == "pending" and attempt["last_wait"] == "wait_timeout", attempt
    assert SESSION.fullmatch(attempt["session"]) and MESSAGE.fullmatch(attempt["message"]), attempt
    return attempt


def _assert_done(rc: int, out: dict[str, Any], tasks: list[str]) -> None:
    assert rc == 0, out
    assert (out["ok"], out["status"], out["reason"]) == (True, "accepted", None), out
    assert out["next"] == {"action": "done"} and out["remaining_tasks"] == [], out
    assert list(out["run"]["completed"]) == tasks and out["run"]["claim"] is None, out


# A budget spent before the claim.


def test_a_budget_spent_before_the_claim_still_claims_and_prepares(tmp_path: Path, monkeypatch) -> None:
    with h.FakeOpenCode().running() as host:
        repo = _start(tmp_path, host.url)
        clock = h.Clock()
        moved = _late_in(monkeypatch, clock, "status")
        rc, out = h.drive(repo, "--wait-seconds", str(BUDGET), clock=clock)
        assert moved == [START], "the deadline passed during the first status read, before anything else"
        attempt = _assert_expired_at_dispatch(rc, out, "only", ["only"])
        assert len(out["run"]["claim"]["attempts"]) == 1
        assert set(attempt) == {"status", "session", "message", "prompt", "last_wait"}, attempt
        assert attempt["prompt"].endswith("Task: Reply 73."), attempt
        assert out["run"]["completed"] == {}
        assert host.requests == [] and host.sessions == {}, "an expired call does not contact OpenCode"
        assert host.options["prompt_posts"] == 0
        assert _saved(repo)["claim"] == out["run"]["claim"], "the claim, the attempt and last_wait are saved"

        rc, final = h.drive(repo, "--wait-seconds", str(BUDGET))
    _assert_done(rc, final, ["only"])
    done = final["run"]["completed"]["only"]["attempts"]
    assert [(a["session"], a["message"], a["status"], a["text"]) for a in done] == [
        (attempt["session"], attempt["message"], "answered", "73")]
    assert host.options["prompt_posts"] == 1
    assert _posts(host) == ["/api/session", f"/api/session/{attempt['session']}/prompt"]
    assert list(host.sessions) == [attempt["session"]]
    assert host.sessions[attempt["session"]]["user"]["id"] == attempt["message"]


# A budget spent while the reply arrives.


def test_a_budget_spent_while_the_reply_arrives_still_verifies_and_integrates(tmp_path: Path, monkeypatch) -> None:
    with h.FakeOpenCode().running() as host:
        repo = _start(tmp_path, host.url)
        clock = h.Clock()
        seen = _answer_late(monkeypatch, clock)
        rc, out = h.drive(repo, "--wait-seconds", str(BUDGET), clock=clock)
    _assert_done(rc, out, ["only"])
    assert clock.now > START + BUDGET, "the deadline had passed before the verify"
    [(sid, outcome)] = seen
    assert outcome == "answered"
    proof = out["run"]["completed"]["only"]
    assert [(a["session"], a["status"], a["text"], a["reply_id"]) for a in proof["attempts"]] == [
        (sid, "answered", "73", f"msg_answer_{sid}")]
    assert proof["verification"]["passed"] is True and proof["verification"]["cmd"] == ANSWER, proof
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert receipt["passed"] is True and receipt["stdin_sha256"] == hashlib.sha256(b"73").hexdigest()
    assert host.options["prompt_posts"] == 1 and _posts(host) == ["/api/session", f"/api/session/{sid}/prompt"]
    assert _saved(repo) == out["run"]


def test_a_budget_spent_on_the_first_task_stops_at_the_second_dispatch(tmp_path: Path, monkeypatch) -> None:
    with h.FakeOpenCode().running() as host:
        repo = _start(tmp_path, host.url, "one", "two")
        clock = h.Clock()
        seen = _answer_late(monkeypatch, clock)
        rc, out = h.drive(repo, "--wait-seconds", str(BUDGET), clock=clock)
        [(first, outcome)] = seen
        assert outcome == "answered"
        attempt = _assert_expired_at_dispatch(rc, out, "two", ["two"])
        assert list(out["run"]["completed"]) == ["one"], "the first task is integrated"
        one = out["run"]["completed"]["one"]
        assert [(a["session"], a["status"], a["text"]) for a in one["attempts"]] == [(first, "answered", "73")]
        assert one["verification"]["passed"] is True
        assert len(out["run"]["claim"]["attempts"]) == 1 and attempt["session"] != first, out["run"]["claim"]
        assert attempt["prompt"].endswith("Task: Reply 73."), attempt
        assert host.options["prompt_posts"] == 1, "no prompt request for the second task"
        assert _posts(host) == ["/api/session", f"/api/session/{first}/prompt"]
        assert list(host.sessions) == [first]
        assert not any(attempt["session"] in path for _m, path, _a in host.requests), "OpenCode never saw it"
        assert _saved(repo) == out["run"]

        rc, final = h.drive(repo, "--wait-seconds", str(BUDGET))
    _assert_done(rc, final, ["one", "two"])
    two = final["run"]["completed"]["two"]["attempts"]
    assert [(a["session"], a["message"], a["status"]) for a in two] == [
        (attempt["session"], attempt["message"], "answered")]
    assert final["run"]["completed"]["one"] == one
    assert host.options["prompt_posts"] == 2
    assert _posts(host) == ["/api/session", f"/api/session/{first}/prompt",
                            "/api/session", f"/api/session/{attempt['session']}/prompt"]


# A slow verify.


@pytest.mark.parametrize(("starts", "answer"), [("before", "73"), ("before", "74"), ("after", "73")],
                         ids=["before-deadline-passes", "before-deadline-rejects", "after-deadline-passes"])
def test_a_slow_verify_runs_to_its_end_and_its_result_is_recorded(tmp_path: Path, monkeypatch, starts: str,
                                                                  answer: str) -> None:
    """The verify command takes ten budgets. It starts before the deadline, or after it (the deadline passed while
    the reply arrived)."""
    clock = h.Clock()
    took, finished = tmp_path / "verify-took", tmp_path / "verify-finished"
    verify = [h.PY, "-c", "import pathlib, sys; ok = sys.stdin.read() == '73'; "
                          f"pathlib.Path({str(took)!r}).write_text('{10 * BUDGET}'); "
                          f"pathlib.Path({str(finished)!r}).write_text(str(ok)); sys.exit(0 if ok else 1)"]
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = answer
        repo = _start(tmp_path, host.url, verify=verify)
        seen = _answer_late(monkeypatch, clock) if starts == "after" else []
        monkeypatch.setattr(coordinator.verify_budget, "run_bounded", _SlowVerify(clock, took).run_bounded)
        rc, out = h.drive(repo, "--wait-seconds", str(BUDGET), clock=clock)
    assert finished.exists(), f"the verify command ran: {out}"
    assert finished.read_text(encoding="utf-8") == str(answer == "73"), "to its end"
    assert not took.exists() and clock.now > START + 10 * BUDGET, "and it took ten budgets"
    assert len(seen) == (1 if starts == "after" else 0)
    assert host.options["prompt_posts"] == 1
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert receipt["cmd"] == verify and receipt["stdin_sha256"] == hashlib.sha256(answer.encode()).hexdigest()
    if answer == "73":
        _assert_done(rc, out, ["only"])
        proof = out["run"]["completed"]["only"]
        assert proof["verification"]["passed"] is True and proof["verification"]["cmd"] == verify, proof
        assert receipt["passed"] is True
    else:
        assert rc == 4, out
        assert (out["ok"], out["status"], out["reason"]) == (False, "failed", "reply_rejected"), out
        attempt = out["run"]["claim"]["attempts"][-1]
        assert (attempt["status"], attempt["reason"], attempt["text"]) == ("rejected", "reply_rejected", "74")
        assert attempt["verification"]["passed"] is False and receipt["passed"] is False, attempt
        assert out["run"]["completed"] == {}
    assert _saved(repo) == out["run"], "the result is recorded"


# Build mode.


def test_a_hosted_build_still_checks_and_lands_its_candidate_after_the_deadline(tmp_path: Path, monkeypatch,
                                                                               capsys) -> None:
    """`project build` (from a host shell, in this process under the controlled clock): the deadline passes after the
    first wave's candidate reply. The wave is still checked and landed; the drive then claims and prepares the second
    wave and stops at its dispatch."""
    project, _sha = h.make_project(tmp_path)
    clock = h.Clock()
    calls: list[tuple[str, str]] = []

    def spy(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def wrapper(root: Path, state: dict[str, Any], *rest: Any) -> Any:
            assert clock.now > START + BUDGET, f"{name} runs after the deadline"
            calls.append((name, state["claim"]["task"]))
            return real(root, state, *rest)
        return wrapper

    monkeypatch.setattr(build, "check_candidate", spy("check_candidate", build.check_candidate))
    monkeypatch.setattr(build, "land", spy("land", build.land))
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = "```python\n" + STORE + "```"
        seen = _answer_late(monkeypatch, clock)
        monkeypatch.setattr(coordinator, "time", clock)
        monkeypatch.setattr(opencode, "time", clock)
        code = lcb.main(["--repo", str(project), "project", "build", "--server", host.url,
                         "--wait-seconds", str(BUDGET)])
        out = json.loads(capsys.readouterr().out)
    [(first, outcome)] = seen
    assert outcome == "answered"
    assert calls == [("check_candidate", "persist"), ("land", "persist")]
    attempt = _assert_expired_at_dispatch(code, out, "validate", ["validate"])
    assert list(out["run"]["completed"]) == ["persist"], out["run"]["completed"]
    persist = out["run"]["completed"]["persist"]
    assert [(a["session"], a["status"]) for a in persist["attempts"]] == [(first, "answered")]
    assert persist["build_receipt"]["revision"] == persist["commit"]
    assert h.git(project, "rev-parse", "HEAD").stdout.strip() == persist["commit"], "the candidate landed"
    assert len(out["run"]["claim"]["attempts"]) == 1 and attempt["session"] != first
    assert host.options["prompt_posts"] == 1, "no prompt request for the second wave"
    assert _posts(host) == ["/api/session", f"/api/session/{first}/prompt"]
    assert list(host.sessions) == [first]
    assert _saved(project) == out["run"]


# The phase 5 scenario under simulated load.


@pytest.mark.parametrize("operation", ["status", "resume"], ids=["before-the-claim", "during-the-claim"])
def test_the_phase5_wait_budget_steps_give_the_attempt_under_simulated_load(tmp_path: Path, monkeypatch,
                                                                            operation: str) -> None:
    """The steps of the frozen `tests/acceptance/phase5/test_u4_opencode.py::test_wait_budget_retains_the_same_attempt`,
    with its 2-second budget spent before the claim, or inside it (where the frozen test failed with `KeyError:
    'attempts'`)."""
    with h.FakeOpenCode().running() as host:
        host.options["pending"] = True
        host.options["answer"] = "73\r\n"
        repo = _start(tmp_path, host.url, "one",
                      verify=[h.PY, "-c", "import sys; assert sys.stdin.buffer.read() == b'73\\r\\n'"])
        clock = h.Clock()
        moved = _late_in(monkeypatch, clock, operation)
        rc, paused = h.drive(repo, "--wait-seconds", "2", clock=clock)
        assert len(moved) == 1, "the budget ran out inside the chosen step"
        assert rc == 4, paused
        assert paused["remaining_tasks"] == ["one"]
        assert paused["status"] == "running" and paused["reason"] == "wait_timeout"
        attempt = paused["run"]["claim"]["attempts"][0]
        assert attempt["last_wait"] == "wait_timeout"
        assert attempt["status"] == "pending" and host.requests == [], "expired: OpenCode was not contacted"
        host.options["pending"] = False
        rc, final = h.drive(repo)
    assert rc == 0, final
    assert final["run"]["completed"]["one"]["attempts"][0]["session"] == attempt["session"]
    assert final["run"]["completed"]["one"]["attempts"][0]["message"] == attempt["message"]
    assert host.options["prompt_posts"] == len(host.sessions) == 1


# What stays as it is.


def test_an_expired_call_on_a_sent_attempt_contacts_nobody_and_keeps_its_ids(tmp_path: Path, monkeypatch) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["pending"] = True
        repo = _start(tmp_path, host.url)
        rc, paused = h.drive(repo, "--wait-seconds", "2")  # the controlled clock: pending after two seconds of polls
        attempt = _assert_expired_at_dispatch(rc, paused, "only", ["only"])
        assert host.options["prompt_posts"] == 1
        seen = list(host.requests)

        host.options["pending"] = False  # the answer is there, but this call has no time left to read it
        clock = h.Clock()
        _late_in(monkeypatch, clock, "status")
        rc, out = h.drive(repo, "--wait-seconds", str(BUDGET), clock=clock)
        assert _assert_expired_at_dispatch(rc, out, "only", ["only"]) == attempt
        assert out["run"]["claim"]["attempts"] == [attempt]
        assert host.requests == seen, "no request at all, so no second prompt"
        assert _saved(repo)["claim"]["attempts"] == [attempt]

        rc, final = h.drive(repo, "--wait-seconds", str(BUDGET))
    _assert_done(rc, final, ["only"])
    done = final["run"]["completed"]["only"]["attempts"]
    assert [(a["session"], a["message"], a["status"]) for a in done] == [
        (attempt["session"], attempt["message"], "answered")]
    assert host.options["prompt_posts"] == 1


def test_an_expired_dispatch_keeps_the_journal_compare_and_swap(tmp_path: Path, monkeypatch) -> None:
    """The journal changes between the drive's status read and its `wait_timeout` save: the save is refused."""
    with h.FakeOpenCode().running() as host:
        host.options["pending"] = True
        repo = _start(tmp_path, host.url)
        rc, paused = h.drive(repo, "--wait-seconds", "2")
        attempt = _assert_expired_at_dispatch(rc, paused, "only", ["only"])
        seen = list(host.requests)

        clock = h.Clock()
        real = run.transition
        rewritten: list[str] = []

        def transition(args: Any, *rest: Any, **kwargs: Any) -> dict[str, Any]:
            result = real(args, *rest, **kwargs)
            if args.operation == "status" and not rewritten:
                rewritten.append(h.rewrite_journal(repo, h.JOURNAL, lambda state: None))
                clock.now += BUDGET + 1
            return result

        monkeypatch.setattr(run, "transition", transition)
        rc, out = h.drive(repo, "--wait-seconds", str(BUDGET), clock=clock)
    assert rc == 3 and out.get("code") == "run_changed", out
    assert h.rev(repo, h.JOURNAL) == rewritten[0], "the other writer's journal stays"
    assert host.requests == seen
    assert _saved(repo)["claim"]["attempts"] == [attempt]


@pytest.mark.parametrize("seconds", ["0", "86401"])
def test_the_wait_budget_range_is_unchanged_out_of_range(tmp_path: Path, seconds: str) -> None:
    repo = _start(tmp_path, "http://127.0.0.1:9")
    journal = h.rev(repo, h.JOURNAL)
    rc, out = h.drive(repo, "--wait-seconds", seconds)
    assert rc == 2 and out.get("code") == "invalid_drive", out
    assert h.rev(repo, h.JOURNAL) == journal


@pytest.mark.parametrize("seconds", ["1", "86400"])
def test_the_wait_budget_range_is_unchanged_in_range(tmp_path: Path, seconds: str) -> None:
    with h.FakeOpenCode().running() as host:
        repo = _start(tmp_path, host.url)
        rc, out = h.drive(repo, "--wait-seconds", seconds)
    _assert_done(rc, out, ["only"])
    assert host.options["prompt_posts"] == 1


def test_the_coordinator_lock_is_unchanged(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        repo = _start(tmp_path, host.url)
        journal = h.rev(repo, h.JOURNAL)
        fd = os.open(h.git_dir(repo), os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # another coordinator holds the worktree
            rc, out = h.drive(repo, "--wait-seconds", str(BUDGET))
        finally:
            os.close(fd)
    assert rc == 4 and out.get("code") == "coordinator_busy", out
    assert h.rev(repo, h.JOURNAL) == journal and host.requests == []


# The README.


@pytest.mark.parametrize("readme", ["scripts/lib/README.md", "adapters/claude/README.md"])
def test_the_readme_says_what_the_wait_budget_bounds(readme: str) -> None:
    """The README states, verbatim, that `--wait-seconds` bounds only the OpenCode wait and what
    `--verify-seconds` bounds (TD-28: each coordinator-run verification, the second host checker included;
    a deliberate expiry is a `verification_timeout` that cannot integrate)."""
    flat = " ".join((h.LCB_ROOT / readme).read_text(encoding="utf-8").split())
    sentence = ("`run drive --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, verifying and integrating always run. `--verify-seconds` (TD-28, default 900) bounds each verification the coordinator runs itself, including the second host checker; a deliberate expiry is a `verification_timeout` that cannot integrate.")
    assert sentence in flat, f"{readme} states, verbatim: {sentence}"
