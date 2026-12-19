"""Unit tests for P1.U4: `verify` and `guard --mode ci --run-verify` never run bytecode from the tree.

An unchecked-hash `.pyc` is never compared with its source, so it survives a fresh CI checkout,
unlike a timestamp `.pyc` (covered by the acceptance file).
"""

from __future__ import annotations

import importlib.util
import json
import os
import py_compile
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from conftest import git_run, init_git_repo
from lib import ci_guard, git_ops
from lib.policy import POLICY_PATH

Runner = Callable[..., subprocess.CompletedProcess[str]]
PYTEST = [sys.executable, "-m", "pytest"]
ISOLATED = [sys.executable, "-I", "-m", "pytest"]
GOOD = "def f():\n    return 1\n"
BAD = "def f():\n    return 9\n"
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [PYTEST, ISOLATED],
    "ci_commands": [[*PYTEST, "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}


def _repo(tmp_path: Path) -> Path:
    files = {
        ".gitignore": "__pycache__/\n",
        "conftest.py": "",  # puts the repo root on sys.path, so `python -I -m pytest` can import src
        POLICY_PATH: json.dumps(POLICY) + "\n",
        "src/__init__.py": "",
        "src/app.py": GOOD,
        "tests/test_app.py": "from src.app import f\n\n\ndef test_f():\n    assert f() == 1\n",
    }
    return init_git_repo(tmp_path / "repo", files=files).resolve()


def _unchecked_pyc(src: Path, cfile: Path) -> None:
    """Compile `src` as it is now into `cfile`, which Python then loads whatever `src` later says."""
    cfile.parent.mkdir(parents=True, exist_ok=True)
    py_compile.compile(
        str(src), cfile=str(cfile), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH
    )


def _bytecode_env(**extra: str) -> dict[str, str]:
    # An empty PYTHONDONTWRITEBYTECODE means "write bytecode", overriding the developer's shell.
    return {"PYTHONDONTWRITEBYTECODE": "", **extra}


def _ci(run_lcb: Runner, repo: Path, base: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb(
        "--repo", str(repo), "guard", "--mode", "ci", "--base-ref", base, "--run-verify", env=_bytecode_env()
    )
    return res.returncode, json.loads(res.stdout)


def test_ci_does_not_load_a_committed_unchecked_hash_pyc(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    src = repo / "src" / "app.py"
    _unchecked_pyc(src, Path(importlib.util.cache_from_source(str(src))))
    src.write_text(BAD, encoding="utf-8")
    git_run(repo, "add", "-f", "-A")
    git_run(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "stale pyc")

    rc, out = _ci(run_lcb, repo, base)
    assert rc != 0, out
    assert "verify_failed" in {v["code"] for v in out["violations"]}, out
    assert [r["exit_code"] for r in out["ci_commands"]] != [0], out


def test_ci_writes_no_bytecode_into_the_tree(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    rc, out = _ci(run_lcb, repo, base)
    assert rc == 0, out
    assert out["tests_executed"] == 1
    assert not list(repo.rglob("__pycache__/*.pyc"))


def test_verify_overrides_an_inherited_pycache_prefix(tmp_path: Path, run_lcb: Runner) -> None:
    """A prefix inside the tree is refused as sourceless bytecode; one outside it must be replaced."""
    repo = _repo(tmp_path)
    prefix = tmp_path / "inherited"
    src = repo / "src" / "app.py"
    _unchecked_pyc(src, prefix / str(src.parent).lstrip("/") / Path(importlib.util.cache_from_source(str(src))).name)
    src.write_text(BAD, encoding="utf-8")

    res = run_lcb(
        "--repo", str(repo), "verify", "--", *PYTEST, "-q", "-p", "no:cacheprovider", "tests",
        env=_bytecode_env(PYTHONPYCACHEPREFIX=str(prefix)),
    )
    assert res.returncode == 3, res.stdout
    receipt = json.loads((repo / ".lcb" / "verify_receipt.json").read_text(encoding="utf-8"))
    assert receipt["passed"] is False and receipt["exit_code"] != 0, receipt


def _verify(run_lcb: Runner, repo: Path, *cmd: str, env: dict[str, str] | None = None) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, "-q", "-p", "no:cacheprovider", "tests",
                  env=_bytecode_env(**(env or {})))
    return res.returncode, json.loads(res.stdout)


def test_python_isolated_mode_still_gets_the_fresh_prefix(tmp_path: Path, run_lcb: Runner) -> None:
    """`-I`/`-E` ignore PYTHONPYCACHEPREFIX; lcb's `-X pycache_prefix` still applies."""
    repo = _repo(tmp_path)
    src = repo / "src" / "app.py"
    _unchecked_pyc(src, Path(importlib.util.cache_from_source(str(src))))
    src.write_text(BAD, encoding="utf-8")
    rc, out = _verify(run_lcb, repo, *ISOLATED)
    assert rc == 3, out
    assert out["passed"] is False and out["exit_code"] != 0, out
    assert out["cmd"][:2] == ISOLATED[:2], "the receipt records the command as given"
    assert [p.name for p in repo.rglob("__pycache__/*.pyc")] == [Path(importlib.util.cache_from_source(str(src))).name]


def _plant_sourceless(repo: Path) -> None:
    """`src/app/__init__.pyc` from the old code shadows the broken `src/app.py`."""
    src = repo / "src" / "app.py"
    _unchecked_pyc(src, repo / "src" / "app" / "__init__.pyc")
    src.write_text(BAD, encoding="utf-8")


def test_verify_refuses_bytecode_outside_pycache(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    _plant_sourceless(repo)
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 3, out
    assert out["code"] == "sourceless_bytecode" and "Next:" in out["error"], out
    assert out["details"]["paths"] == ["src/app/__init__.pyc"], out
    assert not (repo / ".lcb" / "verify_receipt.json").exists()


def test_ci_reports_committed_bytecode_outside_pycache(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    base = git_run(repo, "rev-parse", "HEAD").stdout.strip()
    _plant_sourceless(repo)
    git_run(repo, "add", "-f", "-A")
    git_run(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "shadow")
    rc, out = _ci(run_lcb, repo, base)
    assert rc != 0, out
    assert ("sourceless_bytecode", "src/app/__init__.pyc") in {(v["code"], v.get("path")) for v in out["violations"]}


def test_bytecode_inside_a_virtualenv_is_not_refused(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("__pycache__/\n.venv/\n", encoding="utf-8")
    git_run(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-am", "ignore venv")
    (repo / ".venv" / "lib").mkdir(parents=True)
    (repo / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (repo / ".venv" / "lib" / "vendored.pyc").write_bytes(b"\0")
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 0, out


# --- P13.U10: a `pyvenv.cfg` alone hides nothing; only a git-ignored virtualenv keeps its exemption -------------


@pytest.fixture
def clean_git_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No caller's global or system git config (an excludes file listing `.venv/` would change every result)."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


def _plant_venv(repo: Path, name: str = ".venv") -> Path:
    venv = repo / name
    (venv / "lib").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (venv / "lib" / "vendored.pyc").write_bytes(b"\0")
    return venv


def test_a_venv_ignored_only_by_an_untracked_gitignore_is_refused(
    tmp_path: Path, run_lcb: Runner, clean_git_config: None
) -> None:
    repo = _repo(tmp_path)
    git_run(repo, "rm", "-q", "--cached", ".gitignore")  # the ignore rule now lives only in the work tree
    (repo / ".gitignore").write_text("__pycache__/\n.venv/\n", encoding="utf-8")
    _plant_venv(repo)
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 3, out
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == [".venv/lib/vendored.pyc"], out


def test_a_global_excludes_file_named_gitignore_makes_a_venv_skippable(
    tmp_path: Path, run_lcb: Runner, clean_git_config: None
) -> None:
    """A `core.excludesFile` outside the work tree counts whatever its basename: `~/.gitignore` is common."""
    repo = _repo(tmp_path)
    home = tmp_path / "home"
    (home / ".gitignore").parent.mkdir(parents=True, exist_ok=True)
    (home / ".gitignore").write_text(".venv/\n", encoding="utf-8")
    (home / "gitconfig").write_text(f"[core]\n\texcludesFile = {home / '.gitignore'}\n", encoding="utf-8")
    _plant_venv(repo)
    rc, out = _verify(run_lcb, repo, *PYTEST, env={"GIT_CONFIG_GLOBAL": str(home / "gitconfig")})
    assert rc == 0, out


def test_an_untracked_in_tree_excludes_file_does_not_make_a_venv_skippable(
    tmp_path: Path, run_lcb: Runner, clean_git_config: None
) -> None:
    """An in-tree `core.excludesFile` is a work-tree source: it counts only when git tracks exactly that path."""
    repo = _repo(tmp_path)
    (repo / "ignores").write_text(".venv/\n", encoding="utf-8")  # untracked
    git_run(repo, "config", "core.excludesFile", "ignores")
    _plant_venv(repo)
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 3, out
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == [".venv/lib/vendored.pyc"], out


def test_a_tracked_path_under_an_ignored_venv_makes_it_walked(
    tmp_path: Path, run_lcb: Runner, clean_git_config: None
) -> None:
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("__pycache__/\n.venv/\n", encoding="utf-8")
    git_run(repo, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-am", "ignore venv")
    (repo / ".venv").mkdir()
    (repo / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (repo / ".venv" / "keep.txt").write_text("tracked\n", encoding="utf-8")
    git_run(repo, "add", "-f", ".venv/keep.txt")
    (repo / ".venv" / "lib").mkdir()
    (repo / ".venv" / "lib" / "vendored.pyc").write_bytes(b"\0")
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 3, out
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == [".venv/lib/vendored.pyc"], out


def test_a_non_ignored_venv_with_only_cache_bytecode_is_not_refused(
    tmp_path: Path, run_lcb: Runner, clean_git_config: None
) -> None:
    """A Python 3.13+ virtualenv (its own `.gitignore` = `*`) is walked, but its `__pycache__` bytecode is not
    sourceless, so nothing is refused."""
    repo = _repo(tmp_path)
    venv = repo / ".venv"
    (venv / "lib" / "python3.13" / "site-packages" / "pkg" / "__pycache__").mkdir(parents=True)
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (venv / ".gitignore").write_text("*\n", encoding="utf-8")
    (venv / "lib" / "python3.13" / "site-packages" / "pkg" / "__pycache__" / "pkg.cpython-313.pyc").write_bytes(b"\0")
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 0, out


def test_a_vendored_pyc_in_a_venv_ignored_only_by_its_own_gitignore_is_refused(
    tmp_path: Path, run_lcb: Runner, clean_git_config: None
) -> None:
    """The Python 3.13+ case that changes for real projects: the venv's own untracked `.gitignore` = `*` does
    not make it skippable, so a vendored `.pyc` outside `__pycache__` is refused."""
    repo = _repo(tmp_path)
    venv = _plant_venv(repo)
    (venv / ".gitignore").write_text("*\n", encoding="utf-8")
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 3, out
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == [".venv/lib/vendored.pyc"], out


def test_a_staged_entry_below_the_gitignore_path_does_not_make_it_tracked(
    tmp_path: Path, clean_git_config: None
) -> None:
    """The tracked-source check compares `ls-files` output with `<source>\0` exactly: the pathspec also lists
    staged entries below the path (`.gitignore/x` beside an untracked `.gitignore` file), which must not make
    the untracked work-tree file count."""
    repo = _repo(tmp_path)
    git_run(repo, "rm", "-q", "--cached", ".gitignore")
    (repo / ".gitignore").unlink()
    (repo / ".gitignore").mkdir()
    (repo / ".gitignore" / "x").write_text("y\n", encoding="utf-8")
    git_run(repo, "add", "-f", ".gitignore/x")  # staged, never committed
    (repo / ".gitignore" / "x").unlink()
    (repo / ".gitignore").rmdir()
    (repo / ".gitignore").write_text(".venv/\n", encoding="utf-8")  # untracked work-tree source
    _plant_venv(repo)
    assert git_run(repo, "ls-files", "-z", "--", ":(top,literal).gitignore").stdout == ".gitignore/x\0"
    assert git_ops._venv_skippable(repo, ".venv") is False
    git_run(repo, "add", ".gitignore")  # now git tracks exactly that path
    assert git_ops._venv_skippable(repo, ".venv") is True


def test_a_non_ignored_venv_is_walked_under_both_names(
    tmp_path: Path, clean_git_config: None
) -> None:
    """A pyvenv.cfg alone exempts neither the real directory nor a link to it."""
    repo = _repo(tmp_path)
    _plant_venv(repo, "realvenv")
    (repo / "link").symlink_to("realvenv", target_is_directory=True)
    assert ci_guard._sourceless_bytecode(repo) == ["link/lib/vendored.pyc", "realvenv/lib/vendored.pyc"]


@pytest.mark.parametrize("visible", [False, True])
def test_an_ignored_alias_does_not_consume_the_visible_link_visit(
    tmp_path: Path, clean_git_config: None, monkeypatch: pytest.MonkeyPatch, visible: bool
) -> None:
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text(".venv/\nalias\n", encoding="utf-8")
    _plant_venv(repo)
    (repo / "alias").symlink_to(".venv", target_is_directory=True)
    if visible:
        (repo / "src" / "visible").symlink_to("../.venv", target_is_directory=True)
    walk = os.walk

    def alias_first(*args: Any, **kwargs: Any):
        for path, dirs, files in walk(*args, **kwargs):
            dirs.sort(key=lambda name: name != "alias")
            yield path, dirs, files

    monkeypatch.setattr(os, "walk", alias_first)
    assert ci_guard._sourceless_bytecode(repo) == (["src/visible/lib/vendored.pyc"] if visible else [])
