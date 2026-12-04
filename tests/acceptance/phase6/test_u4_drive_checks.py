"""P6.U4: `run drive` re-checks what it reads back. See docs/specs/phase-6.md.

Loopback networking only: phase 5's fake OpenCode server (`p6_helpers.FakeOpenCode`), no live server or model.
"""

from __future__ import annotations

import base64
import hashlib
import http.client
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import p6_helpers as h
import pytest

from lib import coordinator, opencode
from lib.git_ops import LcbError

PASSWORD = "p6-secret-password"
ANSWER = [h.PY, "-c", "import sys; assert sys.stdin.read() == '73'"]


def _drive(repo: Path, *args: str, clock: h.Clock | None = None) -> tuple[int, dict[str, Any]]:
    """`run drive` with the password set, under a controlled clock (`p6_helpers.drive`): no wall-clock budget."""
    return h.drive(repo, *args, clock=clock, env={"OPENCODE_SERVER_PASSWORD": PASSWORD})


def _review(tmp_path: Path, server: str, **kwargs: Any) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", server, **kwargs)))
    assert rc == 0 and out["event"] == "started", out
    return repo


def _set_server(server: str):
    def change(state: dict[str, Any]) -> None:
        state["plan"]["opencode"]["server"] = server
    return change


# The server address read back from the journal.


@pytest.mark.parametrize("bad", ["http://127.0.0.2:{port}", "http://127.0.0.1:{port}/api",
                                 "http://user@127.0.0.1:{port}", "https://127.0.0.1:{port}",
                                 "http://127.0.0.1:{port}?x=1"])
def test_a_rewritten_server_address_stops_the_drive_before_any_request(tmp_path: Path, bad: str) -> None:
    bind = "127.0.0.2" if "127.0.0.2" in bad else "127.0.0.1"
    with h.FakeOpenCode(bind=bind).running() as host:
        repo = _review(tmp_path, "http://127.0.0.1:9")
        server = bad.format(port=host.port)
        h.rewrite_journal(repo, h.JOURNAL, _set_server(server))
        rc, out = _drive(repo, "--wait-seconds", "5")
        assert rc == 3 and out.get("code") == "run_changed", out
        assert host.requests == [], "no connection, so no Authorization header and no password"
    assert PASSWORD not in json.dumps(out)
    state = json.loads(h.git(repo, "show", f"{h.rev(repo, h.JOURNAL)}:state.json").stdout)
    assert state["plan"]["opencode"]["server"] == server
    assert all(a.get("status") != "blocked" for a in (state["claim"] or {}).get("attempts", [])), \
        "an LcbError, not a HostError that blocks the attempt"


@pytest.mark.parametrize("bad", ["http://127.0.0.2:8080", "http://127.0.0.1:8080/api", "http://user@127.0.0.1:8080",
                                 "https://127.0.0.1:8080", "http://127.0.0.1:8080?x=1", "http://example.com:8080"])
@pytest.mark.parametrize("call", ["ensure", "observe", "submit"])
def test_every_request_checks_the_address_before_the_transport(monkeypatch, bad: str, call: str) -> None:
    """The check is on the common request path: no connection is made and no `Authorization` header is built."""
    connections, encoded = [], []
    def connect(*args: Any, **kwargs: Any) -> None:
        connections.append(args)
        raise AssertionError("the transport was called")

    def encode(*args: Any, **kwargs: Any) -> None:
        encoded.append(args)
        raise AssertionError("an Authorization header was built")

    monkeypatch.setattr(opencode.http.client, "HTTPConnection", connect)
    monkeypatch.setattr(opencode.base64, "b64encode", encode)
    monkeypatch.setenv("OPENCODE_SERVER_PASSWORD", PASSWORD)
    import time

    host = opencode.OpenCode(bad, time.monotonic() + 60)
    attempt = {"session": "ses_x", "message": "msg_x", "prompt": "p"}
    with pytest.raises(LcbError) as exc:
        if call == "ensure":
            host.ensure(Path("/nonexistent"), attempt)
        elif call == "observe":
            host.observe(attempt)
        else:
            host.submit(attempt)
    assert exc.value.code == "run_changed" and exc.value.exit_code == 3, exc.value
    assert connections == [] and encoded == [], "no transport call, no credentials"


