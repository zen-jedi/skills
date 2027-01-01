"""P6.U4: lcb checks the server address and the reply bytes it reads back. See docs/specs/phase-6.md."""

from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path
from typing import Any

import p6_helpers as h
import pytest

from lib import opencode
from lib.git_ops import LcbError

PASSWORD = "p6-secret-password"
ANSWER = [h.PY, "-c", "import sys; assert sys.stdin.read() == '73'"]


# The server address read back from the journal.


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
