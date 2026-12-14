"""Hard-link refusals for content writes (debt-w4).

A Write/Edit or a shell content write rewrites an existing file's inode in place, so when the
working tree holds another hard link to that inode the write can change a file outside the
write's own path — possibly a protected or locked one. The helpers here detect such targets and
phrase the refusal; removals and renames never change the inode a hard link shares, so callers
pass them through as non-content writes.
"""

from __future__ import annotations

import stat
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .host_protocol import _apply_patch_delete_targets
from .shell_guard import _resolve_hook_target_rel, _with_next


def _has_extra_hard_link(root: Path, rel: str) -> bool:
    """True when `rel` exists in the working tree as a regular file with more than one link.

    Another hard link to the same inode can be a protected file outside the write's own path, and a Write
    or Edit rewrites the inode they share, so such a target is refused (replace it with a fresh file). A
    missing path, a directory or any other kind is left to the caller's own checks.
    """
    try:
        st = (root / rel).lstat()
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink > 1


def _hard_link_denial(root: Path, rel: str) -> str | None:
    """Refuse a content write to `rel` when the working tree holds another hard link to its inode.

    Another hard link can be a protected file outside the write's own path, and a content write rewrites
    the inode they share. The caller skips this for QUIRKS.md under an active scope (that file keeps its
    own single-link refusal there) and for non-content writes (removals and renames).
    """
    if not _has_extra_hard_link(root, rel):
        return None
    return _with_next(
        f"Blocked write to '{rel}': it is a regular file with more than one hard link, so the write "
        "could change another file",
        f"replace {rel} with a fresh file (remove it, then write it again), or record the need in "
        "QUIRKS.md for a human.",
    )


def _check_patch_targets(
    check_write: Callable[..., str | None],
    root: Path,
    base_cwd: Path,
    scope: dict[str, Any] | None,
    policy: dict[str, Any] | None,
    tool_input: dict[str, Any],
    targets: list[str],
    existing_nontest: set[str],
) -> str | None:
    """Check every ApplyPatch/MultiEdit target; a pure Delete target is not a content write (debt-w4)."""
    from .git_ops import is_test_path

    prospective_nontest = set(existing_nontest)
    deletions = _apply_patch_delete_targets(tool_input)
    for target in targets:
        denial = check_write(
            root,
            base_cwd,
            scope,
            target,
            prospective_nontest,
            allow_external_memory=True,
            policy=policy,
            content_write=target not in deletions,
        )
        if denial is not None:
            return denial
        rel, _err = _resolve_hook_target_rel(root, base_cwd, target)
        if rel is not None and not is_test_path(rel):
            prospective_nontest.add(rel)
    return None
