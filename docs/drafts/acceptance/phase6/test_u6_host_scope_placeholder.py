"""P6.U6: on the host, an empty `.lcb/scope.json` with no record reads as no scope.

While Claude Code runs a sandboxed command on Linux, the host sees an empty regular file (mode 0444) at a
denied path that does not exist: the mount point under the sandbox's /dev/null bind. A host-side read of it
must not stop a run, deny a hook or lock triage. Under a record it is still a tampered scope file, and any
other unreadable content still stops.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))

import p4_helpers as h  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
SENTENCE = (
    "Without a record, an empty `.lcb/scope.json` reads as no scope: on the host, Claude Code's Linux sandbox "
    "leaves an empty file there while a sandboxed command runs."
)
MODES = [0o444, 0o644]


def _repo(tmp_path: Path, *, run: bool = True) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    if run:
        h.start_run(repo, tmp_path)
    return repo


def _scope(repo: Path) -> Path:
    return repo / ".lcb" / "scope.json"


def _host_placeholder(repo: Path, mode: int = 0o444) -> Path:
    """What the host sees while a sandboxed command runs: an empty regular file at the denied path."""
    path = _scope(repo)
    assert not os.path.lexists(path)
    path.touch()
    path.chmod(mode)
    return path


def _step(out: dict[str, Any]) -> tuple[Any, Any, Any]:
    return out.get("status"), out.get("reason"), out.get("next")


def _hook(repo: Path, rel: str) -> tuple[int, dict[str, Any]]:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x\n"}})
    return h.lcb(repo, "guard", "--mode", "hook-zcode-pretool", stdin=payload)


def _without_ids(out: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in out.items() if k != "_stderr"}


# --- The host placeholder reads as no scope -------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_run_status_and_resume_go_on(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    rc, before = h.lcb(repo, "run", "status")
    assert rc == 0 and _step(before) == ("running", None, {"action": "claim", "task": "first"}), before

    _host_placeholder(repo, mode)
    rc, during = h.lcb(repo, "run", "status")
    assert (rc, _step(during)) == (0, _step(before)), "an empty scope file on the host is no scope"
    assert during["run"]["stop_reason"] is None, during

    rc, claimed = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and claimed.get("event") == "claimed", claimed
    assert _scope(repo).read_bytes() == b"", "lcb leaves the placeholder alone"


def test_the_live_sequence_never_stops(tmp_path: Path) -> None:
    """Absent, then the placeholder while a sandboxed command runs, then absent again: one answer throughout."""
    repo = _repo(tmp_path)
    answers = [h.lcb(repo, "run", "status")]
    path = _host_placeholder(repo)
    answers.append(h.lcb(repo, "run", "status"))
    path.chmod(0o644)
    path.unlink()
    answers.append(h.lcb(repo, "run", "status"))
    assert {(rc, json.dumps(_step(out), sort_keys=True)) for rc, out in answers} == {
        (0, json.dumps(_step(answers[0][1]), sort_keys=True))
    }, answers


def test_a_required_scope_is_missing_not_stopped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    required = {"LCB_REQUIRE_SCOPE": "1"}
    rc, absent = h.lcb_with(repo, [], "run", "status", extra_env=required)
    assert rc == 4 and absent["next"] == {"action": "stop", "reason": "missing_scope"}, absent
    _host_placeholder(repo)
    rc, during = h.lcb_with(repo, [], "run", "status", extra_env=required)
    assert (rc, during["next"]) == (4, absent["next"]), during


@pytest.mark.parametrize("mode", MODES)
def test_guard_and_goldfish_see_no_scope(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo, mode)
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert (rc, out.get("code")) == (2, "missing_scope"), out
    rc, out = h.lcb(repo, "goldfish", "pack")
    assert (rc, out.get("code")) == (2, "missing_scope"), out


@pytest.mark.parametrize("rel", ["src/app.py", "tests/test_app.py", ".lcb-policy.json"])
def test_the_pretool_hook_decides_as_without_a_scope(tmp_path: Path, rel: str) -> None:
    """Claude Code runs hooks on the host, also while another tool's sandboxed command runs."""
    repo = _repo(tmp_path, run=False)
    absent = _hook(repo, rel)
    _host_placeholder(repo)
    during = _hook(repo, rel)
    assert (during[0], _without_ids(during[1])) == (absent[0], _without_ids(absent[1])), (absent, during)


