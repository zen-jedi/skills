"""debt-w17: FOLLOWUPS 121 (the tree hash misses untracked files inside a directory lcb cannot read)
and 124 (on a squashing file system the second pass accepts the non-0755 `.lcb` lcb just made).

Line 121: git warns and moves on when it cannot open a work-tree directory, so `compute_tree_hash`'s
untracked list never names anything inside it and the hash silently binds an empty tree there, while
`verify`'s walk (`unstorable_in_tree`) already refuses the directory with `unstorable_path`. The hash
now refuses it the same way (same reason code, same per-path text), unless git ignores it; a FIFO git
never lists is still none of the hash's business (only `verify`'s walk refuses that, P2.U3).

Line 124: `_mkdir_0755` made `.lcb`, `made.st_uid != os.geteuid()` (a squashing NFS/vfat mount) skipped
the chmod, and the second loop pass accepted the directory without checking its mode. The second pass now
refuses with `_refuse_lcb_mode` when it finds the very directory lcb made (same dev/ino) with a mode
other than 0755; a `.lcb` that existed before the call, or was swapped in for another one, is still
accepted unchanged (docs/specs/phase-2.md, P2.U4)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import git_ops, sandbox
from lib.git_ops import LcbError

Runner = Callable[..., subprocess.CompletedProcess[str]]

POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["true"]],
    "ci_commands": [["true"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}

ROOT = getattr(os, "geteuid", lambda: 1)() == 0


def _repo(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    return init_git_repo(
        tmp_path / "repo",
        files={
            "src/app.py": "x = 1\n",
            "tests/test_app.py": "def test_f():\n    assert True\n",
            ".lcb-policy.json": json.dumps(POLICY) + "\n",
            **(files or {}),
        },
    )


# --- FOLLOWUPS 121: the tree hash must refuse a directory lcb cannot read ------------------------------


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_the_tree_hash_refuses_an_unreadable_directory(tmp_path: Path) -> None:
    """A regular file inside a chmod-000 directory used to hash as an empty tree: git warns and never
    lists it, so no untracked path reached the refusal. The hash now refuses the directory itself."""
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path", err
        assert err.details["paths"] == ["hidden"], err.details
        assert "git cannot list what is inside hidden" in str(err), err
        violation = err.details["violations"][0]
        assert violation["path"] == "hidden", violation
        assert "is a directory lcb cannot read" in violation["message"], violation
        assert "make it readable or remove it" in violation["next"], violation
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_the_tree_hash_refuses_a_nested_unreadable_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    hidden = repo / "src" / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        assert exc.value.code == "unstorable_path", exc.value
        assert exc.value.details["paths"] == ["src/hidden"], exc.value.details
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_an_unreadable_directory_git_ignores_does_not_refuse_the_hash(tmp_path: Path) -> None:
    """The refusal is bounded by git's ignore rules, exactly as `verify`'s walk (`unstorable_in_tree`)."""
    repo = _repo(tmp_path, {".gitignore": "hidden/\n"})
    hidden = repo / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        assert git_ops.compute_tree_hash(repo), "an ignored directory is not the hash's business"
    finally:
        os.chmod(hidden, 0o755)


def test_a_fifo_git_never_lists_still_does_not_refuse_the_hash(tmp_path: Path) -> None:
    """Only the unreadable-directory gap is closed: a FIFO git never lists stays between `verify`'s walk
    (which refuses it) and the hash (which never did, P2.U3 pins that split)."""
    repo = _repo(tmp_path)
    os.mkfifo(repo / "src" / "pipe")
    assert git_ops.compute_tree_hash(repo), "the hash must keep refusing only what git lists"


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_guard_refuses_an_unreadable_directory_through_the_tree_hash(tmp_path: Path, run_lcb: Runner) -> None:
    """The guard's own hash (here CI without a scope, which hashes the tree for its payload) refuses too,
    with the same code and paths `verify`'s walk would report."""
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
        res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base)
        assert res.returncode == 3, res.stderr
        out = json.loads(res.stdout)
        assert out["code"] == "unstorable_path", out
        assert out["details"]["paths"] == ["hidden"], out
    finally:
        os.chmod(hidden, 0o755)


# --- FOLLOWUPS 124: the second pass must not accept the non-0755 `.lcb` lcb just made ------------------


