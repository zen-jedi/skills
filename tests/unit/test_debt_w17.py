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


def _big_ignored_tree(repo: Path) -> None:
    """A git-ignored tree the size of a real `node_modules`: the hash must not walk it."""
    (repo / ".gitignore").write_text("node_modules/\n", encoding="utf-8")
    big = repo / "node_modules" / "pkg"
    big.mkdir(parents=True)
    for i in range(50):
        (big / f"m{i}.js").write_text("module.exports = 1\n", encoding="utf-8")


# --- review round 2: git's warning is the trigger AND the source of the refused paths ------------------


def _ls_files_env() -> dict[str, str]:
    """The environment `compute_tree_hash`'s untracked listing runs with (locale pinned for the trigger)."""
    return {"LC_ALL": "C", "LANGUAGE": ""}


def _unreadable(repo: Path, name: str) -> Path:
    d = repo / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "f.txt").write_text("x = 1\n", encoding="utf-8")
    os.chmod(d, 0)
    return d


def _gitlink_with_space(repo: Path, path: str) -> None:
    """A staged gitlink whose path contains a space (`git ls-files -s` separates path with a TAB, so the
    space is part of the name; round 1 parsed the line on spaces and read `a/b` for `x a/b`)."""
    sha = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    git_run(repo, "update-index", "--add", "--cacheinfo", f"160000,{sha},{path}")


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_a_gitlink_path_with_a_space_does_not_hide_the_real_unreadable_dir(
    tmp_path: Path, run_lcb: Runner
) -> None:
    """RED on a980006: `_gitlink_dirs` split `ls-files -s` output on spaces, so the gitlink `x a/b` was read
    as `a/b`; the walk pruned the unreadable regular directory `a/b`, `_walk_skips` dropped git's warning
    about it, and the hash bound an empty tree for what is inside it."""
    repo = _repo(tmp_path)
    _gitlink_with_space(repo, "x a/b")
    hidden = _unreadable(repo, "a/b")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path", err
        assert err.details["paths"] == ["a/b"], err.details
        assert "git cannot list what is inside a/b" in str(err), err
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_a_planted_empty_git_file_does_not_hide_the_unreadable_dir_inside(tmp_path: Path) -> None:
    """RED on a980006: a planted empty `foo/.git` file is not a nested repository, so git recurses into
    `foo` and warns about `foo/hidden`; the walk pruned `foo` (a `.git` entry) and `_walk_skips` dropped
    the warned path, so nothing was refused."""
    repo = _repo(tmp_path)
    (repo / "foo").mkdir()
    (repo / "foo" / ".git").write_text("", encoding="utf-8")
    hidden = _unreadable(repo, "foo/hidden")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        assert exc.value.code == "unstorable_path", exc.value
        assert exc.value.details["paths"] == ["foo/hidden"], exc.value.details
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_a_planted_empty_git_dir_does_not_hide_the_unreadable_dir_inside(tmp_path: Path) -> None:
    """Same as the file variant, with an empty `.git` directory planted beside the mode-000 directory."""
    repo = _repo(tmp_path)
    (repo / "foo" / ".git").mkdir(parents=True)
    hidden = _unreadable(repo, "foo/hidden")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        assert exc.value.code == "unstorable_path", exc.value
        assert exc.value.details["paths"] == ["foo/hidden"], exc.value.details
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_an_unreadable_dir_named_with_a_newline_is_refused(tmp_path: Path) -> None:
    """RED on a980006: git prints the path raw, so the warning line itself contains the newline and the
    line-by-line parser found neither the prefix nor the `'/': ` marker -> no trigger, no refusal."""
    repo = _repo(tmp_path)
    hidden = _unreadable(repo, "nl\ndir")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path", err
        assert err.details["paths"] == ["nl\ndir"], err.details
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_an_unreadable_dir_named_with_u2028_is_refused(tmp_path: Path) -> None:
    """RED on a980006: `str.splitlines` splits on U+2028, so the warning line was cut in two and the
    line-by-line parser never matched; the whole-text parse reads the name as it is."""
    repo = _repo(tmp_path)
    hidden = _unreadable(repo, "u\u2028dir")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path", err
        assert err.details["paths"] == ["u\u2028dir"], err.details
    finally:
        os.chmod(hidden, 0o755)


