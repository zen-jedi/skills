"""P1.U4: CI never runs bytecode that was already in the tree."""

from __future__ import annotations

import os
import py_compile
from pathlib import Path

import p1_helpers as h

GOOD = "def f():\n    return 1\n"
BAD = "def f():\n    return 9\n"


def _ci(repo: Path, base: str, *, bytecode: bool = False) -> tuple[int, dict]:
    return h.lcb(repo, "guard", "--mode", "ci", "--base-ref", base, "--run-verify", bytecode=bytecode)


def test_stale_pyc_cannot_mask_a_broken_source(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    base = h.git(repo, "rev-parse", "HEAD").stdout.strip()
    src = repo / "src" / "app.py"
    assert src.read_text(encoding="utf-8") == GOOD and len(GOOD) == len(BAD)
    stat = src.stat()
    py_compile.compile(str(src), doraise=True)
    assert list((repo / "src" / "__pycache__").glob("app.*.pyc")), "fixture: pyc was not written"

    src.write_text(BAD, encoding="utf-8")
    h.commit_all(repo, "break it")
    os.utime(src, ns=(stat.st_atime_ns, stat.st_mtime_ns))

    rc, out = _ci(repo, base)
    assert rc == 3, out
    [run] = out["ci_commands"]
    assert run["exit_code"] == 1 and "assert 9 == 1" in run["output_tail"], run


def test_tree_pycache_is_left_untouched(tmp_path: Path) -> None:
    repo = h.make_repo(tmp_path, with_policy=h.policy())
    rc, out = _ci(repo, "HEAD", bytecode=True)
    assert rc == 0, out
    assert out.get("tests_executed") == 1, out
    assert not list(repo.rglob("__pycache__/*.pyc")), "CI should write bytecode outside the tree"
