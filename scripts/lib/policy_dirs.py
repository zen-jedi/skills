"""Bounded, descriptor-relative directory lookup for an unindexed creation target."""

from __future__ import annotations

import errno
import os
from pathlib import Path

from .scope_paths import _matches_glob


class DirectoryLimit(Exception):
    """An incomplete search cannot prove that no protected parent exists."""


def matching_directories(root: Path, pattern: str, work: list[int]) -> tuple[str, ...]:
    """Return existing parents for one policy glob without opening files or following links."""
    parts = pattern.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        return ()
    if not hasattr(os, "O_NOFOLLOW") or not hasattr(os, "O_DIRECTORY"):
        raise DirectoryLimit
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    matches: list[str] = []
    seen: set[tuple[str, int]] = set()

    def charge() -> None:
        work[0] -= 1
        if work[0] < 0:
            raise DirectoryLimit

    def enter(fd: int, parent: str, child: str, index: int) -> None:
        if child == ".git":
            return
        rel = f"{parent}/{child}" if parent else child
        if (rel, index) in seen:
            return
        charge()
        try:
            directory = os.open(child, flags, dir_fd=fd)
        except OSError as exc:
            if exc.errno in {errno.ENOENT, errno.ENOTDIR, errno.ELOOP}:
                return
            raise
        try:
            visit(directory, rel, index)
        finally:
            os.close(directory)

    def visit(fd: int, parent: str, index: int) -> None:
        if (parent, index) in seen:
            return
        seen.add((parent, index))
        if index == len(parts):
            matches.append(parent)
            return
        part = parts[index]
        if not any(c in part for c in "*?["):
            enter(fd, parent, part, index + 1)
            return
        if part == "**":
            # Zero components, or one more child with the same globstar.
            charge()
            visit(fd, parent, index + 1)
        with os.scandir(fd) as entries:
            for entry in entries:
                charge()  # even a miss or a regular file costs one directory entry
                if _matches_glob(entry.name, part) and entry.is_dir(follow_symlinks=False):
                    enter(fd, parent, entry.name, index if part == "**" else index + 1)

    start = os.open(root, flags)
    try:
        visit(start, "", 0)
    finally:
        os.close(start)
    return tuple(sorted(matches))
