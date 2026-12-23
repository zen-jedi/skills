"""Read the recorded scope and its working copy without loading the triage command."""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .approval import scope_request_id
from .git_ops import (
    WORKTREE_RECORDS,
    git_state_dir,
    head_sha,
    is_empty_mount_point,
    is_sandbox_placeholder,
    read_regular_file,
    realpath_in_repo,
)
from .scope_paths import SCOPE_REL

# Lanes whose active scope may be narrowed or released on a clean tree; any other lane value is locked.
RELEASABLE_LANES = frozenset({"direct", "plan", "wave"})
RECORD_FILE = "scope.json"  # inside `git_state_dir(root)`, i.e. `<git-dir>/lcb/scope.json`
# Legacy scopes have no record directory. Keep the Stop block directly in the Git directory.
LEGACY_STOP_BLOCK = "lcb-stop-block.json"


@dataclass(frozen=True)
class ScopeState:
    """The active scope as checks must see it.

    `recorded`: a writing triage left a copy of the scope under `<git-dir>/lcb/`.
    `tampered`: why `.lcb/scope.json` no longer matches that copy (missing, unreadable, a symlink,
    replaced), or why the record itself is unusable; None when it matches or nothing is recorded.
    `scope`: the raw scope (`{}` when present but unreadable, None when absent); when tampered, a
    `stop_for_human` copy of the recorded scope carrying `tampered` (see `_stopped_copy`).
    `malformed`: why `.lcb/scope.json` (with no record) is a readable regular file whose bytes are not a
    JSON object (a parse error, or JSON of another type); the scope is then still `{}`, so every lane
    refuses as before. None in every other case.
    """

    scope: dict[str, Any] | None
    recorded: bool
    tampered: str | None
    malformed: str | None = None


def _parse_scope_bytes(data: bytes) -> dict[str, Any]:
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _read_legacy_scope(root: Path) -> tuple[dict[str, Any] | None, str | None]:
    """(`.lcb/scope.json` with no record, why its bytes are not a JSON object). The scope is None when
    absent or a sandbox or host placeholder and `{}` when present but not a readable regular file (a
    device, FIFO, socket or dangling symlink is never opened); the problem is set only for a readable
    regular file whose bytes do not parse as JSON or parse as something other than an object (CU-20/L157:
    the scope is then still `{}`, so every lane refuses as before, but the guard can name the JSON
    problem)."""
    if is_sandbox_placeholder(root, SCOPE_REL):
        return None, None
    try:
        (root / SCOPE_REL).lstat()
    except FileNotFoundError:
        return None, None  # no entry at all: truly absent
    except OSError:
        return {}, None
    scope_file = realpath_in_repo(root, SCOPE_REL)
    try:
        if not stat.S_ISREG(scope_file.stat().st_mode):
            return {}, None
    except (FileNotFoundError, NotADirectoryError):
        # The entry exists (lstat above), so the resolved target is missing or below a file: a dangling
        # symlink is present but unreadable, like a FIFO, not an absent scope (CU-06, FOLLOWUPS L167).
        return {}, None
    except OSError:
        return {}, None
    try:
        fd = os.open(scope_file, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0))
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return {}, None  # swapped for a non-file after the check above
            data = handle.read()
            if not data:
                # Check the lexical path after the read, while the descriptor still pins the inode.
                current = (root / SCOPE_REL).lstat()
                if (stat.S_ISREG(current.st_mode) and current.st_nlink == 1 and current.st_size == 0
                        and os.path.samestat(current, os.fstat(handle.fileno()))):
                    return None, None
            try:
                parsed = json.loads(data.decode("utf-8"))
            except (UnicodeDecodeError, ValueError) as exc:
                return {}, f"malformed JSON at {scope_file}: {exc}"
            if not isinstance(parsed, dict):
                return {}, f"expected a JSON object at {scope_file}"
            return parsed, None
    except OSError:
        return {}, None


# Kept in `<git-dir>/lcb/` beside the scope record, and not part of it.
_NOT_SCOPE_RECORD = frozenset({WORKTREE_RECORDS, "stop_block.json"})


