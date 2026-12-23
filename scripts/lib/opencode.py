"""OpenCode 2.4 session API. Each attempt owns one immutable prompt in one session."""

from __future__ import annotations

import base64
import http.client
import json
import os
import time
from pathlib import Path
from urllib.parse import urlsplit

from . import schema_check
from .git_ops import EXIT_POLICY_FAIL, LcbError
from .git_ops import crash_point as _default_crash_point

MODEL = {"id": "glm-5.3", "providerID": "vllm"}
WORKER = "opencode/vllm/glm-5.3"


def valid_server(value):
    if not isinstance(value, str):
        return False
    try:
        url = urlsplit(value)
        return (
            url.scheme == "http"
            and url.hostname in ("127.0.0.1", "::1", "localhost")
            and bool(url.port)
            and not (url.username or url.password or url.query or url.fragment or url.path)
        )
    except ValueError:
        return False


class HostError(Exception):
    def __init__(self, reason, transient=False, *, error=None):
        super().__init__(reason)
        self.transient = transient
        self.error = error


def _depth_refusal() -> str:
    """The portable explanation for a reply no checkpoint could save, shared by the reader's decoder and the
    observer's encoder so a too-deep reply is refused the same typed way at either boundary."""
    return (f"The OpenCode reply {schema_check.DEPTH_ERROR}, so the run journal cannot save it; "
            "lcb neither saves nor verifies it.")