def test_a_saved_attempt_is_revalidated_after_a_restart(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["pending"] = True
        repo = _review(tmp_path, host.url)
        rc, out = _drive(repo, "--wait-seconds", "2")
        assert rc == 4 and out["reason"] == "wait_timeout", out
        attempt = out["run"]["claim"]["attempts"][0]
        seen = len(host.requests)
        assert seen and all(auth == "Basic " + base64.b64encode(f"opencode:{PASSWORD}".encode()).decode()
                            for _m, _p, auth in host.requests)

        h.rewrite_journal(repo, h.JOURNAL, _set_server(f"http://user@127.0.0.1:{host.port}"))
        rc, out = _drive(repo, "--wait-seconds", "5")
        assert rc == 3 and out.get("code") == "run_changed", out
        assert len(host.requests) == seen, "the pending attempt is not dispatched to the rewritten address"
    state = json.loads(h.git(repo, "show", f"{h.rev(repo, h.JOURNAL)}:state.json").stdout)
    assert state["claim"]["attempts"] == [attempt], "the attempt stays as it was"


def test_a_valid_server_still_recovers_a_pending_attempt_with_the_same_ids(tmp_path: Path) -> None:
    """The `/api/session` calls and message ids are unchanged (phase 5 keeps the lost-ack and redelivery cases)."""
    with h.FakeOpenCode().running() as host:
        host.options["pending"] = True
        repo = _review(tmp_path, host.url)
        rc, out = _drive(repo, "--wait-seconds", "2")
        assert rc == 4, out
        attempt = out["run"]["claim"]["attempts"][0]
        host.options["pending"] = False
        rc, out = _drive(repo)
        assert rc == 0 and out["status"] == "accepted", out
    proof = out["run"]["completed"]["only"]["attempts"]
    assert [(a["session"], a["message"]) for a in proof] == [(attempt["session"], attempt["message"])]
    assert host.options["prompt_posts"] == 1
    assert {path for _m, path, _a in host.requests if _m == "POST"} == {
        "/api/session", f"/api/session/{attempt['session']}/prompt"}


# `verify --reply-stdin`.


def _verify_repo(tmp_path: Path) -> tuple[Path, Path, list[str]]:
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    marker = tmp_path / "verifier-ran"
    verifier = [h.PY, "-c", f"import sys, pathlib; pathlib.Path({str(marker)!r}).touch(); "
                            "assert sys.stdin.buffer.read() == b'73\\r\\n'"]
    return repo, marker, verifier


def _verify(repo: Path, verifier: list[str], reply: bytes) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), "verify", "--reply-stdin", "--", *verifier],
                          cwd=repo, env=h.clean_env(repo.parent / "home"), input=reply, capture_output=True,
                          timeout=120, check=False)


@pytest.mark.parametrize("reply", [b"\xff\xfe73", b"73\xc3", b"\xed\xa0\x80"], ids=["bom", "truncated", "surrogate"])
def test_verify_refuses_a_reply_that_is_not_utf8_before_the_verifier_runs(tmp_path: Path, reply: bytes) -> None:
    repo, marker, verifier = _verify_repo(tmp_path)
    proc = _verify(repo, verifier, reply)
    assert proc.returncode == 2, (proc.stdout, proc.stderr)
    out = json.loads(proc.stdout)
    assert out["code"] == "invalid_reply", out
    assert b"Traceback" not in proc.stderr, proc.stderr
    assert not marker.exists(), "the verifier did not run"
    assert not (repo / ".lcb" / "verify_receipt.json").exists()


def test_verify_passes_valid_utf8_with_crlf_unchanged(tmp_path: Path) -> None:
    repo, marker, verifier = _verify_repo(tmp_path)
    proc = _verify(repo, verifier, b"73\r\n")
    assert proc.returncode == 0, (proc.stdout, proc.stderr)
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert receipt["passed"] is True and receipt["stdin_sha256"] == hashlib.sha256(b"73\r\n").hexdigest()
    assert marker.exists()


