"""TD-13 (docs/FOLLOWUPS.md, the bba4943 debt): OpenCode reply metadata the run journal could never save is
refused where the reply is read (`opencode.observe`, P7.U4's path), as `invalid_opencode_response` with a blocked
attempt, instead of surfacing as `unsavable_run_state` at every later save. The limits are the checkpoint's own
(`schema_check.load_json`): finite doubles, signed 64-bit integers, UTF-8 text, and nesting counted from the
reply's deepest published position (the journal wraps each reply field in its containers; the completed record
is the deepest), not in isolation. Loopback networking only: phase 6's fake OpenCode server."""

from __future__ import annotations

import json
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "acceptance" / "phase6"))

import p6_helpers as h  # noqa: E402

from lib import opencode, schema_check  # noqa: E402

REASON = "invalid_opencode_response"
ATTEMPT = {"session": "ses_1", "message": "msg_1", "prompt": "Reply 73."}


def _host(messages: str) -> opencode.OpenCode:
    """`observe()` against a small fake API: `messages` is the JSON body of `GET .../message`, parsed exactly as
    `request` parses an HTTP body (`json.loads`), so a number such as `1e400` is the float the reply carries."""
    found = opencode.OpenCode("http://127.0.0.1:9", time.monotonic() + 60)

    def request(method: str, path: str, body: Any = None) -> Any:
        if "type=user" in path:
            users = json.dumps({"data": [{"id": ATTEMPT["message"], "text": ATTEMPT["prompt"]}]})
            return json.loads(users)["data"]
        return json.loads(messages)["data"]

    found.request = request  # type: ignore[method-assign]
    return found


def _answered_body(tokens: str) -> str:
    """A finished turn whose assistant reply carries `tokens` exactly as the provider sent it (raw JSON text)."""
    return json.dumps({"data": [
        {"type": "idle", "outcome": "succeeded"},
        {"type": "assistant", "id": "msg_2", "model": dict(opencode.MODEL), "finish": "stop",
         "content": [{"type": "text", "text": "73"}], "tokens": "TOKENS"},
    ]}).replace('"TOKENS"', tokens)


def _refusal(problem: str) -> str:
    return (f"The OpenCode reply {problem}, so the run journal cannot save it; lcb neither saves nor verifies it.")


def _reply_tokens(host: h.FakeOpenCode, tokens: str) -> None:
    """Make the fake server's assistant message carry `"tokens": <tokens>`, the JSON text as given."""
    def reply(self: Any, payload: Any) -> None:
        for item in payload["data"] if isinstance(payload.get("data"), list) else []:
            if item.get("type") == "assistant":
                item["tokens"] = "TOKENS"
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload).replace('"TOKENS"', tokens).encode())

    host.server.RequestHandlerClass.reply = reply  # type: ignore[attr-defined]


# The reply against the run journal's own contract.


def test_an_ordinary_reply_fits_the_run_contract_and_is_returned_unchanged() -> None:
    """Valid provider metadata (in-range numbers, bounded nesting, UTF-8 text) is preserved exactly, and the
    observation survives the reader every checkpoint goes through."""
    tokens = {"input": 1, "output": 2, "low": -(2**63), "high": 2**63 - 1, "note": "café ☕",
              "meta": ["a", {"b": 1.5}]}
    status, data = _host(_answered_body(json.dumps(tokens))).observe(ATTEMPT)
    assert (status, data["text"], data["reply_id"]) == ("answered", "73", "msg_2")
    assert data["tokens"] == tokens, "the metadata is saved as the provider sent it"
    assert schema_check.load_json(json.dumps(data, ensure_ascii=False).encode("utf-8")) == data


@pytest.mark.parametrize(("tokens", "problem"), [
    ('{"input": 1e400}', "holds Infinity, which is not JSON"),
    ('{"input": NaN}', "holds NaN, which is not JSON"),
    ('{"input": 9223372036854775808}', "holds an integer outside the signed 64-bit range"),
    ('{"meta": ' + "[" * 63 + '"leaf"' + "]" * 63 + "}", "nests arrays and objects more than 64 deep"),
], ids=["beyond-a-double", "not-a-number", "beyond-int64", "too-deep-in-itself"])
def test_a_reply_the_journal_could_never_save_is_refused_where_it_is_read(tokens: str, problem: str) -> None:
    host = _host(_answered_body(tokens))
    with pytest.raises(opencode.HostError) as exc:
        host.observe(ATTEMPT)
    assert exc.value.transient is False and str(exc.value) == REASON, exc.value
    assert exc.value.error == _refusal(problem), exc.value.error


