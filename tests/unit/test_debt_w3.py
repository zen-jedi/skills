"""debt-w3: FOLLOWUPS 84 (bytecode through a symlinked directory), 121 (unreadable directories in
`verify`'s walk) and 124 (the `.lcb` directory lcb made and could not chmod, and the fallback message)."""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import ci_guard, git_ops, sandbox
from lib.git_ops import LcbError

Runner = Callable[..., subprocess.CompletedProcess[str]]
PY = sys.executable


POLICY = {
    "schema_version": "1.0",
    "verify_commands": [["true"]],
    "ci_commands": [["true"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}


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


def _plant_pyc(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\0")


# --- FOLLOWUPS 84: `_sourceless_bytecode` and directory symlinks ----------------------------------------


def test_a_pyc_reached_through_a_symlinked_directory_inside_the_tree_is_found(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _plant_pyc(repo / "real" / "pkg" / "__init__.pyc")
    (repo / "link").symlink_to("real", target_is_directory=True)
    assert ci_guard._sourceless_bytecode(repo) == ["link/pkg/__init__.pyc", "real/pkg/__init__.pyc"]


def test_a_pyc_reached_through_a_symlink_outside_the_tree_is_refused(tmp_path: Path) -> None:
    """A link that leaves the repository must not be walked (it could be an unbounded outside tree);
    the link itself is reported, as the diff would show it."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    _plant_pyc(outside / "pkg" / "__init__.pyc")
    (repo / "link").symlink_to(outside, target_is_directory=True)
    assert ci_guard._sourceless_bytecode(repo) == ["link"]


def test_a_symlink_loop_is_not_walked_forever(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "loop").symlink_to(".", target_is_directory=True)
    assert ci_guard._sourceless_bytecode(repo) == []


def test_a_pyc_through_a_venv_symlink_is_still_skipped(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {".gitignore": "realvenv/\n"})
    venv = repo / "realvenv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    _plant_pyc(venv / "lib" / "vendored.pyc")
    (repo / "link").symlink_to("realvenv", target_is_directory=True)
    assert ci_guard._sourceless_bytecode(repo) == []


def test_a_pyc_through_a_symlink_to_a_non_ignored_virtualenv_is_found(tmp_path: Path) -> None:
    # P13.U10: a `pyvenv.cfg` alone hides nothing; only a git-ignored venv keeps its exemption.
    repo = _repo(tmp_path)
    venv = repo / "realvenv"
    venv.mkdir()
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    _plant_pyc(venv / "lib" / "vendored.pyc")
    (repo / "link").symlink_to("realvenv", target_is_directory=True)
    # The directory itself is walked (nothing ignores it); the link to it is not walked, as the
    # acceptance control for a venv behind a symlink pins (a venv reached through a link keeps its
    # exemption however it is ignored), and the link itself is storable.
    assert ci_guard._sourceless_bytecode(repo) == ["realvenv/lib/vendored.pyc"]


def test_verify_refuses_bytecode_reached_through_a_symlinked_directory(
    tmp_path: Path, run_lcb: Runner
) -> None:
    repo = _repo(tmp_path)
    (repo / "linked").symlink_to("src", target_is_directory=True)
    _plant_pyc(repo / "linked" / "app.pyc")
    res = run_lcb("--repo", str(repo), "verify", "--", "true")
    assert res.returncode == 3, res.stderr
    out = json.loads(res.stdout)
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == ["linked/app.pyc", "src/app.pyc"], out


# --- FOLLOWUPS 121: `os.walk` must not skip an unreadable directory silently ---------------------------


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_the_walk_refuses_a_fifo_inside_an_unreadable_directory(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    os.mkfifo(hidden / "pipe")
    os.chmod(hidden, 0)
    try:
        found = git_ops.unstorable_in_tree(repo)
        assert found == ["hidden"], found
        err = git_ops.unstorable_error(found)  # what `verify` raises through
        assert err.code == "unstorable_path" and "hidden" in str(err), err
        assert err.details["paths"] == ["hidden"], err.details
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_an_unreadable_directory_git_ignores_is_not_a_refusal(tmp_path: Path) -> None:
    repo = _repo(tmp_path, {".gitignore": "hidden/\n"})
    hidden = repo / "hidden"
    hidden.mkdir()
    os.mkfifo(hidden / "pipe")
    os.chmod(hidden, 0)
    try:
        assert git_ops.unstorable_in_tree(repo) == []
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_verify_refuses_a_fifo_inside_an_unreadable_directory(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    hidden = repo / "hidden"
    hidden.mkdir()
    os.mkfifo(hidden / "pipe")
    os.chmod(hidden, 0)
    try:
        res = run_lcb("--repo", str(repo), "verify", "--", "true")
        assert res.returncode == 3, res.stderr
        out = json.loads(res.stdout)
        assert out["code"] == "unstorable_path", out
    finally:
        os.chmod(hidden, 0o755)


@pytest.mark.skipif(getattr(os, "geteuid", lambda: 1)() == 0, reason="root reads a mode-000 directory")
def test_ci_reports_an_unreadable_directory_before_running_any_command(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    hidden = repo / "hidden"
    hidden.mkdir()
    os.mkfifo(hidden / "pipe")
    os.chmod(hidden, 0)
    try:
        res = run_lcb("--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify")
        assert res.returncode == 3, res.stderr
        out = json.loads(res.stdout)
        assert ("unstorable_path", "hidden") in {(v["code"], v.get("path")) for v in out["violations"]}, out
    finally:
        os.chmod(hidden, 0o755)


# --- FOLLOWUPS 124: the `.lcb` directory lcb just made, and the final fallback message -----------------


def test_the_lcb_dir_lcb_made_and_could_not_chmod_is_removed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The refusal leaves no non-0755 `.lcb` behind that a second `sandbox-profile` would accept."""
    repo = _repo(tmp_path)
    real_mkdir = os.mkdir

    def mkdir_0700(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, mode)
        os.chmod(path, 0o700)

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700)
    monkeypatch.setattr(sandbox.os, "fchmod", lambda fd, mode: None)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path" and "0700" in str(exc.value), exc.value
    assert not os.path.lexists(repo / ".lcb"), "the directory lcb made must not stay behind"


def test_the_lcb_dir_lcb_made_is_removed_only_when_still_empty_and_its_own(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The removal checks the inode, not just emptiness: a directory swapped in after `made` is recorded
    (here inside the failing chmod, after the refusal is already decided) is never removed, even though
    the replacement is empty and non-0755."""
    repo = _repo(tmp_path)
    real_mkdir = os.mkdir
    swapped: list[bool] = []

    def mkdir_0700(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, 0o700)  # lcb's own directory, but not 0755: the refusal will fire

    def fchmod_then_swap(fd: int, mode: int) -> None:  # type: ignore[no-untyped-def]
        # Runs after `made` was taken and after the refusal was decided (mode still not 0755): swap in an
        # empty replacement now, so `_remove_lcb_dir_made` must catch the different dev/ino or it would
        # delete a directory lcb did not make.
        if not swapped:
            swapped.append(True)
            os.rename(repo / ".lcb", repo / "lcb-ours")
            real_mkdir(repo / ".lcb", 0o700)  # empty replacement: someone else's

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700)
    monkeypatch.setattr(sandbox.os, "fchmod", fchmod_then_swap)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path", exc.value
    assert swapped, "the swap must happen after `made` is recorded and the refusal decided"
    assert os.path.isdir(repo / ".lcb") and not (repo / ".lcb").is_symlink()
    assert os.listdir(repo / ".lcb") == [], "someone else's (empty) replacement directory stays"
    assert os.path.isdir(repo / "lcb-ours"), "lcb's own directory was renamed away, not deleted"


def test_a_lcb_dir_that_vanishes_before_the_chmod_names_the_race(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The final fallback message is true: the path was removed or replaced during creation, not 'not a directory'."""
    repo = _repo(tmp_path)
    real_mkdir = os.mkdir
    removed = {"n": 0}

    def mkdir_then_remove(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, mode)
        if Path(path) == repo / ".lcb":
            removed["n"] += 1
            os.rmdir(path)

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_then_remove)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert removed["n"] == 2, removed  # both loop passes raced; the fallback names it
    assert exc.value.code == "invalid_path", exc.value
    assert "removed or replaced during creation" in str(exc.value), exc.value
    assert "not a directory" not in str(exc.value), exc.value


def test_a_second_profile_after_a_mode_refusal_does_not_accept_the_leftover_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the refusal nothing non-0755 is left, so the next `build_profile` makes `.lcb` again (0755)."""
    repo = _repo(tmp_path)
    real_mkdir = os.mkdir
    refused = {"yes": False}

    def mkdir_0700_once(path: Any, mode: int = 0o777) -> None:  # type: ignore[no-untyped-def]
        real_mkdir(path, mode)
        if Path(path) == repo / ".lcb" and not refused["yes"]:
            refused["yes"] = True
            os.chmod(path, 0o700)

    monkeypatch.setattr(sandbox.os, "mkdir", mkdir_0700_once)
    monkeypatch.setattr(sandbox.os, "fchmod", lambda fd, mode: None)
    with pytest.raises(LcbError) as exc:
        sandbox.build_profile(repo)
    assert exc.value.code == "invalid_path", exc.value
    assert not os.path.lexists(repo / ".lcb"), "the refused directory must not stay"
    monkeypatch.undo()
    sandbox.build_profile(repo)  # the next run starts from a clean slate
    st = os.lstat(repo / ".lcb")
    assert stat.S_ISDIR(st.st_mode) and stat.S_IMODE(st.st_mode) == 0o755, oct(st.st_mode)
