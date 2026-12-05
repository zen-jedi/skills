"""P4.U1: a sandbox placeholder at lcb's scope state reads as absent state; nothing else does."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import p4_helpers as h
import pytest

PLACES = ["scope", "record", "both"]


def _placeholders(repo: Path, place: str) -> list[Path]:
    scope, record = repo / ".lcb" / "scope.json", h.git_dir(repo) / "lcb"
    return {"scope": [scope], "record": [record], "both": [scope, record]}[place]


def _repo(tmp_path: Path) -> Path:
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    return repo


def _step(out: dict[str, Any]) -> tuple[Any, Any, Any]:
    return out.get("status"), out.get("reason"), out.get("next")


@pytest.mark.parametrize("place", PLACES)
def test_a_sandboxed_run_without_a_scope_claims(tmp_path: Path, place: str) -> None:
    repo = _repo(tmp_path)
    h.start_run(repo, tmp_path)
    rc, host = h.lcb(repo, "run", "status")
    assert rc == 0 and _step(host) == ("running", None, {"action": "claim", "task": "first"}), host

    rc, sandboxed = h.lcb_with(repo, _placeholders(repo, place), "run", "status")
    assert (rc, _step(sandboxed)) == (0, _step(host)), "a placeholder is a missing path, not a stopped scope"

    rc, claimed = h.lcb_with(repo, _placeholders(repo, place), "run", "resume", "--worker", "w1")
    assert rc == 0 and claimed.get("event") == "claimed", claimed
    rc, after = h.lcb(repo, "run", "status")
    assert after["run"]["claim"]["worker"] == "w1", after
    assert not (repo / ".lcb" / "scope.json").exists() and not (h.git_dir(repo) / "lcb").exists()


@pytest.mark.parametrize("place", PLACES)
def test_a_required_scope_is_missing_not_stopped(tmp_path: Path, place: str) -> None:
    repo = _repo(tmp_path)
    h.start_run(repo, tmp_path)
    required = {"LCB_REQUIRE_SCOPE": "1"}
    rc, host = h.lcb_with(repo, [], "run", "status", extra_env=required)
    assert rc == 4 and host["next"] == {"action": "stop", "reason": "missing_scope"}, host
    rc, sandboxed = h.lcb_with(repo, _placeholders(repo, place), "run", "status", extra_env=required)
    assert (rc, sandboxed["next"]) == (4, host["next"]), sandboxed


@pytest.mark.parametrize("place", PLACES)
def test_guard_and_goldfish_see_no_scope(tmp_path: Path, place: str) -> None:
    repo = _repo(tmp_path)
    rc, out = h.lcb_with(repo, _placeholders(repo, place), "guard", "--mode", "cli")
    assert (rc, out.get("code")) == (2, "missing_scope"), out
    rc, out = h.lcb_with(repo, _placeholders(repo, place), "goldfish", "pack")
    assert (rc, out.get("code")) == (2, "missing_scope"), out


def test_a_recorded_scope_with_a_placeholder_scope_file_stays_tampered(tmp_path: Path) -> None:
    """Under a record the placeholder stands for a missing scope file, which is tampering (P0.U11)."""
    repo = _repo(tmp_path)
    h.start_run(repo, tmp_path)
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0 and (h.git_dir(repo) / "lcb" / "scope.json").is_file(), out
    (repo / ".lcb" / "scope.json").unlink()

    rc, host = h.lcb(repo, "run", "status")
    assert host["next"] == {"action": "stop", "reason": "stop_for_human"}, host
    rc, sandboxed = h.lcb_with(repo, [repo / ".lcb" / "scope.json"], "run", "status")
    assert (rc, sandboxed["next"]) == (4, host["next"]), sandboxed
    rc, guarded = h.lcb_with(repo, [repo / ".lcb" / "scope.json"], "guard", "--mode", "cli")
    assert rc == 3 and "scope_state_tampered" in h.violation_codes(guarded), guarded


@pytest.mark.parametrize("kind", ["dev_zero", "newline", "empty_directory"])
def test_anything_else_at_the_record_is_still_tampering(tmp_path: Path, kind: str) -> None:
    repo = _repo(tmp_path)
    h.start_run(repo, tmp_path)
    record = h.git_dir(repo) / "lcb"
    if kind == "dev_zero":
        run = h.lcb_with(repo, [record], "run", "status", source="/dev/zero")
        guard = h.lcb_with(repo, [record], "guard", "--mode", "cli", source="/dev/zero")
    else:
        record.mkdir() if kind == "empty_directory" else record.write_bytes(b"\n")
        run = h.lcb(repo, "run", "status")
        guard = h.lcb(repo, "guard", "--mode", "cli")
    assert run[1]["next"] == {"action": "stop", "reason": "stop_for_human"}, run
    assert guard[0] == 3 and "scope_state_tampered" in h.violation_codes(guard[1]), guard


@pytest.mark.parametrize("kind", ["fifo", "newline", "not_json"])
def test_an_unreadable_scope_file_without_a_record_stops_and_never_blocks(tmp_path: Path, kind: str) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())  # no namespace needed
    (repo / ".lcb").mkdir()
    h.start_run(repo, tmp_path)
    scope = repo / ".lcb" / "scope.json"
    if kind == "fifo":
        os.mkfifo(scope)
    else:
        scope.write_text("\n" if kind == "newline" else "{not json", encoding="utf-8")
    proc = h.lcb_timeout(repo, "run", "status")
    assert proc is not None, "reading a FIFO at .lcb/scope.json must never block"
    assert proc.returncode == 4 and '"reason":"stop_for_human"' in proc.stdout.replace(" ", ""), proc.stdout
