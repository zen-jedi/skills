"""P7.U1: `worktree land-check`, `worktree status` and `ground --diff` leave out the sandbox's mount points.

P2.U3, P6.U7 and P6.U8 taught the tree hash, triage and guard to leave out an untracked sandbox placeholder:
the `/dev/null` character device inside the sandbox, and on the host an empty single-link regular file at one of
Claude Code's protected names or at an exact path lcb's profile denies. Two working-tree readers still counted
them: `worktree._count_dirty_excluding_lcb` (land-check's `dirty_worktree`, `worktree status`'s `dirty_count`)
and `ground`'s untracked list (`ground --diff`'s `changed_source_files` and the docs linked to them). So a
`land-check` that ran while a sandboxed command ran in that worktree failed closed with `dirty_worktree`.
Both now use the same predicate. Anything that is not exactly such a file still counts, and the dirty count
counts each untracked file, so a new directory can no longer hide what it holds behind one `dir/` entry.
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
    "`worktree land-check`, `worktree status` and `ground --diff` leave out the same placeholders as the tree "
    "hash, and the worktree dirty count counts each untracked file"
)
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
CLEAN = {"ok": True, "dirty_count": 0, "reasons": []}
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


def _land(repo: Path, path: Path | None = None) -> tuple[int, dict[str, Any]]:
    rc, out = h.lcb(repo, "worktree", "land-check", "--path", str(path or repo))
    out.pop("_stderr", None)
    return rc, {key: out.get(key) for key in ("ok", "dirty_count", "reasons")}


def _main_dirty_count(repo: Path) -> tuple[int, Any]:
    rc, out = h.lcb(repo, "worktree", "status")
    main = [w for w in out.get("worktrees", []) if w.get("is_main")]
    return rc, main[0].get("dirty_count") if len(main) == 1 else out


def _ground(repo: Path) -> tuple[int, dict[str, Any]]:
    rc, out = h.lcb(repo, "ground", "--diff", "HEAD")
    drift = out.get("diff_drift") or {}
    return rc, {"ok": out.get("ok"), "changed_source_files": drift.get("changed_source_files"),
                "linked_docs": drift.get("linked_docs")}


GROUND_CLEAN = {"ok": True, "changed_source_files": [], "linked_docs": []}


# --- The host form is not a change -------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_land_check_passes_over_the_host_placeholders(tmp_path: Path, mode: int) -> None:
    """Seen in the triage of main@043d579: an empty `.bash_profile` alone turned land-check from 0 into 3."""
    repo = _repo(tmp_path)
    assert _land(repo) == (0, CLEAN)
    _host(repo, mode)
    assert _land(repo) == (0, CLEAN), "a mount point is not a dirty file"


def test_land_check_passes_over_an_empty_policy_file_without_a_policy(tmp_path: Path) -> None:
    repo = _repo(tmp_path, with_policy=False)
    _host(repo, paths=(".lcb-policy.json", ".bashrc"))
    assert _land(repo) == (0, CLEAN)


@pytest.mark.parametrize("mode", MODES)
def test_worktree_status_counts_no_host_placeholder(tmp_path: Path, mode: int) -> None:
    repo = _repo(tmp_path)
    _host(repo, mode)
    assert _main_dirty_count(repo) == (0, 0)


def test_a_linked_worktree_lands_over_the_host_placeholders(tmp_path: Path) -> None:
    """The case the dirty count exists for: a worktree `lcb worktree create` made, checked before removal."""
    repo = _repo(tmp_path)
    rc, made = h.lcb(repo, "worktree", "create", "alpha")
    assert rc == 0, made
    wt = Path(made["path"])
    (wt / ".lcb").mkdir(exist_ok=True)
    _host(wt)
    assert _land(repo, wt) == (0, CLEAN)
    rc, out = h.lcb(repo, "worktree", "status", "--path", str(wt))
    assert rc == 0 and [w["dirty_count"] for w in out["worktrees"]] == [0], out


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


def test_land_check_and_status_inside_the_sandbox(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _sandbox_or_skip(tmp_path)
    binds = [repo / ".bash_profile", repo / "pkg" / ".vscode", repo / "tests" / "test_later.py"]
    rc, out = h.lcb_with(repo, binds, "worktree", "land-check", "--path", str(repo))
    assert (rc, out.get("ok"), out.get("dirty_count"), out.get("reasons")) == (0, True, 0, []), out
    rc, out = h.lcb_with(repo, binds, "worktree", "status")
    assert rc == 0 and [w["dirty_count"] for w in out["worktrees"] if w["is_main"]] == [0], out


def test_ground_diff_inside_the_sandbox(tmp_path: Path) -> None:
    repo = _repo(tmp_path, readme=STALE_README)
    _sandbox_or_skip(tmp_path)
    rc, out = h.lcb_with(repo, [repo / "tests" / "test_later.py", repo / ".claude" / "loop.md"],
                         "ground", "--diff", "HEAD")
    drift = out.get("diff_drift") or {}
    assert (rc, out.get("ok"), drift.get("changed_source_files"), drift.get("linked_docs")) == (0, True, [], []), out


# --- Anything else is still a change -------------------------------------------------------------------------------


def _make(repo: Path, kind: str) -> None:
    if kind == "one_byte_neighbour":  # a Claude Code name holding one byte
        (repo / ".bash_profile").write_bytes(b"\n")
    elif kind == "symlink":
        (repo / ".bash_profile").symlink_to("src/__init__.py")  # a tracked empty file
    elif kind == "hard_link":
        (repo / ".bash_profile").write_bytes(b"")
        os.link(repo / ".bash_profile", repo / ".lcb" / "second-name")  # the second name is in excluded state
    elif kind == "ordinary_empty_file":
        _empty(repo / "notes.txt")
    elif kind == "empty_init":  # owner decision 6 (phase 6): an empty `__init__.py` must stay visible
        _empty(repo / "pkg" / "m0" / "__init__.py")
    elif kind == "beside_a_policy_path":
        _empty(repo / "config" / "secret.json.bak")
    elif kind == "emptied_tracked_file":
        (repo / "src" / "app.py").write_bytes(b"")
    else:  # a new real file in the same new directory as two mount points
        _host(repo, paths=("pkg/.vscode", "pkg/.idea"))
        (repo / "pkg" / "real.py").write_text("x = 1\n", encoding="utf-8")


KINDS = ["one_byte_neighbour", "symlink", "hard_link", "ordinary_empty_file", "empty_init", "beside_a_policy_path",
         "emptied_tracked_file", "real_file_beside_placeholders"]


@pytest.mark.parametrize("kind", KINDS)
def test_anything_else_is_still_one_dirty_file(tmp_path: Path, kind: str) -> None:
    repo = _repo(tmp_path)
    _make(repo, kind)
    assert _land(repo) == (3, {"ok": False, "dirty_count": 1, "reasons": ["dirty_worktree"]})
    assert _main_dirty_count(repo) == (0, 1)


def test_the_dirty_count_counts_each_untracked_file(tmp_path: Path) -> None:
    """Git's default listing shows a new directory as one `dir/` entry; the count now sees each file in it."""
    repo = _repo(tmp_path)
    for rel in ("newpkg/a.py", "newpkg/b.py", "newpkg/sub/c.py"):
        h.write(repo, rel, "x = 1\n")
    assert _land(repo) == (3, {"ok": False, "dirty_count": 3, "reasons": ["dirty_worktree"]})
    assert _main_dirty_count(repo) == (0, 3)