def test_a_real_submodule_prints_no_warning_and_the_hash_stands(tmp_path: Path) -> None:
    """Control: a real submodule is one gitlink entry; git prints no warning about it, no walk runs and
    the hash is exactly what it is without the submodule's contents."""
    repo = _repo(tmp_path)
    sub_src = tmp_path / "sub-src"
    sub_src.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(sub_src)], check=True)
    (sub_src / "s.txt").write_text("s\n", encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    subprocess.run(["git", "-C", str(sub_src), "add", "-A"], check=True, env=env, capture_output=True)
    subprocess.run(["git", "-C", str(sub_src), "-c", "user.email=s@e", "-c", "user.name=s", "commit", "-qm", "s"],
                   check=True, env=env, capture_output=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "protocol.file.allow=always", "submodule", "add", str(sub_src), "sub"],
        check=True, env=env, capture_output=True,
        cwd=str(repo),
    )
    listed = git_ops.run_git(
        repo, ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"],
        env=_ls_files_env(), check=True,
    )
    assert "could not open directory" not in listed.stderr, listed.stderr
    assert git_ops.compute_tree_hash(repo)


def test_a_gitlink_with_a_space_and_no_unreadable_dir_does_not_refuse(tmp_path: Path) -> None:
    """Control: the gitlink itself is storable (git stores the entry); only an unreadable directory that
    git reports makes the hash refuse."""
    repo = _repo(tmp_path)
    _gitlink_with_space(repo, "x a/b")
    assert git_ops.compute_tree_hash(repo)


