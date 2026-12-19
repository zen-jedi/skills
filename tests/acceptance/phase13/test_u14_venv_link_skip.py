"""P13.U14 (FOLLOWUPS line 325): the venv-skip test runs on the repository path where the walk meets the
directory, so debt-w3's symlink-following walk and P13.U10's ignored-virtualenv skip settle together.

Since debt-w3 the sourceless-bytecode walk (`ci_guard._sourceless_bytecode`) follows in-tree directory
symlinks (`followlinks=True`) so bytecode planted behind a link is found, and it calls `git_ops._ignored`
for unreadable directories. The P13.U10 spec still says "Symlinks are never descended into" and "never asks
git about ignored files", so the two rules clash: a link `src/pkg -> ../.venv/hidden` whose target is an
ignored virtualenv (planted `pyvenv.cfg` + `__init__.pyc`) is not reported, because the walk tests the
*resolved* path (inside the ignored `.venv/`) instead of the repository path where it met the link.

After P13.U14 the skip test runs on the repository path where the walk meets the directory: a link is a
non-ignored directory, so it is walked and the `.pyc` behind it is reported as `sourceless_bytecode`, while
an ignored virtualenv met by its own repository path is still skipped. The special-file walk
(`git_ops.unstorable_in_tree`) still never follows links, unchanged.

Behavioral: the public `verify` and `guard --mode ci --run-verify` commands as subprocesses on synthetic
repos. Planted (red before P13.U14): a non-ignored in-tree link to an ignored virtualenv holding a planted
`pyvenv.cfg` and `__init__.pyc` — through `verify` and through CI, for a target ignored by `.gitignore` and
for one ignored by `<git-dir>/info/exclude`, and through a relative link as planted (which must be walked,
not reported as a link that leaves the repository). Controls (green before and after): an ignored virtualenv
met by its own repository path is skipped, a link to a virtualenv outside the tree is neither walked nor
reported (the out-of-tree virtualenv exemption), a link that leaves the repository is reported (debt-w3),
and a non-ignored virtualenv holding a `.pyc` is reported (P13.U10).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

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


def _plant_venv(venv: Path) -> None:
    venv.mkdir(parents=True, exist_ok=True)
    (venv / "pyvenv.cfg").write_text(CFG, encoding="utf-8")


# --- planted: a link to an ignored virtualenv is walked (sourceless_bytecode) ------------------------------


def test_a_link_to_an_ignored_virtualenv_is_walked(tmp_path: Path) -> None:
    """The case of FOLLOWUPS line 325: `src/pkg -> ../.venv/hidden` with `.venv/` ignored and a planted
    `pyvenv.cfg` + `__init__.pyc` behind the link. The walk meets `src/pkg` (a non-ignored repository
    path), so it is walked and the `.pyc` is reported; testing the resolved path (inside the ignored
    `.venv/`) hides it today."""
    repo = _repo(tmp_path, ignore=".venv/\n")
    marker = _marker(repo)
    _plant_venv(repo / ".venv" / "hidden")
    (repo / ".venv" / "hidden" / "__init__.pyc").write_bytes(b"\0")
    (repo / "src" / "pkg").symlink_to(repo / ".venv" / "hidden", target_is_directory=True)
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["src/pkg/__init__.pyc"])


def test_ci_walks_a_link_to_an_ignored_virtualenv(tmp_path: Path) -> None:
    """The same link in CI: one `sourceless_bytecode` violation at the repository path behind the link."""
    repo = _repo(tmp_path, ignore=".venv/\n")
    base = git(repo, "rev-parse", "HEAD")
    _plant_venv(repo / ".venv" / "hidden")
    (repo / ".venv" / "hidden" / "__init__.pyc").write_bytes(b"\0")
    (repo / "src" / "pkg").symlink_to(repo / ".venv" / "hidden", target_is_directory=True)
    rc, out = lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify", home=tmp_path / "home")
    assert rc == 3, out
    found = [v for v in out.get("violations", []) if v.get("code") == "sourceless_bytecode"]
    assert [v.get("path") for v in found] == ["src/pkg/__init__.pyc"], out


def test_a_link_to_an_ignored_virtualenv_named_by_info_exclude_is_walked(tmp_path: Path) -> None:
    """The skip test uses the repository path, so it also holds when the target is ignored by
    `<git-dir>/info/exclude` instead of a tracked `.gitignore`."""
    repo = _repo(tmp_path)
    exclude = repo / ".git" / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    exclude.write_text("/.venv/\n", encoding="utf-8")
    marker = _marker(repo)
    _plant_venv(repo / ".venv" / "hidden")
    (repo / ".venv" / "hidden" / "__init__.pyc").write_bytes(b"\0")
    (repo / "src" / "pkg").symlink_to(repo / ".venv" / "hidden", target_is_directory=True)
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["src/pkg/__init__.pyc"])


def test_a_link_to_an_ignored_virtualenv_is_not_reported_as_a_leaving_link(tmp_path: Path) -> None:
    """The walk must not fall back to reporting the link itself (debt-w3's rule for links that leave the
    repository): this one stays inside, and the bytecode behind it is the finding."""
    repo = _repo(tmp_path, ignore=".venv/\n")
    marker = _marker(repo)
    _plant_venv(repo / ".venv" / "hidden")
    (repo / ".venv" / "hidden" / "__init__.pyc").write_bytes(b"\0")
    (repo / "src" / "pkg").symlink_to("../.venv/hidden", target_is_directory=True)  # as FOLLOWUPS 325 describes
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["src/pkg/__init__.pyc"])


# --- controls (green before and after P13.U14) -------------------------------------------------------------


def test_an_ignored_virtualenv_met_by_its_own_path_is_still_skipped(tmp_path: Path) -> None:
    """P13.U10's intent: an ignored virtualenv the walk meets by its own repository path (no link) keeps
    its exemption, FIFO and vendored `.pyc` included."""
    repo = _repo(tmp_path, ignore=".venv/\n")
    _marker(repo)
    venv = repo / ".venv"
    _plant_venv(venv)
    os.mkfifo(venv / "pipe")
    (venv / "lib").mkdir()
    (venv / "lib" / "vendored.pyc").write_bytes(b"\0")
    rc, out = _verify(repo)
    assert rc == 0, out
    assert out.get("passed") is True and _receipt(repo).is_file(), out


def test_a_link_to_an_outside_virtualenv_is_not_walked_by_the_special_file_walk(tmp_path: Path) -> None:
    """The special-file walk (`unstorable_in_tree`) still never follows links: a FIFO behind an in-tree
    link to a virtualenv outside the repository is neither walked nor reported."""
    repo = _repo(tmp_path)
    outside = tmp_path / "outside-venv"
    _plant_venv(outside)
    os.mkfifo(outside / "pipe")
    (outside / "mod.pyc").write_bytes(b"\0")
    (repo / "src" / "pkg").symlink_to(outside, target_is_directory=True)
    rc, out = _verify(repo)
    assert rc == 0, out
    assert out.get("passed") is True, out


def test_a_link_that_leaves_the_repository_is_reported_by_the_bytecode_walk(tmp_path: Path) -> None:
    """debt-w3's protection stays: a directory link resolving outside the repository root is reported
    instead of walked, so a foreign tree cannot hide bytecode behind a link."""
    repo = _repo(tmp_path)
    marker = _marker(repo)
    outside = tmp_path / "outside-tree"
    outside.mkdir()
    (outside / "mod.pyc").write_bytes(b"\0")
    (repo / "src" / "pkg").symlink_to(outside, target_is_directory=True)
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["src/pkg"])


def test_a_non_ignored_virtualenv_holding_bytecode_is_reported(tmp_path: Path) -> None:
    """P13.U10's own rule stays: a virtualenv that is not ignored is walked, so a `.pyc` in it is
    reported even without any link."""
    repo = _repo(tmp_path)
    marker = _marker(repo)
    _plant_venv(repo / "env")
    (repo / "env" / "__init__.pyc").write_bytes(b"\0")
    rc, out = _verify(repo)
    _refused(repo, marker, rc, out, "sourceless_bytecode", ["env/__init__.pyc"])