def _read_record(record_dir: Path) -> tuple[bool, bytes | None, str | None]:
    """(recorded, record bytes, problem). An existing record directory without its file is a missing
    record (tampered); only `clear_scope_record` removes the directory itself. A directory that holds only
    `lcb worktree create`'s worktree records (and the Claude Stop record) has no scope recorded. A sandbox
    placeholder (`is_sandbox_placeholder`) stands for a missing directory; any other non-directory is unusable."""
    if is_sandbox_placeholder(record_dir.parent, record_dir.name):
        return False, None, None
    try:
        st = record_dir.lstat()
    except FileNotFoundError:
        return False, None, None
    except OSError as exc:
        return True, None, f"the scope record {record_dir} cannot be read ({exc})"
    if is_empty_mount_point(st):
        return False, None, None
    if not stat.S_ISDIR(st.st_mode):
        return True, None, f"the scope record directory {record_dir} is a symlink or not a directory"
    record_file = record_dir / RECORD_FILE
    try:
        entries = set(os.listdir(record_dir))
    except OSError as exc:
        return True, None, f"the scope record {record_dir} cannot be read ({exc})"
    if WORKTREE_RECORDS in entries and entries <= _NOT_SCOPE_RECORD:
        return False, None, None
    try:
        return True, read_regular_file(record_file), None
    except FileNotFoundError:
        return True, None, f"the scope record {record_file} is missing"
    except OSError as exc:
        return True, None, f"the scope record {record_file} is not a regular single-link file ({exc})"


def _current_scope_problem(root: Path, recorded: bytes) -> str | None:
    """Why `.lcb/scope.json` does not match the recorded bytes; None when it does."""
    lcb_dir = root / ".lcb"
    try:
        mode = lcb_dir.lstat().st_mode
    except FileNotFoundError:
        return ".lcb/ is missing"
    except OSError as exc:
        return f".lcb/ cannot be read ({exc})"
    if not stat.S_ISDIR(mode):
        return ".lcb is a symlink or not a directory"
    scope_file = root / SCOPE_REL
    if scope_file.is_symlink():
        return f"{SCOPE_REL} is a symlink"
    try:
        current = read_regular_file(scope_file)
    except FileNotFoundError:
        return f"{SCOPE_REL} is missing"
    except OSError as exc:
        return f"{SCOPE_REL} is not a readable regular single-link file ({exc})"
    if current != recorded:
        return f"{SCOPE_REL} differs from the copy triage recorded"
    return None


def _stopped_copy(root: Path, recorded: dict[str, Any] | None, why: str) -> dict[str, Any]:
    """A `stop_for_human` scope built from the recorded copy: it allows nothing and keeps the
    recorded base_ref, targets and stop criteria, so a release approval is computed from what triage
    recorded."""
    scope = dict(recorded or {})
    scope.pop("approval", None)
    locked = scope.get("locked_test_paths")
    cap = scope.get("max_nontest_files")
    base = scope.get("base_ref")
    scope.update(
        {
            "lane": "stop_for_human",
            "allowed_paths": [],
            "locked_test_paths": locked if isinstance(locked, list) and all(isinstance(p, str) for p in locked) else [],
            "max_nontest_files": cap if isinstance(cap, int) and not isinstance(cap, bool) else 0,
            "base_ref": base if isinstance(base, str) and base.strip() else (head_sha(root) or "HEAD"),
            "tampered": why,
        }
    )
    return scope


def scope_state(root: Path) -> ScopeState:
    """The active scope, checked against the record a writing triage left under `<git-dir>/lcb/`.

    Without a record `.lcb/scope.json` is read as before. With one, a missing, unreadable, symlinked or
    replaced scope file (or `.lcb` that is not a real directory), and an unusable record, fail closed.
    A sandbox placeholder at `<git-dir>/lcb` is no record, and at `.lcb/scope.json` with no record no scope.
    """
    recorded, record_bytes, problem = _read_record(git_state_dir(root))
    if not recorded:
        scope, malformed = _read_legacy_scope(root)
        return ScopeState(scope, False, None, malformed)
    if problem is None and record_bytes is not None:
        problem = _current_scope_problem(root, record_bytes)
    if problem is None and record_bytes is not None:
        return ScopeState(_parse_scope_bytes(record_bytes), True, None)
    recorded_scope = _parse_scope_bytes(record_bytes) if record_bytes is not None else None
    return ScopeState(_stopped_copy(root, recorded_scope, str(problem)), True, str(problem))


def tamper_next_step(scope: dict[str, Any]) -> str:
    """The way out of a tampered (`stop_for_human`) scope: a human-approved `scope release`.

    The approval id is computed from the recorded copy's base_ref, targets and stop criteria.
    """
    request_id = scope_request_id(scope)
    if request_id:
        return (
            "stop editing and ask a human: they check what changed .lcb/, sign the recorded scope's request "
            f"(`git tag -s -m \"lcb-approve {request_id}\" <tag>`), then run "
            "`lcb.py scope release --approval <tag>`."
        )
    return (
        "stop editing and ask a human: the record under <git-dir>/lcb/ is unusable, so "
        "`lcb.py scope release --approval <tag>` has no request to approve; they inspect it, remove "
        "<git-dir>/lcb/ and .lcb/ by hand, and run `triage` again."
    )


def read_active_scope(root: Path) -> dict[str, Any] | None:
    """The active scope (`scope_state`): `{}` when present but unreadable, None when absent."""
    return scope_state(root).scope
