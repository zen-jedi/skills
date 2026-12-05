"""P6.U6: on the host, an empty `.lcb/scope.json` with no record is no scope.

While Claude Code runs a sandboxed command on Linux, the host sees an empty regular file (mode 0444) at a
denied path that does not exist: the mount point under the sandbox's /dev/null bind. A host-side read of it
must not stop a run, change a hook's decision, fail `worktree land-check` or lock triage, and lcb must leave
the file alone. Under a record it is still a tampered scope file, and any other unreadable content still stops.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "phase4"))

import p4_helpers as h  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts"))

SENTENCE = (
    "Without a record, an empty `.lcb/scope.json` reads as no scope: on the host, Claude Code's Linux sandbox "
    "leaves an empty file there while a sandboxed command runs."
)
MODES = [0o444, 0o644]
CLAIM = ("running", None, {"action": "claim", "task": "first"})
POLICY_DENIAL = "the policy file is protected"


def _repo(tmp_path: Path, *, run: bool = True, with_policy: bool = True) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy() if with_policy else None)
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    if run:
        h.start_run(repo, tmp_path)
    return repo


def _scope(repo: Path) -> Path:
    return repo / ".lcb" / "scope.json"


def _record(repo: Path) -> Path:
    return h.git_dir(repo) / "lcb" / "scope.json"


def _host_placeholder(repo: Path, mode: int = 0o444) -> Path:
    """What the host sees while a sandboxed command runs: an empty regular file at the denied path."""
    path = _scope(repo)
    assert not os.path.lexists(path)
    path.touch()
    path.chmod(mode)
    return path


def _host_lcb(repo: Path, *args: str, env: dict[str, str] | None = None, stdin: str | None = None) -> tuple[int, dict[str, Any]]:
    """lcb as a plain host process (no namespace), with extra environment."""
    full = h.clean_env(repo.parent / "home")
    full.update(env or {})
    proc = subprocess.run([h.PY, str(h.LCB), "--repo", str(repo), *args], cwd=repo, env=full, input=stdin,
                          capture_output=True, text=True, check=False)
    try:
        data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    except json.JSONDecodeError:
        data = {"_raw_stdout": proc.stdout}
    return proc.returncode, data


def _step(out: dict[str, Any]) -> tuple[Any, Any, Any]:
    return out.get("status"), out.get("reason"), out.get("next")


def _pretool(repo: Path, mode: str, rel: str) -> tuple[int, dict[str, Any]]:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x\n"}})
    rc, out = h.lcb(repo, "guard", "--mode", mode, stdin=payload)
    out.pop("_stderr", None)
    return rc, out


def _stop(repo: Path, mode: str) -> tuple[int, dict[str, Any]]:
    payload = json.dumps({"cwd": str(repo), "hook_event_name": "Stop", "stop_hook_active": False})
    rc, out = h.lcb(repo, "guard", "--mode", mode, stdin=payload)
    out.pop("_stderr", None)
    return rc, out


def _decision(out: dict[str, Any]) -> tuple[str, str]:
    spec = out.get("hookSpecificOutput", {})
    return spec.get("permissionDecision", "none"), str(spec.get("permissionDecisionReason", ""))


def _triage(repo: Path) -> dict[str, Any]:
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    assert rc == 0, out
    return out


def _land_check(repo: Path) -> dict[str, Any]:
    _rc, out = h.lcb(repo, "worktree", "land-check", "--path", str(repo))
    return out


# --- The host placeholder reads as no scope -------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_run_status_and_resume_go_on(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    rc, before = h.lcb(repo, "run", "status")
    assert rc == 0 and _step(before) == CLAIM, before

    _host_placeholder(repo, mode)
    rc, during = h.lcb(repo, "run", "status")
    assert (rc, _step(during)) == (0, CLAIM), "an empty scope file on the host is no scope"
    assert during["run"]["stop_reason"] is None, during

    rc, claimed = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and claimed.get("event") == "claimed", claimed


def test_the_live_sequence_never_stops(tmp_path: Path) -> None:
    """Absent, then the placeholder while a sandboxed command runs, then absent again: `claim` throughout."""
    repo = _repo(tmp_path)
    answers = [h.lcb(repo, "run", "status")]
    path = _host_placeholder(repo)
    answers.append(h.lcb(repo, "run", "status"))
    path.unlink()
    answers.append(h.lcb(repo, "run", "status"))
    assert [(rc, _step(out)) for rc, out in answers] == [(0, CLAIM)] * 3, answers


def test_a_required_scope_is_missing_not_stopped(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    required = {"LCB_REQUIRE_SCOPE": "1"}
    missing = {"action": "stop", "reason": "missing_scope"}
    rc, absent = _host_lcb(repo, "run", "status", env=required)
    assert rc == 4 and absent["next"] == missing, absent
    _host_placeholder(repo)
    rc, during = _host_lcb(repo, "run", "status", env=required)
    assert (rc, during["next"]) == (4, missing), during


@pytest.mark.parametrize("mode", MODES)
def test_guard_cli_and_goldfish_see_no_scope(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo, mode)
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert (rc, out.get("code")) == (2, "missing_scope"), out
    rc, out = h.lcb(repo, "goldfish", "pack")
    assert (rc, out.get("code")) == (2, "missing_scope"), out


@pytest.mark.parametrize("mode", ["pre-commit", "ci"])
def test_guard_commit_and_ci_modes_pass_without_a_scope(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo)
    rc, out = h.lcb(repo, "guard", "--mode", mode)
    assert rc == 0 and out.get("ok") is True and out.get("violations") == [], out
    if mode == "pre-commit":
        assert out.get("skipped") == "no_scope", out


@pytest.mark.parametrize("hook", ["hook-claude-pretool", "hook-zcode-pretool"])
def test_the_pretool_hooks_decide_as_without_a_scope(tmp_path: Path, hook: str) -> None:
    """Claude Code runs hooks on the host, also while another tool's sandboxed command runs."""
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo)
    for rel in ("src/app.py", "tests/test_app.py"):
        rc, out = _pretool(repo, hook, rel)
        assert rc == 0 and _decision(out)[0] in ({"none"} if hook == "hook-claude-pretool" else {"allow"}), out
    rc, out = _pretool(repo, hook, ".lcb-policy.json")
    decision, reason = _decision(out)
    assert rc == 0 and decision == "deny" and POLICY_DENIAL in reason, out