def test_lcb_state_is_still_left_out_of_the_count(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    h.write(repo, ".lcb/notes.txt", "keep\n")
    h.write(repo, ".lcb/sub/more.txt", "keep\n")
    assert _land(repo) == (0, CLEAN)


def test_ground_diff_still_reports_a_real_source_file(tmp_path: Path) -> None:
    """A protected path with content, and an empty source file at a path nobody protects, are changes."""
    repo = _repo(tmp_path, readme=STALE_README)
    h.write(repo, "tests/test_later.py", "def test_later():\n    assert True\n")
    _empty(repo / "src" / "extra.py")
    rc, out = _ground(repo)
    assert out["changed_source_files"] == ["src/extra.py", "tests/test_later.py"], out
    assert "README.md" in out["linked_docs"] and (rc, out["ok"]) == (3, False), out


def test_the_policy_at_head_decides(tmp_path: Path) -> None:
    """A path a later commit drops from the policy is no longer a mount point: its empty file counts again."""
    repo = _repo(tmp_path)
    data = h.policy(**{**POLICY, "protected_paths": ["migrations/**"]})
    h.write(repo, ".lcb-policy.json", json.dumps(data, indent=2) + "\n")
    h.commit_all(repo, "drop the missing protected paths")
    _empty(repo / "LICENSE")
    assert _land(repo) == (3, {"ok": False, "dirty_count": 1, "reasons": ["dirty_worktree"]})


# --- Docs --------------------------------------------------------------------------------------------------------


def test_the_readme_says_so() -> None:
    text = " ".join((ROOT / "scripts" / "lib" / "README.md").read_text(encoding="utf-8").split())
    assert SENTENCE in text