def test_an_ordinary_tree_performs_no_walk_or_extra_git_call(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Control: git reports nothing it cannot open, so the hash runs no walk of the work tree (a JS/Rust
    repo's ignored `node_modules` would cost seconds per Stop hook) and no extra git call either."""
    repo = _repo(tmp_path)
    _big_ignored_tree(repo)

    def boom(*args: Any, **kwargs: Any) -> list[str]:
        raise AssertionError("the hash walked the work tree although git reported no unreadable directory")

    real_run_git = git_ops.run_git

    def no_gitlink_listing(repo_arg: Any, args: Any, **kwargs: Any) -> Any:  # type: ignore[no-untyped-def]
        if "ls-files" in args and "-s" in args:
            raise AssertionError("the hash listed gitlinks although git reported no unreadable directory")
        return real_run_git(repo_arg, args, **kwargs)

    monkeypatch.setattr(git_ops, "_walk_work_tree", boom)
    monkeypatch.setattr(git_ops, "run_git", no_gitlink_listing)
    assert git_ops.compute_tree_hash(repo)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_an_unreadable_root_lcb_git_warns_about_is_not_a_refusal(tmp_path: Path) -> None:
    """The only exemption: the hash excludes the root `.lcb` (string equality on the root-relative path),
    so git's warning about it is skipped exactly as the walk always pruned it."""
    repo = _repo(tmp_path)
    lcb = repo / ".lcb"
    lcb.mkdir()
    (lcb / "verify_receipt.json").write_text("{}\n", encoding="utf-8")
    os.chmod(lcb, 0)
    try:
        listed = subprocess.run(["git", "ls-files", "--others", "--exclude-standard"], cwd=repo, capture_output=True,
                                text=True, env={**os.environ, "LC_ALL": "C", "LANGUAGE": ""})
        assert "could not open directory '.lcb/'" in listed.stderr, listed.stderr  # the exemption is exercised
        assert git_ops.compute_tree_hash(repo)
    finally:
        os.chmod(lcb, 0o755)


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_an_unreadable_nested_lcb_is_refused(tmp_path: Path) -> None:
    """A nested `x/.lcb` is NOT the root `.lcb`: no prefix or substring match, so it is refused."""
    repo = _repo(tmp_path)
    hidden = _unreadable(repo, "x/.lcb")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        assert exc.value.code == "unstorable_path", exc.value
        assert exc.value.details["paths"] == ["x/.lcb"], exc.value.details
    finally:
        os.chmod(hidden, 0o755)


def test_a_warning_that_parses_to_nothing_refuses_generically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Fail closed: the trigger fired (the substring is there) but no path could be parsed — git's message
    was truncated or reworded — so the hash refuses with a generic refusal quoting git's stderr."""
    repo = _repo(tmp_path)
    real_run_git = git_ops.run_git
    bad = "warning: could not open directory 'somewhere-that-never-ends"

    def fake_run_git(repo_arg: Any, args: Any, **kwargs: Any) -> Any:  # type: ignore[no-untyped-def]
        res = real_run_git(repo_arg, args, **kwargs)
        if "ls-files" in args and "--others" in args:
            res.stderr = bad
        return res

    monkeypatch.setattr(git_ops, "run_git", fake_run_git)
    with pytest.raises(LcbError) as exc:
        git_ops.compute_tree_hash(repo)
    err = exc.value
    assert err.code == "unstorable_path", err
    assert "could not open directory" in str(err), err
    assert bad in str(err), err  # git's own words are quoted, truncated sensibly


@pytest.mark.skipif(ROOT, reason="root reads a mode-000 directory")
def test_the_unreadable_directory_wording_is_used_for_warned_paths(tmp_path: Path) -> None:
    """Finding 5: a path from git's warning gets the unreadable-directory text (the same one `verify` uses
    for a directory its walk cannot read), never the 'not a regular file' FIFO text."""
    repo = _repo(tmp_path)
    hidden = _unreadable(repo, "hidden")
    try:
        with pytest.raises(LcbError) as exc:
            git_ops.compute_tree_hash(repo)
        err = exc.value
        assert err.code == "unstorable_path" and err.details["paths"] == ["hidden"], err
        violation = err.details["violations"][0]
        assert "is a directory lcb cannot read" in violation["message"], violation
        assert "make it readable or remove it" in violation["next"], violation
        assert "not a regular file" not in violation["message"], violation
    finally:
        os.chmod(hidden, 0o755)


def test_an_unparsed_occurrence_beside_the_exempt_lcb_refuses_generically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3: the root `.lcb` warning parses, a second (truncated) one does not; the count of
    occurrences must exceed the parsed paths, so the hash refuses generically instead of going ahead."""
    repo = _repo(tmp_path)
    real_run_git = git_ops.run_git
    bad = ("warning: could not open directory '.lcb/': Permission denied\n"
           "warning: could not open directory 'x")

    def fake_run_git(repo_arg: Any, args: Any, **kwargs: Any) -> Any:  # type: ignore[no-untyped-def]
        res = real_run_git(repo_arg, args, **kwargs)
        if "ls-files" in args and "--others" in args:
            res.stderr = bad
        return res

    monkeypatch.setattr(git_ops, "run_git", fake_run_git)
    with pytest.raises(LcbError) as exc:
        git_ops.compute_tree_hash(repo)
    assert exc.value.code == "unstorable_path", exc.value
    assert "could not open directory 'x" in str(exc.value), exc.value


def test_a_warned_path_that_lstat_cannot_confirm_still_gets_the_unreadable_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Review round 3: a warned path is named with the unreadable-directory text even when the disk no
    longer shows it as one (a race, or a non-UTF-8 name decoded with replacement characters)."""
    repo = _repo(tmp_path)
    real_run_git = git_ops.run_git

    def fake_run_git(repo_arg: Any, args: Any, **kwargs: Any) -> Any:  # type: ignore[no-untyped-def]
        res = real_run_git(repo_arg, args, **kwargs)
        if "ls-files" in args and "--others" in args:
            res.stderr = "warning: could not open directory '\ufffdd/': Permission denied\n"
        return res

    monkeypatch.setattr(git_ops, "run_git", fake_run_git)
    with pytest.raises(LcbError) as exc:
        git_ops.compute_tree_hash(repo)
    violation = exc.value.details["violations"][0]
    assert "is a directory lcb cannot read" in violation["message"], violation
    assert "not a regular file" not in violation["message"], violation
