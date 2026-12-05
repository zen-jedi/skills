"""P6.U8: on the host, the mount points of the paths lcb's own profile denies are not changes.

While Claude Code runs a sandboxed command on Linux, a denied path that does not exist, in a directory that does,
is an empty regular file on the host. P6.U6 and P6.U7 handled `.lcb/scope.json`, `<git-dir>/lcb` and Claude
Code's own list. Human check 2 on P6.U7 (Claude Code 2.1.337) found one more: with no policy at HEAD the profile
still denies `.lcb-policy.json`, and lcb read the empty file there as an untracked change. By the same rule every
exact path the profile takes from the policy (a protected path or locked test that does not exist yet) is one.
Those files must not stop a run, change a hook's decision or a triage lane. Anything that is not exactly such a
file, at exactly such a path, still counts.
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
    "The same holds for an empty untracked file at `.lcb-policy.json` or at a path the policy at `HEAD` protects "
    "or locks by exact path, which the profile denies; lcb reads it as absent."
)
# The policy's exact paths that do not exist in the fixture, each in a directory that does: a literal file, a
# literal name with no slash, `dir/`, `dir/**` and a locked test. The sandbox leaves an empty file at each.
MISSING = {
    "protected_paths": ["migrations/**", "config/secret.json", "LICENSE", "deploy/", "vendor/**"],
    "locked_tests": ["tests/test_app.py", "tests/test_later.py"],
}
MOUNTED = ("config/secret.json", "LICENSE", "deploy", "vendor", "tests/test_later.py")
CLAUDE_PATHS = (  # P6.U7's list; `.claude/settings.json` existed in the live fixture
    ".gitconfig", ".gitmodules", ".bashrc", ".bash_profile", ".zshrc", ".zprofile", ".profile", ".ripgreprc",
    ".mcp.json", ".vscode", ".idea", ".claude/commands", ".claude/agents", ".claude/skills", ".claude/hooks",
    ".claude/settings.local.json", ".claude/launch.json", ".claude/workflows", ".claude/routines",
    ".claude/output-styles", ".claude/scheduled_tasks.json", ".claude/loop.md",
)
MODES = [0o444, 0o644]
CLAIM = ("running", None, {"action": "claim", "task": "first"})
CHANGED = {"action": "stop", "reason": "working_tree_changed"}


def _repo(tmp_path: Path, *, run: bool = True, with_policy: bool = True, policy: dict[str, Any] | None = None) -> Path:
    data = h.policy(**(policy or MISSING)) if with_policy else None
    repo = h.make_repo(tmp_path, with_policy=data, extra_files={"config/app.toml": "x = 1\n"})
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    if run:
        h.start_run(repo, tmp_path)
    return repo


def _empty(path: Path, mode: int = 0o444) -> Path:
    """What the host sees at a denied path that does not exist while a sandboxed command runs."""
    assert not os.path.lexists(path), path
    assert path.parent.is_dir(), "the sandbox leaves a file only where the parent directory exists"
    path.touch()
    path.chmod(mode)
    return path


def _policy_placeholder(repo: Path, mode: int = 0o444) -> Path:
    return _empty(repo / ".lcb-policy.json", mode)


def _policy_paths(repo: Path, mode: int = 0o444) -> list[Path]:
    return [_empty(repo / rel, mode) for rel in MOUNTED]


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


def _decision(out: dict[str, Any]) -> str:
    return str(out.get("hookSpecificOutput", {}).get("permissionDecision", "none"))


def _triage(repo: Path) -> tuple[int, dict[str, Any]]:
    rc, out = h.lcb(repo, "triage", "--targets", "src/app.py", "--verification-cmd", h.PYTEST_CMD)
    out.pop("_stderr", None)
    return rc, out


def _verified(repo: Path) -> None:
    """A scope (recorded under a policy) and a fresh receipt: `guard` then has nothing to report."""
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out
    rc, out = h.lcb(repo, "verify", "--", *h.PYTEST_CMD.split())
    assert rc == 0, out
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 0 and h.violation_codes(out) == set(), out


def _same_file(path: Path, inode: int) -> bool:
    return path.is_file() and not path.is_symlink() and path.stat().st_ino == inode and path.read_bytes() == b""


# --- No policy at HEAD: an empty `.lcb-policy.json` is not a change ----------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_run_goes_on_over_an_empty_policy_file(tmp_path: Path, mode: int) -> None:
    """The live run went from `claim` to `working_tree_changed` and back."""
    repo = _repo(tmp_path, with_policy=False)
    _policy_placeholder(repo, mode)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), "an empty .lcb-policy.json is not a working-tree change"
    rc, claimed = h.lcb(repo, "run", "resume", "--worker", "w1")
    assert rc == 0 and claimed.get("event") == "claimed", claimed


def test_triage_takes_its_lane_and_leaves_the_empty_policy_file_alone(tmp_path: Path) -> None:
    """The live triage went to `stop_for_human` on `mixed_tidy_and_fix`."""
    repo = _repo(tmp_path, run=False, with_policy=False)
    path = _policy_placeholder(repo)
    inode = path.stat().st_ino
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out
    assert (repo / ".lcb" / "scope.json").stat().st_size > 0
    assert _same_file(path, inode)


def test_a_scope_and_its_receipt_stay_good_over_an_empty_policy_file(tmp_path: Path) -> None:
    repo = _repo(tmp_path, with_policy=False)
    _verified(repo)
    _policy_placeholder(repo)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out
    for mode in ("cli", "ci"):
        rc, out = h.lcb(repo, "guard", "--mode", mode)
        assert rc == 0 and h.violation_codes(out) == set(), out


@pytest.mark.parametrize("hook", ["hook-claude-stop", "hook-zcode-stop"])
def test_the_stop_hooks_let_the_agent_stop_over_an_empty_policy_file(tmp_path: Path, hook: str) -> None:
    repo = _repo(tmp_path, run=False, with_policy=False)
    _verified(repo)
    assert _stop(repo, hook) == (0, {})
    _policy_placeholder(repo)
    assert _stop(repo, hook) == (0, {})


def test_the_fresh_repository_without_a_policy_seen_live(tmp_path: Path) -> None:
    """Everything the live check saw at once: `.lcb-policy.json`, `.lcb/scope.json`, `<git-dir>/lcb` and the 22
    paths of Claude Code's list that did not exist; then all gone again."""
    repo = _repo(tmp_path, with_policy=False)
    made = [
        _policy_placeholder(repo),
        _empty(repo / ".lcb" / "scope.json"),
        _empty(h.git_dir(repo) / "lcb"),
    ]
    (repo / ".claude").mkdir()
    made += [_empty(repo / rel) for rel in CLAUDE_PATHS]
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out
    rc, out = _pretool(repo, "hook-claude-pretool", "src/app.py")
    assert rc == 0 and _decision(out) == "none", out
    assert _stop(repo) == (0, {})
    for path in made:
        path.unlink()
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out