# Nesting against the reply's published positions: the journal wraps each reply field in its containers (root,
# `claim`/`completed`, the task, `attempts`, the attempt), so the completed record is the deepest position.
@pytest.mark.parametrize("levels", [57, 58], ids=["63-at-the-deepest-position", "64-at-the-deepest-position"])
def test_a_reply_that_fits_the_deepest_journal_position_is_kept(levels: int) -> None:
    """`tokens` nested 57 or 58 levels sit at 63 and 64 in the completed record; both are legal and the reply is
    returned unchanged, so the exact boundary (both int64 ends inside) survives."""
    sent = {"meta": _nested(levels), "low": -(2**63), "high": 2**63 - 1}
    status, data = _host(_answered_body(json.dumps(sent))).observe(ATTEMPT)
    assert status == "answered" and data["tokens"] == sent, data


@pytest.mark.parametrize(("levels", "position"), [(59, "completed"), (60, "active")],
                         ids=["65-once-completed", "65-already-in-the-claim"])
def test_a_reply_too_deep_for_its_deepest_position_is_refused_where_it_is_read(levels: int, position: str) -> None:
    """`tokens` nested 59 levels fit the active claim (64) but need 65 once completed; 60 does not even fit the
    claim. Both are refused at observation with the depth problem, before anything is saved or verified."""
    sent = {"meta": _nested(levels)}
    with pytest.raises(opencode.HostError) as exc:
        _host(_answered_body(json.dumps(sent))).observe(ATTEMPT)
    assert str(exc.value) == REASON and exc.value.error == _refusal(schema_check.DEPTH_ERROR), exc.value.error


def _nested(levels: int) -> Any:
    value: Any = "leaf"
    for _ in range(levels):
        value = [value]
    return value


def test_a_reply_whose_encoding_itself_recurses_too_deeply_is_refused_uniformly() -> None:
    """A reply nested far beyond the journal's 64-level bound is refused with the same typed error on every
    interpreter. The wire text is literal nested arrays around a leaf (built by repetition, not by the stdlib
    encoder), deep enough that no checkpoint could hold it yet shallow enough for any interpreter's own decoder,
    so the refusal comes from the product's portable depth bound, independent of interpreter recursion budgets."""
    deep = "[" * 500 + '"leaf"' + "]" * 500
    with pytest.raises(opencode.HostError) as exc:
        _host(_answered_body(deep)).observe(ATTEMPT)
    assert str(exc.value) == REASON, exc.value
    assert exc.value.error == _refusal(schema_check.DEPTH_ERROR), exc.value.error


