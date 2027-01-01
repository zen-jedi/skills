"""The journal of `project build`: its wait budget, compare-and-swap, lock, recovery and refusals.

These properties were pinned on the removed `run` command; each test here drives the real `project build` against
phase 6's fake OpenCode server on loopback, under its controlled clock. Bubblewrap runs the public test and owner
checks, as in the frozen hosted build tests.
"""

from __future__ import annotations

import contextlib
import fcntl
import io
import json
import os
import shlex
import signal
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance" / "phase6"))

import p6_helpers as h  # noqa: E402
from p3_helpers import lcb_raw  # noqa: E402

import lcb  # noqa: E402
from lib import coordinator, opencode, run  # noqa: E402

BUDGET = 30
STORE = "import json\n\ndef load(path):\n    return json.loads(path.read_text()) if path.exists() else []\n\n" \
        "def save(path, rows):\n    path.write_text(json.dumps(rows))\n"
MERGE = """def merge(rows, text):
    import json
    known = {row['id']: row for row in rows}
    for line in text.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict) or not all(isinstance(row.get(k), str) and row[k] for k in ('id', 'value')):
            raise ValueError('invalid record')
        known.setdefault(row['id'], {k: row[k] for k in ('id', 'value')})
    return list(known.values())
"""


class Host(h.FakeOpenCode):
    """Answers the storage wave with `STORE` and the other one with `MERGE`, unless a test sets `answer`."""

    def __init__(self) -> None:
        super().__init__()
        self.options["answer"] = None
        reply = self.server.RequestHandlerClass.reply

        def choose(handler: Any, payload: Any) -> None:
            for session in self.sessions.values():
                if "user" in session and session["answer"] is None:
                    session["answer"] = MERGE if "def merge(rows, text)" in session["user"]["text"] else STORE
            reply(handler, payload)

        self.server.RequestHandlerClass.reply = choose  # type: ignore[attr-defined]


@pytest.fixture
def host():
    with Host().running() as server:
        yield server


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return h.make_project(tmp_path)[0]


def build(project: Path, server: str, *args: str, wait: int | str = BUDGET,
          clock: h.Clock | None = None) -> tuple[int, dict[str, Any]]:
    clock = clock or h.Clock()
    out = io.StringIO()
    with mock.patch.object(coordinator, "time", clock), mock.patch.object(opencode, "time", clock), \
            contextlib.redirect_stdout(out):
        code = lcb.main(["--repo", str(project), "project", "build", "--server", server, "--wait-seconds", str(wait),
                         *args])
    return code, json.loads(out.getvalue())


def saved(project: Path) -> dict[str, Any]:
    return json.loads(h.git(project, "show", f"{h.JOURNAL}:state.json").stdout)


def late_in(monkeypatch: pytest.MonkeyPatch, clock: h.Clock, operation: str) -> None:
    """The coordinator's first `run.transition` for `operation` outlasts the whole wait budget. The `status` read of
    a resumed build runs before the coordinator sets its deadline, so only reads after that count."""
    real = run.transition
    moved: list[bool] = []

    def transition(args: Any, *rest: Any, **kwargs: Any) -> dict[str, Any]:
        result = real(args, *rest, **kwargs)
        if args.operation == operation and clock.reads and not moved:
            moved.append(True)
            clock.now += BUDGET + 1
        return result

    monkeypatch.setattr(run, "transition", transition)


def pending(project: Path, host: Host) -> dict[str, Any]:
    """Start a build that stops with a sent, unanswered attempt. Returns the attempt."""
    host.options["pending"] = True
    rc, out = build(project, host.url, wait=2)
    assert (rc, out["status"], out["reason"]) == (4, "running", "wait_timeout"), out
    host.options["pending"] = False
    [attempt] = out["run"]["claim"]["attempts"]
    assert attempt["status"] == "pending" and attempt["last_wait"] == "wait_timeout", attempt
    assert host.options["prompt_posts"] == 1
    return attempt


