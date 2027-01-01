"""P7.U1: `ground --diff` leaves out the sandbox's mount points.

P2.U3, P6.U7 and P6.U8 taught the tree hash, triage and guard to leave out an untracked sandbox placeholder:
the `/dev/null` character device inside the sandbox, and on the host an empty single-link regular file at one of
Claude Code's protected names or at an exact path lcb's profile denies. `ground`'s untracked list (`ground
--diff`'s `changed_source_files` and the docs linked to them) uses the same predicate. Anything that is not
exactly such a file still counts. The other readers of this unit went with the `worktree` command.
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

SENTENCE = "`ground --diff` leaves out the same placeholders as the tree hash"
# P6.U8's fixture policy: these exact paths do not exist, each in a directory that does.
POLICY = {
    "protected_paths": ["migrations/**", "config/secret.json", "LICENSE", "deploy/", "vendor/**"],
    "locked_tests": ["tests/test_app.py", "tests/test_later.py"],
}
# Host-side mount points: a Claude Code name at the top, the same names nested in new directories (so git's
# default listing would show only `pkg/` and `.claude/`), and the policy's exact paths, a source file among them.
HOST = (".bash_profile", "pkg/.vscode", "pkg/.idea", ".claude/settings.local.json",
        "tests/test_later.py", "config/secret.json", "deploy")
MODES = [0o444, 0o644]
# Committed in the fixture: a doc with a stale mention. `ground --diff` reads it only when a changed source file
# sits below it (the ancestor README of `tests/test_later.py`), and then fails on the mention.
STALE_README = "# fixture\n\nSee `src/gone.py`.\n"


def _repo(tmp_path: Path, *, with_policy: bool = True, readme: str = "# fixture\n") -> Path:
    data = h.policy(**POLICY) if with_policy else None
    repo = h.make_repo(tmp_path, with_policy=data, extra_files={"config/app.toml": "x = 1\n", "README.md": readme})
    (repo / ".lcb").mkdir()  # as `sandbox-profile` leaves it (P2.U4)
    return repo


def _empty(path: Path, mode: int = 0o444) -> Path:
    """What the host sees at a denied path that does not exist while a sandboxed command runs."""
    assert not os.path.lexists(path), path
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    path.chmod(mode)
    return path


def _host(repo: Path, mode: int = 0o444, paths: tuple[str, ...] = HOST) -> list[Path]:
    return [_empty(repo / rel, mode) for rel in paths]


def _ground(repo: Path) -> tuple[int, dict[str, Any]]:
    rc, out = h.lcb(repo, "ground", "--diff", "HEAD")
    drift = out.get("diff_drift") or {}
    return rc, {"ok": out.get("ok"), "changed_source_files": drift.get("changed_source_files"),
                "linked_docs": drift.get("linked_docs")}


GROUND_CLEAN = {"ok": True, "changed_source_files": [], "linked_docs": []}


# --- The host form is not a change -------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_ground_diff_lists_no_host_placeholder(tmp_path: Path, mode: int) -> None:
    """Seen in the triage: an empty protected `ghost.py` showed up in `changed_source_files`."""
    repo = _repo(tmp_path)
    _host(repo, mode)
    assert _ground(repo) == (0, GROUND_CLEAN)


def test_ground_diff_does_not_fail_on_a_doc_a_placeholder_would_link(tmp_path: Path) -> None:
    """The observable failure: the placeholder `tests/test_later.py` linked the root README, whose stale mention
    then made `ground --diff` exit 3. Without placeholders nothing changed and nothing was checked."""
    repo = _repo(tmp_path, readme=STALE_README)
    assert _ground(repo) == (0, GROUND_CLEAN)
    _host(repo)
    assert _ground(repo) == (0, GROUND_CLEAN)


# --- The sandbox form (the `/dev/null` character device) is not a change either --------------------------------


def _sandbox_or_skip(tmp_path: Path) -> None:
    if not h.namespaces_work(tmp_path):
        pytest.skip("unprivileged user and mount namespaces (`unshare -rm`) are not available on this host")


def test_ground_diff_inside_the_sandbox(tmp_path: Path) -> None:
    repo = _repo(tmp_path, readme=STALE_README)
    _sandbox_or_skip(tmp_path)
    rc, out = h.lcb_with(repo, [repo / "tests" / "test_later.py", repo / ".claude" / "loop.md"],
                         "ground", "--diff", "HEAD")
    drift = out.get("diff_drift") or {}
    assert (rc, out.get("ok"), drift.get("changed_source_files"), drift.get("linked_docs")) == (0, True, [], []), out


# --- Anything else is still a change -------------------------------------------------------------------------------


def test_ground_diff_still_reports_a_real_source_file(tmp_path: Path) -> None:
    """A protected path with content, and an empty source file at a path nobody protects, are changes."""
    repo = _repo(tmp_path, readme=STALE_README)
    h.write(repo, "tests/test_later.py", "def test_later():\n    assert True\n")
    _empty(repo / "src" / "extra.py")
    rc, out = _ground(repo)
    assert out["changed_source_files"] == ["src/extra.py", "tests/test_later.py"], out
    assert "README.md" in out["linked_docs"] and (rc, out["ok"]) == (0, True), out


def test_the_policy_at_head_decides(tmp_path: Path) -> None:
    """A path a later commit drops from the policy is no longer a mount point: its empty file counts again."""
    repo = _repo(tmp_path)
    data = h.policy(**{**POLICY, "locked_tests": ["tests/test_app.py"]})
    h.write(repo, ".lcb-policy.json", json.dumps(data, indent=2) + "\n")
    h.commit_all(repo, "drop the missing locked test")
    _empty(repo / "tests" / "test_later.py")
    _rc, out = _ground(repo)
    assert out["changed_source_files"] == ["tests/test_later.py"], out


# --- Docs --------------------------------------------------------------------------------------------------------


def test_the_readme_says_so() -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
