"""Unit tests for P1.U4: `verify` and `guard --mode ci --run-verify` never run bytecode from the tree.

An unchecked-hash `.pyc` is never compared with its source, so it survives a fresh CI checkout,
unlike a timestamp `.pyc` (covered by the acceptance file).
"""

from __future__ import annotations

import importlib.util
import json
import py_compile
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from conftest import git_run, init_git_repo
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


def _verify(run_lcb: Runner, repo: Path, *cmd: str) -> tuple[int, dict[str, Any]]:
    res = run_lcb("--repo", str(repo), "verify", "--", *cmd, "-q", "-p", "no:cacheprovider", "tests",
                  env=_bytecode_env())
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


def test_a_venv_ignored_only_by_an_untracked_gitignore_is_refused(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    git_run(repo, "rm", "-q", "--cached", ".gitignore")  # the ignore rule now lives only in the work tree
    (repo / ".gitignore").write_text("__pycache__/\n.venv/\n", encoding="utf-8")
    (repo / ".venv" / "lib").mkdir(parents=True)
    (repo / ".venv" / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
    (repo / ".venv" / "lib" / "vendored.pyc").write_bytes(b"\0")
    rc, out = _verify(run_lcb, repo, *PYTEST)
    assert rc == 3, out
    assert out["code"] == "sourceless_bytecode" and out["details"]["paths"] == [".venv/lib/vendored.pyc"], out


def test_a_tracked_path_under_an_ignored_venv_makes_it_walked(tmp_path: Path, run_lcb: Runner) -> None:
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


def test_a_non_ignored_venv_with_only_cache_bytecode_is_not_refused(tmp_path: Path, run_lcb: Runner) -> None:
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
