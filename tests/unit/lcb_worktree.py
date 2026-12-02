"""A linked worktree where `lcb worktree create` puts it: since P1.U3 lcb finds a linked worktree's git dir only
from that path (`git_ops.git_dirs`), never from its `.git` file, and refuses one anywhere else."""

from __future__ import annotations

from pathlib import Path

from conftest import git_run


def lcb_worktree(repo: Path, slug: str, *add_args: str) -> Path:
    wt = repo.parent / ".lcb-worktrees" / f"{repo.name}-{slug}"
    git_run(repo, "worktree", "add", *add_args, str(wt), *(["HEAD"] if add_args else []))
    return wt.resolve()