@pytest.mark.parametrize("hook", ["hook-claude-stop", "hook-zcode-stop"])
def test_the_stop_hooks_let_the_agent_stop(tmp_path: Path, hook: str) -> None:
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo)
    assert _stop(repo, hook) == (0, {})


def test_worktree_land_check_sees_no_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    before = _land_check(repo)
    assert before.get("ok") is True and before.get("scope_present") is False, before
    _host_placeholder(repo)
    during = _land_check(repo)
    assert during.get("ok") is True and during.get("scope_present") is False, during


def test_triage_writes_a_scope_over_the_placeholder(tmp_path: Path) -> None:
    """`triage` runs outside the sandbox; the placeholder must not lock it."""
    repo = _repo(tmp_path, run=False)
    _host_placeholder(repo)
    _triage(repo)
    written = json.loads(_scope(repo).read_text(encoding="utf-8"))
    assert written.get("lane") and written.get("lane") != "stop_for_human", written
    rc, shown = h.lcb(repo, "scope", "show")
    assert rc == 0 and not shown.get("tampered"), shown


def test_scope_release_leaves_the_placeholder_alone(tmp_path: Path) -> None:
    """With no scope, `release` releases nothing; it still clears the receipt, but not the sandbox's mount point."""
    repo = _repo(tmp_path, run=False)
    receipt = repo / ".lcb" / "verify_receipt.json"
    receipt.write_text("{}", encoding="utf-8")
    path = _host_placeholder(repo)
    inode = path.stat().st_ino
    rc, out = h.lcb(repo, "scope", "release")
    assert rc == 0 and out.get("released") is False, out
    assert ".lcb/scope.json" not in out.get("removed", []), out
    assert path.exists() and path.stat().st_ino == inode and path.read_bytes() == b""
    assert not receipt.exists() and ".lcb/verify_receipt.json" in out.get("removed", []), out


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


def test_a_hard_linked_empty_file_still_stops(tmp_path: Path) -> None:
    """The placeholder has one link; an empty file with a second name is not one."""
    repo = _repo(tmp_path)
    _scope(repo).write_bytes(b"")
    os.link(_scope(repo), repo / ".lcb" / "second-name")
    rc, out = h.lcb(repo, "run", "status")
    assert rc == 4 and out["next"] == {"action": "stop", "reason": "stop_for_human"}, out


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a mode-0000 file")
def test_an_empty_file_lcb_cannot_read_still_stops(tmp_path: Path) -> None:
    """The rule needs a successful read; an open or read error stays a present but unreadable scope."""
    repo = _repo(tmp_path)
    _host_placeholder(repo, 0o000)
    try:
        rc, out = h.lcb(repo, "run", "status")
    finally:
        _scope(repo).chmod(0o644)
    assert rc == 4 and out["next"] == {"action": "stop", "reason": "stop_for_human"}, out


