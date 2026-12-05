"""P7.U4: text that is not valid Unicode gives one JSON object with a code, never an internal error, a missing
answer or a silently changed reply. See docs/specs/phase-7.md.

Loopback networking only: phase 6's fake OpenCode server (`p6_helpers.FakeOpenCode`), no live server or model.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase6"))

import p6_helpers as h  # noqa: E402

REASON = "invalid_opencode_response"


def _error(point: str) -> str:
    return (f"The OpenCode reply contains a lone surrogate ({point}), so it is not UTF-8 text; lcb neither saves "
            "nor verifies it.")


def one_object(stdout: bytes) -> dict[str, Any]:
    """stdout is exactly one JSON object on one line, strict UTF-8."""
    text = stdout.decode("utf-8")
    lines = text.splitlines()
    assert len(lines) == 1, text
    value = json.loads(lines[0])
    assert isinstance(value, dict), value
    return value


def lcb_raw(repo: Path, *args: str) -> tuple[int, dict[str, Any], bytes]:
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), *args], cwd=repo,
                          env=h.clean_env(repo.parent / "home"), capture_output=True, timeout=300, check=False)
    assert b"Traceback" not in proc.stderr, proc.stderr.decode("utf-8", "replace")
    return proc.returncode, one_object(proc.stdout), proc.stderr


def _review(tmp_path: Path, server: str) -> tuple[Path, Path]:
    """A one-task review whose verifier records that it ran and accepts only `73`."""
    marker = tmp_path / "verifier-ran"
    verify = [h.PY, "-c", f"import pathlib, sys; pathlib.Path({str(marker)!r}).touch(); "
                          "assert sys.stdin.read() == '73'"]
    repo = h.make_repo(tmp_path, with_policy=h.review_policy())
    rc, out = h.lcb(repo, "run", "start", "--plan", str(h.review_plan(tmp_path / "review.json", server,
                                                                       verify=verify)))
    assert rc == 0 and out["event"] == "started", out
    return repo, marker


def _journal(repo: Path) -> dict[str, Any]:
    return json.loads(h.git(repo, "show", f"{h.rev(repo, h.JOURNAL)}:state.json").stdout)


def _raw_bytes(host: h.FakeOpenCode) -> None:
    """Make the fake server write strings as UTF-8 bytes (`ensure_ascii=False`), lone surrogates as ED A0 80 etc.:
    the second way a lone surrogate reaches `json.load`, which decodes bytes with `surrogatepass`."""
    def reply(self: Any, payload: Any) -> None:
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(payload, ensure_ascii=False).encode("utf-8", "surrogatepass"))

    host.server.RequestHandlerClass.reply = reply  # type: ignore[attr-defined]


def _assert_blocked(repo: Path, marker: Path, out: dict[str, Any], point: str) -> dict[str, Any]:
    assert out["ok"] is False and out["status"] == "waiting_for_input" and out["reason"] == REASON, out
    assert out["next"] == {"action": "stop", "reason": REASON, "task": "only"}, out
    attempt = out["run"]["claim"]["attempts"][-1]
    assert attempt["status"] == "blocked" and attempt["reason"] == REASON, attempt
    assert attempt["error"] == _error(point), attempt
    assert "text" not in attempt and "reply_id" not in attempt and "tokens" not in attempt, \
        "nothing from the defective reply is saved"
    assert out["run"]["stop_reason"] == REASON
    assert not marker.exists(), "the verifier did not run"
    assert not (repo / ".lcb" / "verify_receipt.json").exists(), "no receipt"
    assert out["run"]["completed"] == {} and out["run"]["integrated_sha"] == out["run"]["base_sha"], \
        "nothing is integrated"
    assert _journal(repo) == out["run"], "the journal holds exactly what the drive printed"
    return attempt


# The OpenCode reply.


@pytest.mark.parametrize(("answer", "point"), [("7\ud8003", "U+D800"), ("73\udfff", "U+DFFF"),
                                                ("73 \ud83d", "U+D83D"), ("\udc0073", "U+DC00")],
                         ids=["high", "low", "truncated-pair", "leading"])
def test_a_reply_with_an_escaped_lone_surrogate_blocks_the_attempt(tmp_path: Path, answer: str, point: str) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = answer
        repo, marker = _review(tmp_path, host.url)
        code, out = h.drive(repo, "--wait-seconds", "20")
        assert code == 4, out
        _assert_blocked(repo, marker, out, point)
        assert host.options["prompt_posts"] == 1


def test_a_reply_with_lone_surrogate_bytes_blocks_the_attempt(tmp_path: Path) -> None:
    host = h.FakeOpenCode()
    _raw_bytes(host)
    with host.running():
        host.options["answer"] = "7\ud8003"
        repo, marker = _review(tmp_path, host.url)
        code, out = h.drive(repo, "--wait-seconds", "20")
        assert code == 4, out
        _assert_blocked(repo, marker, out, "U+D800")


def test_a_needs_input_reply_with_a_lone_surrogate_is_blocked_not_a_question(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = json.dumps({"status": "needs_input", "question": "Which \ud800?"},
                                            ensure_ascii=False)
        repo, marker = _review(tmp_path, host.url)
        code, out = h.drive(repo, "--wait-seconds", "20")
        assert code == 4, out
        _assert_blocked(repo, marker, out, "U+D800")


def test_the_blocked_run_reads_back_as_one_json_object_and_stays_stopped(tmp_path: Path) -> None:
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = "7\ud8003"
        repo, marker = _review(tmp_path, host.url)
        code, first = h.drive(repo, "--wait-seconds", "20")
        assert code == 4, first
        journal = h.rev(repo, h.JOURNAL)

        rc, status, _err = lcb_raw(repo, "run", "status")
        assert rc == 4 and status["reason"] == REASON and status["status"] == "waiting_for_input", status
        assert status["run"] == first["run"], status

        rc, again, _err = lcb_raw(repo, "run", "drive", "--id", "default", "--wait-seconds", "5")
        assert rc == 4 and again["reason"] == REASON and again["next"]["action"] == "stop", again
        assert h.rev(repo, h.JOURNAL) == journal, "a stopped run is not written again"
        assert host.options["prompt_posts"] == 1, "no second prompt"
    assert not marker.exists()


def test_a_surrogate_pair_is_text_and_is_verified_as_sent(tmp_path: Path) -> None:
    """`"\\ud83d\\ude00"` is one character (U+1F600), not a lone surrogate: unchanged behaviour."""
    with h.FakeOpenCode().running() as host:
        host.options["answer"] = "7\U0001F6003"
        repo, marker = _review(tmp_path, host.url)
        code, out = h.drive(repo, "--wait-seconds", "20")
    assert code == 4 and out["reason"] == "reply_rejected", out
    attempt = out["run"]["claim"]["attempts"][-1]
    assert attempt["text"] == "7\U0001F6003", "saved exactly as sent"
    assert marker.exists(), "the verifier ran on it"


# A file name that is not UTF-8 (`verify` and `guard --mode ci`).


def _bad_pyc(repo: Path) -> None:
    try:
        with open(os.path.join(os.fsencode(repo), b"bad\xff.pyc"), "wb") as handle:
            handle.write(b"\0")
    except OSError as exc:  # a file system that only stores UTF-8 names
        pytest.skip(f"cannot create a file whose name is not UTF-8 here: {exc}")


def test_verify_reports_sourceless_bytecode_with_a_non_utf8_name_as_one_json_object(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    _bad_pyc(repo)
    rc, out, _err = lcb_raw(repo, "verify", "--", h.PY, "-m", "pytest")
    assert rc == 3 and out["code"] == "sourceless_bytecode", out
    assert out["details"] == {"paths": ["bad\\xff.pyc"]}, out
    assert "bad\\xff.pyc" in out["error"], out
    assert not (repo / ".lcb" / "verify_receipt.json").exists()


def test_ci_reports_sourceless_bytecode_with_a_non_utf8_name_as_one_json_object(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    _bad_pyc(repo)
    h.git(repo, "add", "-f", "-A")
    h.git(repo, "commit", "-q", "-m", "bytecode")
    rc, out, _err = lcb_raw(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify")
    assert rc == 3, out
    found = [v for v in out["violations"] if v["code"] == "sourceless_bytecode"]
    assert [v["path"] for v in found] == ["bad\\xff.pyc"], out
    assert found[0]["message"].startswith("'bad\\xff.pyc' is bytecode outside __pycache__"), found


def test_a_utf8_bytecode_name_is_reported_as_it_is(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    (repo / "café.pyc").write_bytes(b"\0")
    rc, out, _err = lcb_raw(repo, "verify", "--", h.PY, "-m", "pytest")
    assert rc == 3 and out["details"] == {"paths": ["café.pyc"]}, out


# The docs.


@pytest.mark.parametrize("sentence", [
    "A finished OpenCode turn whose saved strings are not UTF-8 text (a lone surrogate, from a JSON escape such as "
    "`\\ud800` or the bytes `ED A0 80`) blocks the attempt with `invalid_opencode_response` and an `error` that "
    "names the code point; nothing from it is saved or verified.",
    "A path that is not UTF-8 is listed as `[scripts/lib/git_ops.py:_display_path]` shows it (`bad\\xff.pyc`), so "
    "the JSON that reports it can be printed.",
])
def test_the_readme_says_so(sentence: str) -> None:
    assert sentence in (h.LCB_ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8")