# The wait budget.


@pytest.mark.parametrize("operation", ["status", "claim"])
def test_a_budget_spent_before_dispatch_still_claims_and_prepares(project, host, monkeypatch, operation) -> None:
    clock = h.Clock()
    late_in(monkeypatch, clock, operation)
    rc, out = build(project, host.url, clock=clock)
    assert (rc, out["status"], out["reason"]) == (4, "running", "wait_timeout"), out
    assert out["next"] == {"action": "dispatch", "task": "persist"}
    [attempt] = out["run"]["claim"]["attempts"]
    assert set(attempt) == {"status", "session", "message", "prompt", "last_wait"}, attempt
    assert host.requests == [], "an expired call does not contact OpenCode"
    assert saved(project) == out["run"], "the claim, the attempt and last_wait are saved"

    rc, final = build(project, host.url)
    assert rc == 0 and final["status"] == "accepted", final
    [done] = final["run"]["completed"]["persist"]["attempts"]
    assert (done["session"], done["message"]) == (attempt["session"], attempt["message"])
    assert host.options["prompt_posts"] == len(host.sessions) == 2


def test_an_expired_call_on_a_sent_attempt_contacts_nobody_and_keeps_its_ids(project, host, monkeypatch) -> None:
    attempt = pending(project, host)
    seen = list(host.requests)
    clock = h.Clock()
    with monkeypatch.context() as patch:
        late_in(patch, clock, "status")
        rc, out = build(project, host.url, clock=clock)
    assert (rc, out["reason"]) == (4, "wait_timeout"), out
    assert out["run"]["claim"]["attempts"] == saved(project)["claim"]["attempts"] == [attempt]
    assert host.requests == seen, "no request at all, so no second prompt"

    rc, final = build(project, host.url)
    assert rc == 0, final
    [done] = final["run"]["completed"]["persist"]["attempts"]
    assert (done["session"], done["message"], done["status"]) == (attempt["session"], attempt["message"], "answered")
    assert host.options["prompt_posts"] == 2, "one prompt for each wave"


def test_a_socket_timeout_keeps_the_attempt_pending(project, host, monkeypatch) -> None:
    attempt = pending(project, host)
    monkeypatch.setattr(opencode.OpenCode, "request",
                        mock.Mock(side_effect=opencode.HostError("host_unavailable", True)))
    rc, out = build(project, host.url)
    assert (rc, out["status"]) == (4, "running") and out["next"]["action"] == "dispatch", out
    [kept] = out["run"]["claim"]["attempts"]
    assert (kept["status"], kept["session"], kept["message"]) == ("pending", attempt["session"], attempt["message"])


@pytest.mark.parametrize("seconds", ["0", "86401"])
def test_a_wait_budget_out_of_range_is_refused_before_anything_is_written(tmp_path, seconds) -> None:
    rc, out = build(tmp_path / "new", "http://127.0.0.1:9", wait=seconds)
    assert (rc, out["code"]) == (2, "invalid_build"), out
    assert not (tmp_path / "new").exists()


# Writers that race.


def test_a_journal_changed_by_another_writer_is_never_overwritten(project, host, monkeypatch) -> None:
    attempt = pending(project, host)
    seen = list(host.requests)
    clock = h.Clock()
    real = run.transition
    rewritten: list[str] = []

    def transition(args: Any, *rest: Any, **kwargs: Any) -> dict[str, Any]:
        result = real(args, *rest, **kwargs)
        if args.operation == "status" and clock.reads and not rewritten:
            rewritten.append(h.rewrite_journal(project, h.JOURNAL, lambda state: None))
            clock.now += BUDGET + 1
        return result

    monkeypatch.setattr(run, "transition", transition)
    rc, out = build(project, host.url, clock=clock)
    assert (rc, out["code"]) == (3, "run_changed") and "project build" in out["error"], out
    assert h.rev(project, h.JOURNAL) == rewritten[0], "the other writer's journal stays"
    assert host.requests == seen and saved(project)["claim"]["attempts"] == [attempt]


