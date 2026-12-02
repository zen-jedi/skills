"""A linked worktree made by `lcb worktree create`: since P1.U3 lcb recognises a linked worktree only from the
record that command writes (under `<git-dir>/lcb` and in `$HOME/.local/state/lcb/worktrees`), never from its
`.git` file, and refuses any other (`foreign_git_dir`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import LCB_ENTRYPOINT


def lcb_worktree(monkeypatch: pytest.MonkeyPatch, home: Path, repo: Path, slug: str, path: Path | None = None) -> Path:
    """Create it with `home` as HOME, and make this process use the same HOME (and so the same index)."""
    monkeypatch.setenv("HOME", str(home))
    args = ["--repo", str(repo), "worktree", "create", slug, *(["--path", str(path)] if path else [])]
    res = subprocess.run([sys.executable, str(LCB_ENTRYPOINT), *args], env=dict(os.environ), capture_output=True,
                         text=True, check=False)
    assert res.returncode == 0, res.stdout + res.stderr
    return Path(json.loads(res.stdout)["path"])