@pytest.mark.parametrize("mode", ["cli", "pre-commit", "ci"])
def test_every_guard_mode_decides_as_without_a_scope(tmp_path: Path, mode: str) -> None:
    repo = _repo(tmp_path, run=False)
    absent = h.lcb(repo, "guard", "--mode", mode)
    _host_placeholder(repo)
    during = h.lcb(repo, "guard", "--mode", mode)
    assert (during[0], _without_ids(during[1])) == (absent[0], _without_ids(absent[1])), (absent, during)


def test_the_stop_hook_decides_as_without_a_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    payload = json.dumps({"cwd": str(repo), "hook_event_name": "Stop", "stop_hook_active": False})
    absent = h.lcb(repo, "guard", "--mode", "hook-zcode-stop", stdin=payload)
    _host_placeholder(repo)
    during = h.lcb(repo, "guard", "--mode", "hook-zcode-stop", stdin=payload)
    assert (during[0], _without_ids(during[1])) == (absent[0], _without_ids(absent[1])), (absent, during)


def test_triage_writes_a_scope_over_the_placeholder(tmp_path: Path) -> None:
    """`triage` runs outside the sandbox; the placeholder must not lock it."""
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo)
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    written = json.loads(_scope(repo).read_text(encoding="utf-8"))
    assert written.get("lane") and written.get("lane") != "stop_for_human", written
    rc, shown = h.lcb(repo, "scope", "show")
    assert rc == 0 and not shown.get("tampered"), shown


# --- Nothing else changes ---------------------------------------------------------------------------------


@pytest.mark.parametrize("content", ["\n", " ", "{}", "null", "[]", "{not json", "\x00"])
def test_any_other_unreadable_content_still_stops(tmp_path: Path, content: str) -> None:
    """Only zero bytes count; whitespace, an empty object and a NUL byte are present but unusable scopes."""
    repo = _repo(tmp_path)
    _scope(repo).write_text(content, encoding="utf-8")
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 4 and out["next"] == {"action": "stop", "reason": "stop_for_human"}, out


def test_a_symlink_to_an_empty_file_still_stops(tmp_path: Path) -> None:
    """The placeholder is a regular file; a symlink, even to an empty file, is not one (`lstat`)."""
    repo = _repo(tmp_path)
    empty = repo / ".lcb" / "empty"
    empty.write_bytes(b"")
    _scope(repo).symlink_to(empty)
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 4 and out["next"] == {"action": "stop", "reason": "stop_for_human"}, out


def test_a_fifo_still_stops_and_never_blocks(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    os.mkfifo(_scope(repo))
    proc = h.lcb_timeout(repo, "run", "status")
    assert proc is not None, "reading a FIFO at .lcb/scope.json must never block"
    assert proc.returncode == 4 and '"reason":"stop_for_human"' in proc.stdout.replace(" ", ""), proc.stdout


@pytest.mark.parametrize("mode", MODES)
def test_an_empty_scope_file_under_a_record_stays_tampered(tmp_path: Path, mode: int) -> None:
    """A record means a scope was written; an emptied scope file then is tampering (P0.U11), not a placeholder."""
    repo = _repo(tmp_path)
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0 and (h.git_dir(repo) / "lcb" / "scope.json").is_file(), out
    scope = _scope(repo)
    scope.write_bytes(b"")
    scope.chmod(mode)

    rc, status = h.lcb(repo, "run", "status")
    assert status["next"] == {"action": "stop", "reason": "stop_for_human"}, status
    rc, guarded = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 3 and "scope_state_tampered" in h.violation_codes(guarded), guarded
    rc, shown = h.lcb(repo, "scope", "show")
    assert shown.get("tampered"), shown


def test_a_written_scope_is_never_empty(tmp_path: Path) -> None:
    """The reason zero bytes can mean "no scope": every scope lcb writes, recorded or not, has content."""
    repo = _repo(tmp_path, run=False)
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    assert _scope(repo).stat().st_size > 0
    assert (h.git_dir(repo) / "lcb" / "scope.json").read_bytes() == _scope(repo).read_bytes()


def test_the_sandbox_side_placeholder_is_unchanged(tmp_path: Path) -> None:
    """Inside the sandbox the same path is /dev/null (phase 4); it still reads as no scope there."""
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = _repo(tmp_path)
    rc, host = h.lcb(repo, "run", "status")
    rc, sandboxed = h.lcb_with(repo, [_scope(repo)], "run", "status")
    assert (rc, _step(sandboxed)) == (0, _step(host)), sandboxed
    assert not os.path.lexists(_scope(repo))


# --- Docs ---------------------------------------------------------------------------------------------------


def test_the_readme_says_why(tmp_path: Path) -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
