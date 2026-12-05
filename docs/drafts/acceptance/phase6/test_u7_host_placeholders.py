"""P6.U7: on the host, the rest of the Claude Code sandbox's mount points are not changes.

While Claude Code runs a sandboxed command on Linux, every denied path that does not exist is an empty regular
file on the host (P6.U6 handled `.lcb/scope.json`). Two more kinds were seen live with Claude Code 2.1.337:
- `<git-dir>/lcb`, when no scope was ever recorded: lcb read it as a tampered record;
- the paths Claude Code itself protects in the working tree (`.bashrc`, `.mcp.json`, `.claude/settings.json`
  and the rest): lcb read them as untracked changes.
A host-side read of them must not stop a run, change a hook's decision or a triage lane, and lcb must leave them
alone. Anything that is not exactly such a file still counts.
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
    "Claude Code's Linux sandbox also leaves an empty `<git-dir>/lcb` and an empty file at each path it protects "
    "in the working tree while a sandboxed command runs; lcb reads them as absent."
)
# The working-directory paths Claude Code 2.1.337's sandbox denies (its own list, read from its bundle; the
# live check saw the 22 that did not exist in the fixture, `.claude/settings.json` existed there).
PROTECTED = (
    ".gitconfig", ".gitmodules", ".bashrc", ".bash_profile", ".zshrc", ".zprofile", ".profile", ".ripgreprc",
    ".mcp.json", ".vscode", ".idea", ".claude/commands", ".claude/agents", ".claude/skills", ".claude/hooks",
    ".claude/settings.json", ".claude/settings.local.json", ".claude/launch.json", ".claude/workflows",
    ".claude/routines", ".claude/output-styles", ".claude/scheduled_tasks.json", ".claude/loop.md",
)
MODES = [0o444, 0o644]
CLAIM = ("running", None, {"action": "claim", "task": "first"})
STOPPED = {"action": "stop", "reason": "stop_for_human"}
CHANGED = {"action": "stop", "reason": "working_tree_changed"}
POLICY_DENIAL = "the policy file is protected"


def _repo(tmp_path: Path, *, run: bool = True, with_policy: bool = True) -> Path:
    repo = h.make_repo(tmp_path, with_policy=h.policy() if with_policy else None)
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    if run:
        h.start_run(repo, tmp_path)
    return repo


def _state_dir(repo: Path) -> Path:
    return h.git_dir(repo) / "lcb"


def _empty(path: Path, mode: int = 0o444) -> Path:
    """What the host sees at a denied path that does not exist while a sandboxed command runs."""
    assert not os.path.lexists(path), path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(mode)
    return path


def _state_placeholder(repo: Path, mode: int = 0o444) -> Path:
    return _empty(_state_dir(repo), mode)


def _tree_placeholders(repo: Path, mode: int = 0o444, under: str = "") -> list[Path]:
    return [_empty(repo / under / rel, mode) for rel in PROTECTED]


def _step(out: dict[str, Any]) -> tuple[Any, Any, Any]:
    return out.get("status"), out.get("reason"), out.get("next")


def _status(repo: Path) -> tuple[int, dict[str, Any]]:
    rc, out = h.lcb(repo, "run", "status")
    out.pop("_stderr", None)
    return rc, out


def _pretool(repo: Path, mode: str, rel: str) -> tuple[int, dict[str, Any]]:
    payload = json.dumps({"cwd": str(repo), "tool_name": "Write", "tool_input": {"file_path": rel, "content": "x\n"}})
    rc, out = h.lcb(repo, "guard", "--mode", mode, stdin=payload)
    out.pop("_stderr", None)
    return rc, out


def _stop(repo: Path, mode: str = "hook-claude-stop") -> tuple[int, dict[str, Any]]:
    payload = json.dumps({"cwd": str(repo), "hook_event_name": "Stop", "stop_hook_active": False})
    rc, out = h.lcb(repo, "guard", "--mode", mode, stdin=payload)
    out.pop("_stderr", None)
    return rc, out


def _decision(out: dict[str, Any]) -> tuple[str, str]:
    spec = out.get("hookSpecificOutput", {})
    return spec.get("permissionDecision", "none"), str(spec.get("permissionDecisionReason", ""))


def _triage(repo: Path) -> tuple[int, dict[str, Any]]:
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    out.pop("_stderr", None)
    return rc, out


def _verified(repo: Path) -> None:
    """A recorded scope and a fresh receipt: `guard` then has nothing to report."""
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 0, out
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 0 and h.violation_codes(out) == set(), out


def _same_file(path: Path, inode: int) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_ino == inode and path.read_bytes() == b""


# --- `<git-dir>/lcb`: an empty file there, with no record ever written, is no record ---------------------


@pytest.mark.parametrize("mode", MODES)
def test_run_goes_on_over_an_empty_state_dir(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    _state_placeholder(repo, mode)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), "an empty <git-dir>/lcb is no record, not a tampered one"
    rc, claimed = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and claimed.get("event") == "claimed", claimed


def test_guard_cli_sees_no_scope_over_an_empty_state_dir(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    _state_placeholder(repo)
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert (rc, out.get("code")) == (2, "missing_scope"), out


@pytest.mark.parametrize("hook", ["hook-claude-pretool", "hook-zcode-pretool"])
def test_the_pretool_hooks_decide_as_without_a_record(tmp_path: Path, hook: str) -> None:
    repo = _repo(tmp_path, run=False)
    _state_placeholder(repo)
    for rel in ("src/app.py", "tests/test_app.py"):
        rc, out = _pretool(repo, hook, rel)
        assert rc == 0 and _decision(out)[0] in ({"none"} if hook == "hook-claude-pretool" else {"allow"}), out
    rc, out = _pretool(repo, hook, ".lcb-policy.json")
    decision, reason = _decision(out)
    assert rc == 0 and decision == "deny" and POLICY_DENIAL in reason, out


@pytest.mark.parametrize("hook", ["hook-claude-stop", "hook-zcode-stop"])
def test_the_stop_hooks_let_the_agent_stop_over_an_empty_state_dir(tmp_path: Path, hook: str) -> None:
    repo = _repo(tmp_path, run=False)
    _state_placeholder(repo)
    assert _stop(repo, hook) == (0, {})


def test_a_recording_triage_refuses_and_writes_nothing(tmp_path: Path) -> None:
    """With a policy, `triage` must record the scope; it cannot while the sandbox holds the path. It writes
    neither file, leaves the empty file alone, and works once the sandboxed command has ended."""
    repo = _repo(tmp_path, run=False)
    path = _state_placeholder(repo)
    inode = path.stat().st_ino
    rc, out = _triage(repo)
    assert (rc, out.get("code")) == (3, "scope_record_placeholder"), out
    assert not os.path.lexists(repo / ".lcb" / "scope.json"), "no scope without its record"
    assert _same_file(path, inode)

    path.unlink()  # the sandboxed command ended
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out
    assert (_state_dir(repo) / "scope.json").read_bytes() == (repo / ".lcb" / "scope.json").read_bytes()


def test_a_triage_without_a_policy_leaves_the_empty_state_dir_alone(tmp_path: Path) -> None:
    """Without a policy `triage` records nothing and clears a stale record; the mount point is not one."""
    repo = _repo(tmp_path, run=False, with_policy=False)
    path = _state_placeholder(repo)
    inode = path.stat().st_ino
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out
    assert (repo / ".lcb" / "scope.json").stat().st_size > 0
    assert _same_file(path, inode)


def test_scope_release_leaves_the_empty_state_dir_alone(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    path = _state_placeholder(repo)
    inode = path.stat().st_ino
    rc, out = h.lcb(repo, "scope", "release")
    assert rc == 0 and out.get("released") is False, out
    assert _same_file(path, inode)


@pytest.mark.parametrize("kind", ["one_byte", "symlink", "hard_link", "fifo"])
def test_anything_else_at_the_state_dir_is_still_tampering(tmp_path: Path, kind: str) -> None:
    """Only an empty single-link regular file counts; anything else there is still an unusable record."""
    repo = _repo(tmp_path)
    path = _state_dir(repo)
    if kind == "one_byte":
        path.write_bytes(b"\n")
    elif kind == "symlink":
        empty = h.git_dir(repo) / "lcb-empty"
        empty.write_bytes(b"")
        path.symlink_to(empty)
    elif kind == "hard_link":
        path.write_bytes(b"")
        os.link(path, h.git_dir(repo) / "lcb-second-name")
    else:
        os.mkfifo(path)
    proc = h.lcb_timeout(repo, "run", "status")
    assert proc is not None, "reading <git-dir>/lcb must never block"
    assert proc.returncode == 4 and json.loads(proc.stdout)["next"] == STOPPED, proc.stdout
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 3 and "scope_state_tampered" in h.violation_codes(out), out


def test_a_recorded_scope_is_unchanged(tmp_path: Path) -> None:
    """Under a record `<git-dir>/lcb` is a real directory, so the sandbox never puts a mount point there; an
    emptied record file is still tampering (P0.U11)."""
    repo = _repo(tmp_path)
    rc, out = _triage(repo)
    assert rc == 0, out
    (_state_dir(repo) / "scope.json").write_bytes(b"")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == STOPPED, out
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 3 and "scope_state_tampered" in h.violation_codes(out), out


# --- The working tree: an empty file at a path Claude Code protects is not a change -----------------------


@pytest.mark.parametrize("mode", MODES)
def test_run_goes_on_over_the_protected_paths(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    _tree_placeholders(repo, mode)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), "an empty file at a protected path is not a working-tree change"


def test_a_recorded_scope_and_its_receipt_stay_good(tmp_path: Path) -> None:
    """The live run with a scope written beforehand stopped with `working_tree_changed`; guard named every
    placeholder `out_of_scope` and counted it against the non-test file cap."""
    repo = _repo(tmp_path)
    _verified(repo)
    _tree_placeholders(repo)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out
    for mode in ("cli", "ci"):
        rc, out = h.lcb(repo, "guard", "--mode", mode)
        assert rc == 0 and h.violation_codes(out) == set(), out
    rc, shown = h.lcb(repo, "scope", "show")
    assert rc == 0 and not shown.get("tampered"), shown


@pytest.mark.parametrize("hook", ["hook-claude-stop", "hook-zcode-stop"])
def test_the_stop_hooks_let_the_agent_stop_over_the_protected_paths(tmp_path: Path, hook: str) -> None:
    repo = _repo(tmp_path, run=False)
    _verified(repo)
    assert _stop(repo, hook) == (0, {})
    _tree_placeholders(repo)
    assert _stop(repo, hook) == (0, {})


@pytest.mark.parametrize("with_policy", [True, False])
def test_triage_takes_the_lane_it_takes_without_them(tmp_path: Path, with_policy: bool) -> None:
    """Without a policy the live triage went to `stop_for_human` on `mixed_tidy_and_fix`."""
    repo = _repo(tmp_path, run=False, with_policy=with_policy)
    _tree_placeholders(repo)
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out


def test_the_protected_paths_count_in_a_subdirectory_too(tmp_path: Path) -> None:
    """Claude Code denies the same names in each directory from its working directory up."""
    repo = _repo(tmp_path)
    _tree_placeholders(repo, under="pkg")
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out


def test_the_fresh_repository_seen_live(tmp_path: Path) -> None:
    """All three kinds at once, as a fresh repository with no scope shows them during a sandboxed command;
    then all gone again."""
    repo = _repo(tmp_path)
    made = [_state_placeholder(repo), _empty(repo / ".lcb" / "scope.json"), *_tree_placeholders(repo)]
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out
    rc, out = _pretool(repo, "hook-claude-pretool", "src/app.py")
    assert rc == 0 and _decision(out)[0] == "none", out
    assert _stop(repo) == (0, {})
    for path in made:
        path.unlink()
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out


# --- Nothing else changes -------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["one_byte", "symlink", "hard_link", "unlisted_name", "listed_prefix"])
def test_anything_else_untracked_is_still_a_change(tmp_path: Path, kind: str) -> None:
    """Only an empty single-link regular file whose name is on the list is left out."""
    repo = _repo(tmp_path)
    if kind == "one_byte":
        (repo / ".bashrc").write_bytes(b"\n")
    elif kind == "symlink":
        (repo / ".bashrc").symlink_to("src/__init__.py")  # a tracked empty file
    elif kind == "hard_link":
        (repo / ".bashrc").write_bytes(b"")
        os.link(repo / ".bashrc", repo / ".lcb" / "second-name")  # the second name is in excluded state
    elif kind == "unlisted_name":
        _empty(repo / "notes.txt")
    else:
        _empty(repo / ".claude" / "settings.json.bak")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


def test_an_emptied_tracked_file_on_the_list_is_still_a_change(tmp_path: Path) -> None:
    """Only untracked paths can be mount points: the sandbox binds over an existing file instead."""
    repo = _repo(tmp_path, run=False)
    (repo / ".gitmodules").write_text("[submodule]\n", encoding="utf-8")
    h.commit_all(repo, "a tracked .gitmodules")
    h.start_run(repo, tmp_path)
    (repo / ".gitmodules").write_bytes(b"")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


def test_a_real_untracked_settings_file_is_still_out_of_scope(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    _verified(repo)
    (repo / ".claude").mkdir()
    (repo / ".claude" / "settings.local.json").write_text("{}\n", encoding="utf-8")
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 3 and "out_of_scope" in h.violation_codes(out), out


# --- Docs -------------------------------------------------------------------------------------------------------


def test_the_readme_says_why() -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