def test_a_file_swapped_after_the_read_is_not_taken_for_the_placeholder(tmp_path: Path,
                                                                        monkeypatch: pytest.MonkeyPatch) -> None:
    """The empty bytes must come from the file `.lcb/scope.json` still names: here the reader opens an empty
    decoy while the path holds a real scope, so the result is never "no scope"."""
    from lib import triage

    repo = _repo(tmp_path, run=False, with_policy=False)
    _triage(repo)  # no policy: an unrecorded scope, where the empty-file rule applies
    assert not _record(repo).exists()
    real = json.loads(_scope(repo).read_text(encoding="utf-8"))
    decoy = repo / ".lcb" / "decoy"
    decoy.write_bytes(b"")
    target = os.path.realpath(_scope(repo))
    real_open = os.open

    def swapped_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if isinstance(path, (str, os.PathLike)) and os.path.realpath(path) == target:
            path = decoy
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, "open", swapped_open)
    scope = triage.read_active_scope(repo)
    assert scope is not None, "empty bytes from another file must not lift the scope"
    assert scope in ({}, real), scope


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
    _triage(repo)
    assert _record(repo).is_file()
    scope = _scope(repo)
    scope.write_bytes(b"")
    scope.chmod(mode)

    rc, status = h.lcb(repo, "run", "status")
    assert status["next"] == {"action": "stop", "reason": "stop_for_human"}, status
    rc, guarded = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 3 and "scope_state_tampered" in h.violation_codes(guarded), guarded
    rc, shown = h.lcb(repo, "scope", "show")
    assert shown.get("tampered"), shown
    land = _land_check(repo)
    assert land.get("ok") is False and land.get("scope_present") is True, land
    assert "scope_stop_for_human" in land.get("reasons", []), land


def test_land_check_stops_on_a_recorded_scope_whose_file_is_gone(tmp_path: Path) -> None:
    """`land-check` now reads the scope through `scope_state`, so a deleted scope file under a record stops it."""
    repo = _repo(tmp_path, run=False)
    _triage(repo)
    _scope(repo).unlink()
    land = _land_check(repo)
    assert land.get("ok") is False and "scope_stop_for_human" in land.get("reasons", []), land


def test_a_written_scope_is_never_empty(tmp_path: Path) -> None:
    """The reason zero bytes can mean "no scope": every scope lcb writes has content and one link."""
    repo = _repo(tmp_path, run=False)
    _triage(repo)
    assert _scope(repo).stat().st_size > 0 and _scope(repo).stat().st_nlink == 1
    assert _record(repo).read_bytes() == _scope(repo).read_bytes()


def test_a_legacy_scope_is_never_empty_and_emptying_it_on_the_host_lifts_it(tmp_path: Path) -> None:
    """Without a policy `triage` writes no record. Its scope is non-empty too, but an empty file cannot be told
    from the placeholder: emptying it on the host reads as no scope. This is the documented limit."""
    repo = _repo(tmp_path, run=False, with_policy=False)
    _triage(repo)
    assert not _record(repo).exists() and _scope(repo).stat().st_size > 0
    rc, shown = h.lcb(repo, "scope", "show")
    assert rc == 0 and shown.get("scope", {}).get("lane"), shown
    _scope(repo).write_bytes(b"")
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert (rc, out.get("code")) == (2, "missing_scope"), out


def test_the_sandbox_side_placeholder_is_unchanged(tmp_path: Path) -> None:
    """Inside the sandbox the same path is /dev/null (phase 4); it still reads as no scope there."""
    if not h.namespaces_work(tmp_path):
        pytest.skip("needs unprivileged user and mount namespaces to imitate the sandbox")
    repo = _repo(tmp_path)
    rc, host = h.lcb(repo, "run", "status")
    assert (rc, _step(host)) == (0, CLAIM), host
    rc, sandboxed = h.lcb_with(repo, [_scope(repo)], "run", "status")
    assert (rc, _step(sandboxed)) == (0, CLAIM), sandboxed
    assert not os.path.lexists(_scope(repo))


# --- Docs ---------------------------------------------------------------------------------------------------


def test_the_readme_says_why() -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
