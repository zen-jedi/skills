"""P13.U10 (FOLLOWUPS line 123): a planted `pyvenv.cfg` does not hide a path from CI's sourceless-bytecode walk.

Before the unit the walk (`ci_guard._sourceless_bytecode`) skipped every directory that holds a `pyvenv.cfg`, so an
agent could hide a sourceless `.pyc` by writing a `pyvenv.cfg` next to it. A directory holding a `pyvenv.cfg` is
skipped only when git ignores the directory itself through a pattern that does not come from an untracked file in the
work tree, and git tracks no path under it. Every other directory is walked like any other.

Behavioral: the public `guard --mode ci --run-verify` command as a subprocess on synthetic repos. Planted failures (red
before P13.U10): a `pyvenv.cfg` next to a sourceless `.pyc`, behind a self-ignoring nested `.gitignore`, in an ignored
directory that holds a tracked file, and committed (ignored or not). Positive controls (green before and after): an
ignored virtualenv (root `.gitignore` or `<git-dir>/info/exclude`) holding a FIFO and a vendored `.pyc`, a virtualenv
reached through a symlink, and a Python 3.13-style virtualenv (its own `.gitignore` is `*`) holding only
`__pycache__` bytecode.

The unit also covered the special-file walk of `verify`, which went with that command (docs/adr/0004-what-stays.md).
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


def _repo(tmp_path: Path, ignore: str = "") -> Path:
    return new_repo(tmp_path / "repo", {
        "README.md": "# fixture\n",
        ".gitignore": BASE_IGNORE + ignore,
        ".lcb-policy.json": json.dumps(POLICY, indent=2) + "\n",
        "src/__init__.py": "",
        "src/app.py": "def f():\n    return 1\n",
        "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    })


def _ci(repo: Path, base: str = "HEAD") -> tuple[int, dict[str, Any]]:
    return lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify", home=repo.parent / "home")


def _refused(rc: int, out: dict[str, Any], paths: list[str]) -> None:
    assert rc == 3, out
    found = [v for v in out.get("violations", []) if v.get("code") == "sourceless_bytecode"]
    assert [v.get("path") for v in found] == paths, out


def _plant_venv(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "pyvenv.cfg").write_text(CFG, encoding="utf-8")


# --- planted: the sourceless-bytecode walk (`sourceless_bytecode`) -----------------------------------------------


def test_a_planted_pyvenv_cfg_does_not_hide_sourceless_bytecode(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    _plant_venv(repo / "src" / "app")
    (repo / "src" / "app" / "__init__.pyc").write_bytes(b"\0")  # shadows src/app.py
    rc, out = _ci(repo)
    _refused(rc, out, ["src/app/__init__.pyc"])


def test_a_self_ignoring_nested_gitignore_does_not_make_a_virtualenv_skippable(tmp_path: Path) -> None:
    """`src/.gitignore` ignores itself and `shadow/`: git status shows nothing, yet Python imports the `.pyc`."""
    repo = _repo(tmp_path)
    write(repo, "src/.gitignore", ".gitignore\nshadow/\n")
    assert git(repo, "status", "--porcelain", "--untracked-files=all", "--", "src") == ""
    _plant_venv(repo / "src" / "shadow")
    (repo / "src" / "shadow" / "__init__.pyc").write_bytes(b"\0")
    rc, out = _ci(repo)
    _refused(rc, out, ["src/shadow/__init__.pyc"])


def test_a_tracked_path_under_an_ignored_virtualenv_makes_it_walked(tmp_path: Path) -> None:
    repo = _repo(tmp_path, ignore="env/\n")
    _plant_venv(repo / "env")
    write(repo, "env/keep.txt", "kept\n")
    git(repo, "add", "-f", "env/pyvenv.cfg", "env/keep.txt")
    git(repo, "commit", "-q", "-m", "force-add a virtualenv file")
    (repo / "env" / "mod.pyc").write_bytes(b"\0")
    rc, out = _ci(repo)
    _refused(rc, out, ["env/mod.pyc"])


@pytest.mark.parametrize("ignored", [False, True], ids=["not_ignored", "ignored"])
def test_ci_walks_a_committed_virtualenv(tmp_path: Path, ignored: bool) -> None:
    repo = _repo(tmp_path, ignore="vendor/\n" if ignored else "")
    base = git(repo, "rev-parse", "HEAD")
    _plant_venv(repo / "vendor")
    (repo / "vendor" / "mod.pyc").write_bytes(b"\0")
    git(repo, "add", "-f", "vendor/pyvenv.cfg", "vendor/mod.pyc")
    git(repo, "commit", "-q", "-m", "commit a virtualenv with bytecode")
    rc, out = _ci(repo, base)
    _refused(rc, out, ["vendor/mod.pyc"])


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
    rc, out = _ci(repo)
    assert rc == 0 and out["tests_executed"] == 1, out


def test_a_virtualenv_reached_through_a_symlink_is_not_walked(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    outside = tmp_path / "outside-venv"
    _fill_venv(outside)
    (repo / ".venv").symlink_to(outside, target_is_directory=True)
    rc, out = _ci(repo)
    assert rc == 0 and out["tests_executed"] == 1, out


def test_a_python313_style_virtualenv_with_only_cache_bytecode_passes(tmp_path: Path) -> None:
    """`python -m venv` (3.13+) writes `.gitignore` = `*` inside the virtualenv. Not ignored from above, it is
    walked; with bytecode only under `__pycache__`, nothing is refused."""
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
    rc, out = _ci(repo)
    assert rc == 0 and out["tests_executed"] == 1, out