# --- With a policy: an empty file at each of its exact paths that does not exist is not a change ---------------


@pytest.mark.parametrize("mode", MODES)
def test_run_goes_on_over_the_policy_paths(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    _policy_paths(repo, mode)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), "an empty file at a missing protected path is not a change"


def test_a_recorded_scope_and_its_receipt_stay_good_over_the_policy_paths(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _verified(repo)
    _policy_paths(repo)
    rc, out = _status(repo)
    assert (rc, _step(out)) == (0, CLAIM), out
    for mode in ("cli", "ci"):
        rc, out = h.lcb(repo, "guard", "--mode", mode)
        assert rc == 0 and h.violation_codes(out) == set(), out
    rc, shown = h.lcb(repo, "scope", "show")
    assert rc == 0 and not shown.get("tampered"), shown


@pytest.mark.parametrize("hook", ["hook-claude-stop", "hook-zcode-stop"])
def test_the_stop_hooks_let_the_agent_stop_over_the_policy_paths(tmp_path: Path, hook: str) -> None:
    repo = _repo(tmp_path, run=False)
    _verified(repo)
    assert _stop(repo, hook) == (0, {})
    _policy_paths(repo)
    assert _stop(repo, hook) == (0, {})


def test_triage_takes_its_lane_over_the_policy_paths(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    _policy_paths(repo)
    rc, out = _triage(repo)
    assert rc == 0 and out.get("lane") == "direct", out


def test_the_pretool_hook_still_denies_a_write_there(tmp_path: Path) -> None:
    """The file is invisible as a change, not as a protected path: a write to it is still denied."""
    repo = _repo(tmp_path, run=False)
    _verified(repo)
    _policy_paths(repo)
    rc, out = _pretool(repo, "hook-claude-pretool", "config/secret.json")
    assert rc == 0 and _decision(out) == "deny", out


# --- Nothing else changes -------------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["one_byte", "symlink", "hard_link", "in_a_subdirectory"])
def test_anything_else_at_the_policy_file_is_still_a_change(tmp_path: Path, kind: str) -> None:
    """Only an empty single-link regular file at the top of the repository is left out."""
    repo = _repo(tmp_path, with_policy=False)
    path = repo / ".lcb-policy.json"
    if kind == "one_byte":
        path.write_bytes(b"\n")
    elif kind == "symlink":
        path.symlink_to("src/__init__.py")  # a tracked empty file
    elif kind == "hard_link":
        path.write_bytes(b"")
        os.link(path, repo / ".lcb" / "second-name")  # the second name is in excluded state
    else:
        _empty(repo / "src" / ".lcb-policy.json")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


@pytest.mark.parametrize(
    "rel",
    [
        "migrations/002.sql",  # below a protected directory that exists
        "deploy.txt",  # a name that only starts with a protected one
        "config/secret.json.bak",
        "tests/test_other.py",
    ],
)
def test_an_empty_file_beside_or_below_a_policy_path_is_still_a_change(tmp_path: Path, rel: str) -> None:
    repo = _repo(tmp_path)
    _empty(repo / rel)
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


def test_a_path_a_glob_matches_is_still_a_change(tmp_path: Path) -> None:
    """The profile denies a glob only by the tracked files it matches, which exist: no mount point is left for a
    new name, so an empty one is a change."""
    repo = _repo(tmp_path, policy={"protected_paths": ["config/*.json"]})
    _empty(repo / "config" / "secret.json")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


def test_the_policy_at_head_decides(tmp_path: Path) -> None:
    """A path dropped from the policy in a later commit is no longer one of the profile's."""
    repo = _repo(tmp_path, run=False)
    data = h.policy(**{**MISSING, "protected_paths": ["migrations/**"]})
    (repo / ".lcb-policy.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    h.commit_all(repo, "drop the missing protected paths")
    h.start_run(repo, tmp_path)
    _empty(repo / "LICENSE")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


def test_an_emptied_tracked_file_at_a_policy_path_is_still_a_change(tmp_path: Path) -> None:
    """Only untracked paths can be mount points: the sandbox binds over an existing file instead."""
    repo = _repo(tmp_path)
    (repo / "tests" / "test_app.py").write_bytes(b"")
    rc, out = _status(repo)
    assert rc == 4 and out["next"] == CHANGED, out


def test_a_real_file_at_a_policy_path_is_still_reported(tmp_path: Path) -> None:
    repo = _repo(tmp_path, run=False)
    _verified(repo)
    (repo / "config" / "secret.json").write_text("{}\n", encoding="utf-8")
    rc, out = h.lcb(repo, "guard", "--mode", "cli")
    assert rc == 3 and h.violation_codes(out), out


# --- Docs -------------------------------------------------------------------------------------------------------


def test_the_readme_says_why() -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
