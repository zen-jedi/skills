"""P6.U5: the wait budget of `project build` bounds only the wait for OpenCode. See docs/specs/phase-6.md.

The budget runs on phase 6's controlled clock (`p6_helpers.Clock`): the test moves it inside `_receive` after the
answer, so nothing depends on the machine's load. Loopback networking only: phase 5's fake OpenCode server
(`p6_helpers.FakeOpenCode`), no live server or model. The candidate checks are real and need bubblewrap.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import p6_helpers as h
import pytest

import lcb
from lib import build, coordinator, opencode

BUDGET = 30
START = h.Clock().now
STORE = "import json\n\ndef load(path):\n    return json.loads(path.read_text()) if path.exists() else []\n\n" \
        "def save(path, rows):\n    path.write_text(json.dumps(rows))\n"
SESSION = re.compile(r"ses_[0-9a-f]{32}")
MESSAGE = re.compile(r"msg_[0-9a-f]{32}")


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


def _posts(host: h.FakeOpenCode) -> list[str]:
    return [path for method, path, _auth in host.requests if method == "POST"]


def _saved(repo: Path) -> dict[str, Any]:
    """The run as the journal records it."""
    return json.loads(h.git(repo, "show", f"{h.JOURNAL}:state.json").stdout)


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


# The README.


@pytest.mark.parametrize("readme", ["scripts/lib/README.md", "adapters/claude/README.md"])
def test_the_readme_says_what_the_wait_budget_bounds(readme: str) -> None:
    """The README states, verbatim, that `--wait-seconds` bounds only the OpenCode wait."""
    flat = " ".join((h.LCB_ROOT / readme).read_text(encoding="utf-8").split())
    sentence = ("`project build --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, checking and "
                "landing always run.")
    assert sentence in flat, f"{readme} states, verbatim: {sentence}"