def test_a_reply_too_deep_for_the_http_reader_itself_is_refused_the_same_way(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`request` decodes the raw HTTP body with `json.load` before `observe` ever runs, and a reply deep enough
    to exhaust this interpreter's own decoder there must meet the same typed portable refusal as the observer's
    encoder depth refusal, not an escaping `RecursionError`. The failure is injected at the decoder on an
    ordinary mock HTTP response, so no stress payload is built and every interpreter exercises the handler."""
    host = opencode.OpenCode("http://127.0.0.1:9", time.monotonic() + 60)
    response = types.SimpleNamespace(status=200, read=lambda: b'{"data": []}')

    def load(stream: Any) -> Any:
        raise RecursionError  # simulates the decoder recursing out on the wire body

    monkeypatch.setattr(opencode.http.client, "HTTPConnection", lambda *a, **k: _FakeConnection(response))
    monkeypatch.setattr(opencode.json, "load", load)
    with pytest.raises(opencode.HostError) as exc:
        host.request("GET", "/ses_1/message")
    assert exc.value.transient is False and str(exc.value) == REASON, exc.value
    assert exc.value.error == _refusal(schema_check.DEPTH_ERROR), exc.value.error


class _FakeConnection:
    """The smallest stand-in for the real connection: one response that `request` can read."""

    def __init__(self, response: Any) -> None:
        self._response = response

    def request(self, method: str, path: str, body: Any = None, headers: Any = None) -> None:
        pass

    def getresponse(self) -> Any:
        return self._response

    def close(self) -> None:
        pass


def test_the_observer_encoder_depth_refusal_is_injected_not_left_to_the_interpreter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The observer's own `json.dumps` of the reply data can exhaust this interpreter's encoder recursion;
    injected on the observer's own encoder only (the fake reader's `json.dumps` stays real) so the handler is
    verified on every interpreter regardless of whether its stdlib encoder actually recurses at some depth."""
    host = _host(_answered_body('{"input": 1}'))
    real_request = host.request

    def observing_request(method: str, path: str, body: Any = None) -> Any:
        return real_request(method, path, body)

    host.request = observing_request  # type: ignore[method-assign]
    original = opencode.json.dumps

    def dumps_once(value: Any, **kwargs: Any) -> str:
        # Only the observer's validation encode fails; the fixture's own encoding stays real.
        if isinstance(value, dict) and set(value) == {"text", "reply_id", "tokens"}:
            raise RecursionError
        return original(value, **kwargs)

    monkeypatch.setattr(opencode.json, "dumps", dumps_once)
    with pytest.raises(opencode.HostError) as exc:
        host.observe(ATTEMPT)
    assert str(exc.value) == REASON and exc.value.transient is False, exc.value
    assert exc.value.error == _refusal(schema_check.DEPTH_ERROR), exc.value.error


def test_a_failed_turn_with_unsavable_error_metadata_is_refused_too() -> None:
    body = json.dumps({"data": [{"type": "idle", "outcome": "failed", "error": "ERROR"}]})
    host = _host(body.replace('"ERROR"', '{"detail": 1e400}'))
    with pytest.raises(opencode.HostError) as exc:
        host.observe(ATTEMPT)
    assert str(exc.value) == REASON and exc.value.error == _refusal("holds Infinity, which is not JSON")


# The drive (the debt: an unsavable reply stopped every `run drive` at its save, publishing nothing).


def test_a_drive_blocks_the_attempt_on_an_unsavable_reply_and_does_not_re_ask(tmp_path: Path) -> None:
    host = h.FakeOpenCode()
    _reply_tokens(host, '{"input": 1e400}')
    with host.running():
        marker = tmp_path / "verifier-ran"
        verify = [h.PY, "-c", f"import pathlib, sys; pathlib.Path({str(marker)!r}).touch(); "
                              "assert sys.stdin.read() == '73'"]
        repo = h.make_repo(tmp_path, with_policy=h.review_policy())
        rc, out = h.lcb(repo, "run", "start", "--plan",
                        str(h.review_plan(tmp_path / "review.json", host.url, verify=verify)))
        assert rc == 0 and out["event"] == "started", out
        rc, out = h.drive(repo, "--wait-seconds", "20")
        assert rc == 4, out
        assert out["ok"] is False and out["status"] == "waiting_for_input" and out["reason"] == REASON, out
        assert out["next"] == {"action": "stop", "reason": REASON, "task": "only"}, out
        attempt = out["run"]["claim"]["attempts"][-1]
        assert attempt["status"] == "blocked" and attempt["reason"] == REASON, attempt
        assert attempt["error"] == _refusal("holds Infinity, which is not JSON"), attempt
        assert "text" not in attempt and "reply_id" not in attempt and "tokens" not in attempt, \
            "nothing from the defective reply is saved"
        assert out["run"]["stop_reason"] == REASON
        assert not marker.exists(), "the verifier did not run"
        assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == out["run"]["base_sha"], \
            "nothing is integrated"
        journal = h.rev(repo, h.JOURNAL)
        state = json.loads(h.git(repo, "show", f"{journal}:state.json").stdout)
        assert state == out["run"], "the journal holds exactly what the drive printed"

        rc, again = h.drive(repo, "--wait-seconds", "5")
        assert rc == 4 and again["reason"] == REASON and again["next"]["action"] == "stop", again
        assert h.rev(repo, h.JOURNAL) == journal, "a stopped run is not written again"
        assert host.options["prompt_posts"] == 1, "no second prompt"
    assert not marker.exists()