def test_a_squashing_fs_dir_lcb_made_is_refused_not_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`made.st_uid != os.geteuid()` (root-squash NFS, vfat) skips the chmod; the second pass used to
    accept the directory unchecked. It now refuses it with the mode refusal and removes the directory."""
    repo = _repo(tmp_path)
    real_mkdir, real_geteuid = os.mkdir, os.geteuid

    def mkdir_0700(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, 0o700)  # the mount ignores the mode the mkdir asked for

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700)
    monkeypatch.setattr(sandbox.os, "geteuid", lambda: real_geteuid() + 1)  # the dir's owner is not "us"
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path", exc.value
    assert "could not give it mode 0755" in str(exc.value), exc.value
    assert "0700" in str(exc.value), exc.value
    assert not os.path.lexists(repo / ".lcb"), "the refused directory must not stay behind"


def test_a_squashing_fs_dir_lcb_made_with_mode_0755_is_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The uid mismatch alone refuses nothing: the directory lcb made is 0755, so the second pass takes it."""
    repo = _repo(tmp_path)
    real_geteuid = os.geteuid
    monkeypatch.setattr(sandbox.os, "geteuid", lambda: real_geteuid() + 1)
    sandbox.build_profile(repo)
    st = os.lstat(repo / ".lcb")
    assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755, oct(st.st_mode)


def test_a_lcb_dir_that_existed_before_the_call_is_still_accepted(tmp_path: Path) -> None:
    """Pinned by docs/specs/phase-2.md P2.U4: an existing `.lcb` directory is left exactly as it is,
    0700 included; only a directory lcb itself made in this call is mode-checked."""
    repo = _repo(tmp_path)
    (repo / ".lcb").mkdir(mode=0o700)
    sandbox.build_profile(repo)
    st = os.lstat(repo / ".lcb")
    assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o700, oct(st.st_mode)


def test_a_replacement_after_the_mkdir_is_still_accepted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal looks at the dev/ino lcb recorded, not just the mode: an empty non-0755 directory
    swapped in for the one lcb made is someone else's and is accepted, as before."""
    repo = _repo(tmp_path)
    real_mkdir, real_lstat, real_geteuid = os.mkdir, os.lstat, os.geteuid
    swapped: list[bool] = []
    hits: list[bool] = []

    def mkdir_0700(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, 0o700)

    def lstat_then_swap(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:  # type: ignore[no-untyped-def]
        st = real_lstat(path, *args, **kwargs)
        if Path(path) == repo / ".lcb":
            hits.append(True)
            if len(hits) == 2 and not swapped:  # `made` was taken: swap before the second pass looks
                swapped.append(True)
                os.rename(repo / ".lcb", repo / "lcb-ours")
                real_mkdir(repo / ".lcb", 0o700)  # empty, non-0755, not lcb's
                st = real_lstat(path, *args, **kwargs)
        return st

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700)
    monkeypatch.setattr(sandbox.os, "lstat", lstat_then_swap)
    monkeypatch.setattr(sandbox.os, "geteuid", lambda: real_geteuid() + 1)
    sandbox.build_profile(repo)  # the replacement is accepted: no refusal
    assert swapped, "the swap must happen between `made` and the second pass"
    assert os.path.isdir(repo / ".lcb") and stat.S_IMODE(os.lstat(repo / ".lcb").st_mode) == 0o700
    assert os.path.isdir(repo / "lcb-ours"), "lcb's own directory was renamed away, not refused"


def test_a_second_profile_after_a_squashing_fs_refusal_starts_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The refusal removes the directory lcb made, so the next run (on a file system that behaves) makes
    a 0755 one instead of accepting the leftover."""
    repo = _repo(tmp_path)
    real_mkdir, real_geteuid = os.mkdir, os.geteuid
    refused = {"yes": False}

    def mkdir_0700_once(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, 0o700 if not refused["yes"] else mode)
        if Path(path) == repo / ".lcb" and not refused["yes"]:
            refused["yes"] = True

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700_once)
    monkeypatch.setattr(sandbox.os, "geteuid", lambda: real_geteuid() + 1)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path", exc.value
    assert not os.path.lexists(repo / ".lcb"), "the refused directory must not stay"
    monkeypatch.undo()
    sandbox.build_profile(repo)
    st = os.lstat(repo / ".lcb")
    assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755, oct(st.st_mode)


# --- review round 1: git's own warning is the trigger, and submodules are not walked -------------------


def _big_ignored_tree(repo: Path) -> None:
    """A git-ignored tree the size of a real `node_modules`: the hash must not walk it."""
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    big = repo / "node_modules" / "pkg"
    big.mkdir(parents=True)
    for i in range(50):
        (big / f"m{i}.js").write_text("module.exports = 1\n", encoding="utf-8")


def test_a_tree_git_can_list_performs_no_walk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Git only opens directories it does not ignore, so when it reports no unreadable directory there is
    nothing to look for: the hash must not run a Python walk over the work tree (a JS or Rust repo's
    `node_modules`/`target` would cost seconds on every Stop hook)."""
    repo = _repo(tmp_path)
    _big_ignored_tree(repo)

    def boom(*args: Any, **kwargs: Any) -> list[str]:
        raise AssertionError("the hash walked the work tree although git reported no unreadable directory")

    monkeypatch.setattr(git_ops, "_walk_work_tree", boom)
    assert git_ops.compute_tree_hash(repo)


