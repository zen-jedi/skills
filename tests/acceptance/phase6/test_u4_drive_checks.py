"""P6.U4: lcb checks the server address it reads back from the journal. See docs/specs/phase-6.md."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import p6_helpers  # noqa: F401  (puts scripts/ on sys.path)
import pytest

from lib import opencode
from lib.git_ops import LcbError

PASSWORD = "p6-secret-password"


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