class OpenCode:
    def __init__(self, server, deadline):
        self.server = server
        self.deadline = deadline

    def request(self, method, path, body=None):
        if not valid_server(self.server):
            raise LcbError("Invalid OpenCode server in the run journal.", EXIT_POLICY_FAIL, code="run_changed")
        url = urlsplit(self.server)
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise HostError("wait_timeout", transient=True)
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=min(20, remaining))
        headers = {"Content-Type": "application/json"}
        password = os.environ.get("OPENCODE_SERVER_PASSWORD")
        if password:
            auth = os.environ.get("OPENCODE_SERVER_USERNAME", "opencode") + ":" + password
            headers["Authorization"] = "Basic " + base64.b64encode(auth.encode()).decode()
        try:
            conn.request(method, "/api/session" + path, None if body is None else json.dumps(body), headers)
            response = conn.getresponse()
            if response.status != 200:
                raise HostError(
                    f"opencode_http_{response.status}", response.status in (408, 429) or response.status >= 500
                )
            return json.load(response)["data"]
        except TimeoutError as exc:
            raise HostError("wait_timeout", transient=True) from exc
        except (OSError, http.client.HTTPException) as exc:
            raise HostError(type(exc).__name__, transient=True) from exc
        except (ValueError, TypeError, KeyError) as exc:
            raise HostError("invalid_opencode_response") from exc
        except RecursionError as exc:
            # A reply too deep for this interpreter's own decoder is the same depth problem the observer
            # refuses when encoding it, so it gets the same portable typed refusal, not an escaping crash.
            raise HostError("invalid_opencode_response", error=_depth_refusal()) from exc
        finally:
            conn.close()

    def ensure(self, root: Path, attempt):
        sid = attempt["session"]
        spec = {
            "id": sid,
            "agent": "plan",
            "model": MODEL,
            "location": {"directory": str(root)},
            "permissions": [
                {"action": "*", "resource": "*", "effect": "deny"},
                *({"action": tool, "resource": "*", "effect": "allow"} for tool in ("read", "glob", "grep")),
            ],
        }
        if attempt.get("packet_only"):
            spec["permissions"] = [{"action": "*", "resource": "*", "effect": "deny"}]
            if attempt.get("packet_variant"):
                spec["model"] = {**MODEL, "variant": attempt["packet_variant"]}
        info = self.request("POST", "", spec)
        if (
            info.get("id") != sid
            or info.get("location") != spec["location"]
            or info.get("agent") != "plan"
            or info.get("permissions") != spec["permissions"]
            or not self.right_model(info, attempt)
        ):
            raise HostError("opencode_session_mismatch")

    @staticmethod
    def right_model(message, attempt):
        model = message.get("model") or {}
        expected = {**MODEL, "variant": attempt["packet_variant"]} if attempt.get("packet_variant") else MODEL
        return all(model.get(k) == v for k, v in expected.items())

    def submit(self, attempt):
        msg = {"id": attempt["message"], "text": attempt["prompt"]}
        ack = self.request("POST", "/" + attempt["session"] + "/prompt", msg)
        if ack.get("id") != msg["id"] or ack.get("sessionID") != attempt["session"]:
            raise HostError("opencode_ack_mismatch")

    def observe(self, attempt):
        # Inspect newest first. A dedicated session has a single user turn. With many
        # tool steps verify its original input separately from the terminal messages.
        sid = "/" + attempt["session"]
        messages = self.request("GET", sid + "/message?order=desc&limit=100")
        users = self.request("GET", sid + "/message?type=user&limit=2")
        if not users:
            return "unsent", {}
        if len(users) != 1 or (users[0]["id"], users[0]["text"]) != (attempt["message"], attempt["prompt"]):
            raise HostError("opencode_turn_mismatch")
        if not messages or messages[0]["type"] != "idle":
            return "running", {}
        terminal = messages[0]
        if terminal["outcome"] != "succeeded":
            status = "failed"
            data = {"reason": terminal["outcome"], "error": terminal.get("error")}
        else:
            reply = next((m for m in messages if m["type"] == "assistant"), None)
            if not reply or not self.right_model(reply, attempt) or reply.get("finish") != "stop" or reply.get("error"):
                raise HostError("opencode_incomplete_reply")
            text = "".join(p["text"] for p in reply["content"] if p["type"] == "text")
            if not text.strip():
                raise HostError("opencode_empty_reply")
            status = "answered"
            data = {"text": text, "reply_id": reply["id"], "tokens": reply.get("tokens")}
        # Validate the journal fields together, including strings nested in tokens or an error: the reply
        # must be UTF-8 text and fit the portable limits of every checkpoint (`schema_check.load_json`, the
        # reader `run._save` reads its own bytes back through), or no journal could ever hold it. The journal
        # wraps the reply's fields in containers, so the reply's own depth is not the checkpoint's: they are
        # decoded once with `initial_depth` at the deepest position lcb publishes them at (`JOURNAL_WRAP_DEPTH`,
        # the completed attempt), which refuses exactly what no checkpoint could hold.
        try:
            encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        except RecursionError as exc:
            raise HostError("invalid_opencode_response", error=_depth_refusal()) from exc
        except UnicodeEncodeError as exc:
            point = ord(exc.object[exc.start])
            detail = (f"The OpenCode reply contains a lone surrogate (U+{point:04X}), so it is not UTF-8 text; "
                      "lcb neither saves nor verifies it.")
            raise HostError("invalid_opencode_response", error=detail) from exc
        try:
            schema_check.load_json(encoded, initial_depth=schema_check.JOURNAL_WRAP_DEPTH)
        except ValueError as exc:
            detail = (f"The OpenCode reply {exc}, so the run journal cannot save it; "
                      "lcb neither saves nor verifies it.")
            raise HostError("invalid_opencode_response", error=detail) from exc
        return status, data


def receive(server, root, attempt, deadline, *, clock=time, crash_point=_default_crash_point):
    """Observe one session, submitting its immutable prompt at most once."""
    host = OpenCode(server, deadline)
    last_error = "wait_timeout"
    ensured = False
    submitted = False
    while clock.monotonic() < deadline:
        try:
            if not ensured:
                host.ensure(root, attempt)
                ensured = True
            observed, data = host.observe(attempt)
            if observed == "unsent" and not submitted:
                host.submit(attempt)
                submitted = True
                crash_point("opencode-after-submit")
            if observed == "answered":
                crash_point("opencode-before-record-reply")
                try:
                    response = json.loads(data["text"])
                except ValueError:
                    response = None
                if isinstance(response, dict) and response.get("status") == "needs_input" and response.get("question"):
                    return "needs_input", {**data, "reason": "owner_input_required"}
            if observed not in ("unsent", "running"):
                return observed, data
            last_error = "wait_timeout"
        except HostError as exc:
            if not exc.transient:
                raise
            last_error = str(exc)
        clock.sleep(min(0.5, max(0, deadline - clock.monotonic())))
    return "pending", {"reason": last_error}