def test_git_pins_the_warning_text_the_trigger_parses(tmp_path: Path) -> None:
    """The trigger parses git's own wording, pinned by `LC_ALL=C`/`LANGUAGE=`; a translated or reworded
    message would silently stop triggering the check, so the exact line is asserted here."""
    repo = _repo(tmp_path)
    res = git_ops.run_git(
        repo,
        ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"],
        env={"LC_ALL": "C", "LANGUAGE": ""},
    )
    assert res.returncode == 0 and res.stderr == "", res.stderr


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_git_pins_the_warning_text_for_an_unreadable_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        res = git_ops.run_git(
            repo,
            ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"],
            env={"LC_ALL": "C", "LANGUAGE": ""},
        )
        assert res.returncode == 0, res.stderr
        assert "warning: could not open directory 'hidden/': Permission denied" in res.stderr, res.stderr
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_the_race_fallback_still_refuses_with_what_git_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Git could not open the directory but the walk finds nothing (it became readable in between, or the
    walk pruned it): the hash still refuses, naming the directory parsed from git's warning (fail closed)."""
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        monkeypatch.setattr(git_ops, "_walk_work_tree", lambda *a, **k: [])  # the race: nothing found
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path", err
        assert err.details["paths"] == ["hidden"], err.details
        assert "git cannot list what is inside hidden" in str(err), err
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_an_unreadable_lcb_git_warns_about_is_not_a_refusal(tmp_path: Path) -> None:
    """Git warns about an unignored unreadable `.lcb` too, but the hash never binds `.lcb` (the walk prunes
    it, as `verify`'s does): the trigger must not turn that warning into a refusal."""
    repo = _repo(tmp_path)
    lcb = repo / ".lcb"
    lcb.mkdir()
    (lcb / "verify_receipt.json").write_text("{}\n", encoding="utf-8")
    os.chmod(lcb, 0)
    try:
        assert git_ops.compute_tree_hash(repo)
    finally:
        os.chmod(lcb, 0o755)


def _nested_repo_with_unreadable_dir(repo: Path, name: str) -> None:
    nested = repo / name
    nested.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(nested)], check=True)
    (nested / "f.txt").write_text("x = 1\n", encoding="utf-8")
    hidden = nested / "hidden"
    hidden.mkdir()
    (hidden / "g.txt").write_text("x = 1\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-C", str(nested), "add", "-A"], check=True, env=env,
                   capture_output=True)
    subprocess.run(["git", "-C", str(nested), "-c", "user.email=n@e", "-c", "user.name=n", "commit", "-qm", "n"],
                   check=True, env=env, capture_output=True)
    os.chmod(hidden, 0)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_a_nested_repo_with_an_unreadable_dir_does_not_refuse_the_hash(tmp_path: Path) -> None:
    """Git never descends into a nested repository for `--others`, so it reports nothing about the mode-000
    directory inside it: no warning, no walk, no refusal — the parent's hash stores only the gitlink."""
    repo = _repo(tmp_path)
    _nested_repo_with_unreadable_dir(repo, "nested")
    try:
        assert git_ops.compute_tree_hash(repo)
    finally:
        os.chmod(repo / "nested" / "hidden", 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_a_triggered_walk_does_not_report_submodule_internals(tmp_path: Path) -> None:
    """A real unreadable directory triggers the walk; the walk must not then also report a submodule's (or
    nested clone's) internals — `git check-ignore` dies on them ("path is in submodule"), which would turn
    every hash into a refusal although the hash stores only the gitlink."""
    repo = _repo(tmp_path)
    _nested_repo_with_unreadable_dir(repo, "nested")
    hidden = repo / "hidden"
    hidden.mkdir()
    (hidden / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(hidden, 0)
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path", err
        assert err.details["paths"] == ["hidden"], err.details  # never "nested/hidden"
    finally:
        os.chmod(hidden, 0o755)
        os.chmod(repo / "nested" / "hidden", 0o755)