def test_a_well_formed_reply_that_fails_its_verifier_stays_reply_rejected(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = "74"
        repo = _review(tmp_path, host.url)
        rc, out = _drive(repo, "--wait-seconds", "20")
    assert rc == 4 and out["reason"] == "reply_rejected", out
    last = out["run"]["claim"]["attempts"][-1]
    assert last["status"] == "rejected" and last["text"] == "74", last


# The coordinator's reading of `lcb verify`'s output.


class _Sys:
    """`sys` for `coordinator` only, with `executable` pointing at a stand-in for the `lcb verify` subprocess."""

    def __init__(self, executable: Path) -> None:
        self.executable = str(executable)

    def __getattr__(self, name: str) -> Any:
        return getattr(sys, name)


def _drive_with_verifier(tmp_path: Path, monkeypatch, capsys,
                         script: str) -> tuple[int, dict[str, Any], h.FakeOpenCode]:
    fake = tmp_path / "fake-verify"
    fake.write_text("#!/bin/sh\ncat >/dev/null\n" + script, encoding="utf-8")
    fake.chmod(0o755)
    host = h.FakeOpenCode()
    with host.running():
        repo = _review(tmp_path, host.url)
        monkeypatch.setattr(coordinator, "sys", _Sys(fake))
        code, out = _drive(repo, "--wait-seconds", "20")
    return code, out, host


@pytest.mark.parametrize("exit_code", [0, 1])
@pytest.mark.parametrize("stdout", ["not json", "", "[1, 2]", '"passed"', "null"],
                         ids=["malformed", "empty", "array", "string", "null"])
def test_verify_output_that_is_not_a_json_object_blocks_the_attempt(tmp_path, monkeypatch, capsys, stdout,
                                                                    exit_code) -> None:
    script = (f"printf %s {json.dumps(stdout)}\n" if stdout else "") + f"exit {exit_code}\n"
    code, out, host = _drive_with_verifier(tmp_path, monkeypatch, capsys, script)
    assert code == 4 and out["status"] == "waiting_for_input" and out["reason"] == "verification_blocked", out
    attempt = out["run"]["claim"]["attempts"][-1]
    sid = attempt["session"]
    assert attempt["status"] == "blocked" and attempt["reason"] == "verification_blocked", attempt
    assert attempt["text"] == "73" and attempt["reply_id"] == f"msg_answer_{sid}", "the saved reply is kept"
    assert host.options["prompt_posts"] == 1


def test_a_verifier_killed_by_a_signal_stays_verifier_interrupted(tmp_path, monkeypatch, capsys) -> None:
    code, out, _host = _drive_with_verifier(tmp_path, monkeypatch, capsys, "kill -9 $$\n")
    assert code == 4 and out["code"] == "verifier_interrupted", out


# Transport timeouts.


def test_a_transport_timeout_is_retried_within_the_budget_as_wait_timeout(tmp_path, monkeypatch) -> None:
    clock = h.Clock()
    calls: list[float] = []

    def timed_out(self: http.client.HTTPConnection, *args: Any, **kwargs: Any) -> None:
        calls.append(clock.now)
        clock.now += 1.0  # the socket waited one second for an answer that never came
        raise TimeoutError("timed out")

    host = h.FakeOpenCode()
    with host.running():
        repo = _review(tmp_path, host.url)
        with monkeypatch.context() as patched:
            patched.setattr(http.client.HTTPConnection, "request", timed_out)
            code, out = _drive(repo, "--wait-seconds", "10", clock=clock)
        assert code == 4 and out["status"] == "running" and out["reason"] == "wait_timeout", out
        assert len(calls) >= 3 and calls == sorted(calls), "a timeout is transient: retried while the budget lasts"
        assert calls[-1] < 1010.0, "and only within the budget"
        attempt = out["run"]["claim"]["attempts"][0]
        assert attempt["status"] == "pending" and attempt["last_wait"] == "wait_timeout", attempt
        rc, status = h.lcb(repo, "run", "status")
        assert status["run"]["claim"]["attempts"] == [attempt], "the same pending session and message"
        assert host.requests == []

        rc, final = _drive(repo, "--wait-seconds", "30")
    assert rc == 0 and final["status"] == "accepted", final
    done = final["run"]["completed"]["only"]["attempts"]
    assert [(a["session"], a["message"]) for a in done] == [(attempt["session"], attempt["message"])]
    assert host.options["prompt_posts"] == 1


def test_a_listener_that_never_answers_times_out_as_wait_timeout(tmp_path: Path) -> None:
    """A real socket timeout: the fake server holds every GET. Under the controlled clock the drive starts with its
    whole budget left whatever the load, so its own GET reaches the listener; the socket gives up after the
    remaining budget in real seconds (one, then half a second)."""
    host = h.FakeOpenCode()
    with host.running():
        host.options["pending"] = True
        repo = _review(tmp_path, host.url)
        code, out = _drive(repo, "--wait-seconds", "3")
        assert code == 4 and out["reason"] == "wait_timeout", out
        attempt = out["run"]["claim"]["attempts"][0]
        assert attempt["status"] == "pending", attempt

        host.stall.set()
        code, out = _drive(repo, "--wait-seconds", "1")
        assert host.stalled.is_set(), "this drive's own request reached the listener and timed out there"
        assert code == 4 and out["status"] == "running" and out["reason"] == "wait_timeout", out
        assert out["run"]["claim"]["attempts"] == [{**attempt, "last_wait": "wait_timeout"}], out
        host.options["pending"] = False
        host.release()
        code, out = _drive(repo, "--wait-seconds", "30")
    assert code == 0 and out["status"] == "accepted", out
    done = out["run"]["completed"]["only"]["attempts"]
    assert [(a["session"], a["message"]) for a in done] == [(attempt["session"], attempt["message"])]
    assert host.options["prompt_posts"] == 1