def test_a_second_coordinator_is_refused(project, host) -> None:
    pending(project, host)
    journal, seen = h.rev(project, h.JOURNAL), list(host.requests)
    fd = os.open(h.git_dir(project), os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, out = build(project, host.url)
    finally:
        os.close(fd)
    assert (rc, out["code"]) == (4, "coordinator_busy"), out
    assert h.rev(project, h.JOURNAL) == journal and host.requests == seen


def test_racing_builds_deliver_each_wave_once(project, host) -> None:
    results: list[dict[str, Any]] = []
    cli = [h.PY, str(h.LCB), "--repo", str(project), "project", "build", "--server", host.url, "--wait-seconds", "60"]

    def call() -> None:
        proc = subprocess.run(cli, cwd=project.parent, env=h.clean_env(project.parent / "home"), capture_output=True,
                              text=True, timeout=120)
        results.append(json.loads(proc.stdout))

    threads = [threading.Thread(target=call) for _ in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert any(out.get("status") == "accepted" for out in results), results
    assert all(out.get("status") == "accepted" or out.get("code") in
               ("coordinator_busy", "run_changed", "run_exists", "project_busy") for out in results), results
    assert host.options["prompt_posts"] == 2
    assert h.git(project, "rev-list", "--count", "HEAD").stdout.strip() == "3"


@pytest.mark.parametrize("point", ["run-before-publish", "run-after-publish", "opencode-after-submit",
                                   "opencode-before-record-reply"])
def test_a_killed_build_resumes_the_same_attempt(project, host, point) -> None:
    """A real SIGKILL at each step between sending the prompt and saving its answer. The `run-*` points kill the
    save of the answer, before or after the journal ref moves."""
    sent = pending(project, host) if point.startswith("run-") else None
    proc = lcb_raw(project, "project", "build", "--server", host.url, "--wait-seconds", "60",
                     extra_env={"LCB_TEST_HOOKS": "1", "LCB_CRASH_AT": point})
    assert proc.returncode == -signal.SIGKILL, (proc.returncode, proc.stdout[-2000:], proc.stderr[-2000:])
    found = saved(project)
    [attempt] = found["claim"]["attempts"]
    assert attempt["status"] == ("answered" if point == "run-after-publish" else "pending")
    assert found["completed"] == {} and host.options["prompt_posts"] == 1
    if sent:
        assert (attempt["session"], attempt["message"]) == (sent["session"], sent["message"])
    rc, final = build(project, host.url)
    assert rc == 0 and final["status"] == "accepted", final
    [done] = final["run"]["completed"]["persist"]["attempts"]
    assert (done["session"], done["message"]) == (attempt["session"], attempt["message"])
    assert host.options["prompt_posts"] == len(host.sessions) == 2, "one prompt for each wave"
    assert h.git(project, "rev-list", "--count", "HEAD").stdout.strip() == "3"


# What stops or continues a wave.


@pytest.mark.parametrize(("case", "reason", "status", "sessions"), [
    ("owner", "owner_input_required", "waiting_for_input", 2),
    ("budget", "host_budget_exhausted", "partial", 3),
])
def test_the_second_wave_stops_without_touching_the_first(project, host, monkeypatch, case, reason, status,
                                                          sessions) -> None:
    class Cut(BaseException):
        pass

    def cut(point: str) -> None:
        if point == "opencode-after-integration":
            raise Cut

    with monkeypatch.context() as patch:
        patch.setattr(coordinator, "crash_point", cut)
        with pytest.raises(Cut):
            build(project, host.url, "--max-attempts", "2")
    proof = saved(project)["completed"]["persist"]
    if case == "owner":
        host.options["answer"] = '{"status":"needs_input","question":"Which version?"}'
    else:
        host.options["failure"] = True
    rc, out = build(project, host.url, "--max-attempts", "2")
    assert (rc, out["status"], out["reason"]) == (4, status, reason), out
    assert out["run"]["completed"] == {"persist": proof} and out["remaining_tasks"] == ["validate"]
    assert host.options["prompt_posts"] == len(host.sessions) == sessions
    journal = h.rev(project, h.JOURNAL)
    rc, again = build(project, host.url, "--max-attempts", "2")
    assert rc == 4 and again["run"] == out["run"] and h.rev(project, h.JOURNAL) == journal
    assert host.options["prompt_posts"] == sessions, "a stopped build asks nobody again"


def test_an_unsavable_reply_blocks_the_attempt_and_is_not_asked_again(project, host) -> None:
    host.options["answer"] = STORE

    def reply(handler: Any, payload: Any) -> None:
        for item in payload["data"] if isinstance(payload.get("data"), list) else []:
            if item.get("type") == "assistant":
                item["tokens"] = "TOKENS"
        handler.send_response(200)
        handler.end_headers()
        handler.wfile.write(json.dumps(payload).replace('"TOKENS"', '{"input": 1e400}').encode())

    host.server.RequestHandlerClass.reply = reply  # type: ignore[attr-defined]
    rc, out = build(project, host.url)
    assert (rc, out["status"], out["reason"]) == (4, "waiting_for_input", "invalid_opencode_response"), out
    [attempt] = out["run"]["claim"]["attempts"]
    assert attempt["status"] == "blocked" and "holds Infinity" in attempt["error"], attempt
    assert not {"text", "reply_id", "tokens"} & set(attempt), "nothing from the defective reply is saved"
    assert out["run"]["completed"] == {} and saved(project) == out["run"]
    journal = h.rev(project, h.JOURNAL)
    rc, again = build(project, host.url)
    assert rc == 4 and again["reason"] == "invalid_opencode_response"
    assert h.rev(project, h.JOURNAL) == journal and host.options["prompt_posts"] == 1


def test_a_build_starts_only_on_a_branch(project, host) -> None:
    h.git(project, "switch", "-q", "--detach")
    rc, out = build(project, host.url)
    assert (rc, out["code"]) == (3, "project_not_empty"), out
    assert h.rev(project, h.JOURNAL) is None and host.requests == []


@pytest.mark.parametrize(("change", "reason"), [
    ("branch", "branch_changed"), ("commit", "unapproved_delivery"), ("tree", "working_tree_changed"),
    ("index", "index_changed"), ("policy", "policy_changed"), ("scope", "destination_scoped"),
])
def test_a_checkout_that_moved_under_a_pending_wave_stops_the_build(project, host, change, reason) -> None:
    pending(project, host)
    seen = list(host.requests)
    if change == "branch":
        h.git(project, "switch", "-qc", "other")
    elif change == "scope":
        [[*argv]] = json.loads((project / ".lcb-policy.json").read_text(encoding="utf-8"))["verify_commands"]
        rc, out = h.lcb(project, "triage", "--targets", "storage.py", "--verification-cmd", shlex.join(argv))
        assert rc == 0, out
    elif change == "index":
        original = (project / "records.py").read_text(encoding="utf-8")
        h.write(project, "records.py", "staged = 1\n")
        h.git(project, "add", "records.py")
        h.write(project, "records.py", original)
    else:
        name = ".lcb-policy.json" if change == "policy" else "storage.py"
        h.write(project, name, json.dumps(h.policy()) if change == "policy" else "edited = 1\n")
        if change != "tree":
            h.commit_all(project, "someone else")
    rc, out = build(project, host.url)
    assert (rc, out["reason"]) == (4, reason), out
    assert out["run"]["completed"] == {} and host.requests == seen


# Journals that were moved or rewritten, and refused writes.


def test_a_rewritten_server_address_is_refused_without_a_request(project, host) -> None:
    pending(project, host)
    seen = list(host.requests)
    planted = h.rewrite_journal(project, h.JOURNAL,
                                lambda state: state["plan"]["opencode"].update(server="http://192.0.2.1:80"))
    rc, out = build(project, host.url)
    assert (rc, out["code"]) == (3, "build_inputs_changed"), out
    assert h.rev(project, h.JOURNAL) == planted and host.requests == seen


def test_a_changed_brief_is_refused_without_a_request(project, host, tmp_path) -> None:
    pending(project, host)
    journal, seen = h.rev(project, h.JOURNAL), list(host.requests)
    brief = tmp_path / "changed.json"
    brief.write_text(json.dumps({"profile": "records-cli-v1", "storage_format": "json"}), encoding="utf-8")
    for changed in (("--brief", str(brief)), ("--max-attempts", "4")):
        rc, out = build(project, host.url, *changed)
        assert (rc, out["code"]) == (3, "build_inputs_changed"), out
    assert h.rev(project, h.JOURNAL) == journal and host.requests == seen


def test_a_journal_kept_only_in_packed_refs_is_refused(project, host) -> None:
    pending(project, host)
    seen = list(host.requests)
    planted = h.move_to_packed(project, h.JOURNAL)
    rc, out = build(project, host.url)
    assert (rc, out["code"]) == (3, "run_changed") and "does not adopt a packed value" in out["error"], out
    assert h.rev(project, h.JOURNAL) == planted and host.requests == seen


def test_a_replace_ref_cannot_forge_the_journal(project, host) -> None:
    """`refs/replace/` shows another checkpoint to plain git; the build reads the one it wrote."""
    attempt = pending(project, host)
    journal = h.rev(project, h.JOURNAL)
    forged = h.rewrite_journal(project, h.JOURNAL, lambda state: state.update(claim=None, remaining_budget=99))
    h.git(project, "update-ref", h.JOURNAL, journal)
    h.git(project, "replace", journal, forged)
    plain = {k: v for k, v in h.clean_env(project.parent / "home").items() if k != "GIT_NO_REPLACE_OBJECTS"}
    seen = subprocess.run(["git", "-C", str(project), "show", f"{h.JOURNAL}:state.json"], env=plain,
                          capture_output=True, text=True, check=True).stdout
    assert json.loads(seen)["remaining_budget"] == 99, "plain git is fooled"
    rc, out = build(project, host.url)
    assert rc == 0 and out["run"]["remaining_budget"] == 0, out
    [done] = out["run"]["completed"]["persist"]["attempts"]
    assert done["session"] == attempt["session"] and host.options["prompt_posts"] == 2


def test_a_checkpoint_of_the_removed_run_command_is_refused_and_kept(project, host) -> None:
    pending(project, host)

    def review(state: dict[str, Any]) -> None:
        state["plan"]["mode"] = "review"

    planted = h.rewrite_journal(project, h.JOURNAL, review)
    rc, out = build(project, host.url)
    assert rc == 3 and out["code"] in ("build_inputs_changed", "invalid_run_state"), out
    assert h.rev(project, h.JOURNAL) == planted
    rc, out = build(project, host.url, "--id", "another")
    assert rc == 0, out


def test_a_denied_journal_write_names_the_command_to_repeat(project, host) -> None:
    attempt = pending(project, host)
    journal = h.rev(project, h.JOURNAL)
    directory = h.loose_ref(h.git_dir(project), h.JOURNAL).parent
    mode = directory.stat().st_mode
    if os.geteuid() == 0:
        pytest.skip("root ignores directory modes")
    directory.chmod(0o555)
    try:  # a process of its own: lcb names one repository per process in its hints
        rc, out = h.lcb(project, "project", "build", "--server", host.url)
    finally:
        directory.chmod(mode)
    assert (rc, out["code"]) == (3, "journal_denied"), out
    command = f"{h.prefix(project)} project build --id default --server {host.url} --max-attempts 3"
    assert f"Run `{command}` from a host shell, outside the sandbox." in out["error"], out["error"]
    assert h.rev(project, h.JOURNAL) == journal and saved(project)["claim"]["attempts"] == [attempt]
