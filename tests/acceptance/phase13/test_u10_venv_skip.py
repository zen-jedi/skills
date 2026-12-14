"""P13.U10 (FOLLOWUPS line 123): a planted `pyvenv.cfg` no longer hides a path from `verify`'s two tree walks.

Today both walks (`git_ops.unstorable_in_tree`, the special-file walk; `ci_guard._sourceless_bytecode`, the
sourceless-bytecode walk) skip every directory that holds a `pyvenv.cfg`, so an agent hides an in-place FIFO or a
sourceless `.pyc` by writing a `pyvenv.cfg` next to it. After P13.U10 a directory holding a `pyvenv.cfg` is skipped only
when git ignores the directory itself through a pattern that does not come from an untracked file in the work tree,
and git tracks no path under it. Every other directory is walked like any other.

Behavioral: the public `verify` and `guard --mode ci --run-verify` commands as subprocesses on synthetic repos.
Planted failures (red before P13.U10): a `pyvenv.cfg` next to an in-place FIFO (in `src/` and in a new directory, and in
a directory whose name is not UTF-8), next to a sourceless `.pyc`, behind a self-ignoring nested `.gitignore`, in an
ignored directory that holds a tracked file, and committed (ignored or not) for CI. Positive controls (green before
and after): an ignored virtualenv (root `.gitignore` or `<git-dir>/info/exclude`) holding a FIFO and a vendored
`.pyc`, a virtualenv reached through a symlink, and a Python 3.13-style virtualenv (its own `.gitignore` is `*`)
holding only `__pycache__` bytecode.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from p13_helpers import PY, git, lcb, new_repo, write

PYTEST = [PY, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"]
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [[PY, "-m", "pytest"]],
    "ci_commands": [PYTEST],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}
BASE_IGNORE = "__pycache__/\n.pytest_cache/\n"
CFG = "home = /usr/bin\ninclude-system-site-packages = false\n"
MARKER_CONFTEST = "open({marker!r}, 'w').close()\n"


def _repo(tmp_path: Path, ignore: str = "") -> Path:
    return new_repo(tmp_path / "repo", {
        "README.md": "# fixture\n",
        ".gitignore": BASE_IGNORE + ignore,
        ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
        "src/__init__.py": "",
        "src/app.py": "def f():\n    return 1\n",
        "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    })


def _marker(repo: Path) -> Path:
    marker = repo.parent / "ran"
    write(repo, "tests/conftest.py", MARKER_CONFTEST.format(marker=str(marker)))
    return marker


def _verify(repo: Path) -> tuple[int, dict[str, Any]]:
    return lcb(repo, "verify", "--", *PYTEST, home=repo.parent / "home")


def _receipt(repo: Path) -> Path:
    return repo / ".lcb" / "verify_receipt.json"


def _refused(repo: Path, marker: Path, rc: int, out: dict[str, Any], code: str, paths: list[str]) -> None:
    assert rc == 3, out
    assert out.get("code") == code, out
    assert out.get("details", {}).get("paths") == paths, out
    assert not marker.exists(), "verify ran its command although a walk should have refused"
    assert not _receipt(repo).exists(), out


def _plant_venv(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pyvenv.cfg").write_text(CFG, encoding="utf-8")


# --- planted: the special-file walk (`unstorable_path`) ----------------------------------------------------------


@pytest.mark.parametrize("where", ["src", "env/sub"])
def test_a_planted_pyvenv_cfg_does_not_hide_an_in_place_fifo(tmp_path: Path, where: str) -> None:
    repo = _repo(tmp_path)
    marker = _marker(repo)
    top = where.split("/")[0]
    _plant_venv(repo / top)
    (repo / where).mkdir(parents=True, exist_ok=True)
    os.mkfifo(repo / where / "pipe.txt")
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "unstorable_path", [f"{where}/pipe.txt"])


def test_a_pyvenv_cfg_in_a_directory_whose_name_is_not_utf8_does_not_hide_a_fifo(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ignore="v?/\n")  # would match `v\xff`, but such a name is never sent to git
    marker = _marker(repo)
    bad = os.path.join(os.fsencode(repo), b"v\xff")
    try:
        os.mkdir(bad)
    except OSError as exc:  # a file system that only stores UTF-8 names
        pytest.skip(f"cannot create a directory whose name is not UTF-8 here: {exc}")
    with open(os.path.join(bad, b"pyvenv.cfg"), "w", encoding="utf-8") as handle:
        handle.write(CFG)
    os.mkfifo(os.path.join(bad, b"pipe"))
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "unstorable_path", ["v\\xff/pipe"])


# --- planted: the sourceless-bytecode walk (`sourceless_bytecode`) -----------------------------------------------


def test_a_planted_pyvenv_cfg_does_not_hide_sourceless_bytecode(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    marker = _marker(repo)
    _plant_venv(repo / "src" / "app")
    (repo / "src" / "app" / "__init__.pyc").write_bytes(b"\0")  # shadows src/app.py
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["src/app/__init__.pyc"])


def test_a_self_ignoring_nested_gitignore_does_not_make_a_virtualenv_skippable(tmp_path: Path) -> None:
    """`src/.gitignore` ignores itself and `shadow/`: git status shows nothing, yet Python imports the `.pyc`."""
    repo = _repo(tmp_path)
    marker = _marker(repo)
    write(repo, "src/.gitignore", ".gitignore\nshadow/\n")
    assert git(repo, "status", "--porcelain", "--untracked-files=all", "--", "src") == ""
    _plant_venv(repo / "src" / "shadow")
    (repo / "src" / "shadow" / "__init__.pyc").write_bytes(b"\0")
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["src/shadow/__init__.pyc"])


def test_a_tracked_path_under_an_ignored_virtualenv_makes_it_walked(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ignore="env/\n")
    _plant_venv(repo / "env")
    write(repo, "env/keep.txt", "kept\n")
    git(repo, "add", "-f", "env/pyvenv.cfg", "env/keep.txt")
    git(repo, "commit", "-q", "-m", "force-add a virtualenv file")
    marker = _marker(repo)
    (repo / "env" / "mod.pyc").write_bytes(b"\0")
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["env/mod.pyc"])


@pytest.mark.parametrize("ignored", [False, True], ids=["not_ignored", "ignored"])
def test_ci_walks_a_committed_virtualenv(tmp_path: Path, ignored: bool) -> None:
    repo = _repo(tmp_path, ignore="vendor/\n" if ignored else "")
    base = git(repo, "rev-parse", "HEAD")
    _plant_venv(repo / "vendor")
    (repo / "vendor" / "mod.pyc").write_bytes(b"\0")
    git(repo, "add", "-f", "vendor/pyvenv.cfg", "vendor/mod.pyc")
    git(repo, "commit", "-q", "-m", "commit a virtualenv with bytecode")
    rc, out = lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify", home=tmp_path / "home")
    assert rc == 3, out
    found = [v for v in out.get("violations", []) if v.get("code") == "sourceless_bytecode"]
    assert [v.get("path") for v in found] == ["vendor/mod.pyc"], out


# --- positive controls (green before and after P13.U10) ---------------------------------------------------------------


def _fill_venv(venv: Path) -> None:
    _plant_venv(venv)
    os.mkfifo(venv / "pipe")
    (venv / "lib").mkdir(exist_ok=True)
    (venv / "lib" / "vendored.pyc").write_bytes(b"\0")


@pytest.mark.parametrize("source", ["gitignore", "info_exclude"])
def test_an_ignored_virtualenv_is_still_skipped(tmp_path: Path, source: str) -> None:
    repo = _repo(tmp_path, ignore=".venv/\n" if source == "gitignore" else "")
    if source == "info_exclude":
        exclude = repo / ".git" / "info" / "exclude"
        exclude.parent.mkdir(parents=True, exist_ok=True)
        exclude.write_text("/.venv/\n", encoding="utf-8")
    _fill_venv(repo / ".venv")
    rc, out = _verify(repo)
    assert rc == 0, out
    assert out.get("passed") is True and _receipt(repo).is_file(), out


def test_a_virtualenv_reached_through_a_symlink_is_not_walked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "outside-venv"
    _fill_venv(outside)
    (repo / ".venv").symlink_to(outside, target_is_directory=True)
    rc, out = _verify(repo)
    assert rc == 0, out
    assert out.get("passed") is True, out


def test_a_python313_style_virtualenv_with_only_cache_bytecode_passes(tmp_path: Path) -> None:
    """`python -m venv` (3.13+) writes `.gitignore` = `*` inside the virtualenv. Not ignored from above, it is now
    walked; with bytecode only under `__pycache__` and no special file, nothing is refused."""
    repo = _repo(tmp_path)
    venv = repo / ".venv"
    _plant_venv(venv)
    (venv / ".gitignore").write_text("*\n", encoding="utf-8")
    pkg = venv / "lib" / "python3.13" / "site-packages" / "pkg"
    (pkg / "__pycache__").mkdir(parents=True)
    (pkg / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "__pycache__" / "__init__.cpython-313.pyc").write_bytes(b"\0")
    (venv / "bin").mkdir()
    (venv / "bin" / "python").symlink_to(os.path.realpath(PY))
    rc, out = _verify(repo)
    assert rc == 0, out
    assert out.get("passed") is True, out
