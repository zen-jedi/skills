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
GOOD = "def f():\n    return 1\n"
BAD = "def f():\n    return 9\n"
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [PYTEST],
    "ci_commands": [[*PYTEST, "-q", "-p", "no:cacheprovider", "tests"]],
    "protected_paths": [],
    "locked_tests": [],
    "approvers": [],
}


def _repo(tmp_path: Path) -> Path:
    files = {
        ".gitignore": "__pycache__/\n",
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


def test_verify_overrides_an_ambient_pycache_prefix_inside_the_tree(tmp_path: Path, run_lcb: Runner) -> None:
    repo = _repo(tmp_path)
    prefix = repo / "cache"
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
