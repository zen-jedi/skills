"""Core Git, path-safety, exit-code, and JSON-output primitives (Python 3 stdlib only)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from enum import IntEnum
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any, TextIO


class ExitCode(IntEnum):
    """Deterministic LCB CLI exit codes."""

    OK = 0
    INTERNAL = 1
    CLI_ERROR = 2
    POLICY_FAIL = 3
    STOP_FOR_HUMAN = 4
    MISSING_BINARY = 5


EXIT_OK = int(ExitCode.OK)
EXIT_INTERNAL = int(ExitCode.INTERNAL)
EXIT_CLI_ERROR = int(ExitCode.CLI_ERROR)
EXIT_POLICY_FAIL = int(ExitCode.POLICY_FAIL)
EXIT_STOP_FOR_HUMAN = int(ExitCode.STOP_FOR_HUMAN)
EXIT_MISSING_BINARY = int(ExitCode.MISSING_BINARY)

_TEST_DIR_SEGMENTS = frozenset({"tests", "__tests__"})
# Directories that test and lint tools fill on every run. Untracked files inside them are not part of
# the change: `verify` does not count them as tree mutation and the guard does not count them as edits.
TOOL_CACHE_DIRS = frozenset({"__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache"})


def is_tool_cache_file(relpath: str) -> bool:
    """True when a repo-relative file lies inside a tool cache directory.

    Only directory components count, never the file name, so a file or symlink named `__pycache__`
    is not a cache. Inside `__pycache__` only `*.pyc` counts: a `.py` there is importable source.
    Callers apply this to untracked files only; a tracked file in a cache directory always counts.
    """
    # git separates with `/` on every platform; a backslash is part of a name, never a separator.
    parts = PurePosixPath(str(relpath)).parts
    for idx, part in enumerate(parts[:-1]):
        if part in TOOL_CACHE_DIRS:
            return part != "__pycache__" or (idx == len(parts) - 2 and parts[-1].endswith(".pyc"))
    return False


class LcbError(Exception):
    """Structured error carrying a deterministic exit code for JSON emission."""

    def __init__(
        self,
        message: str,
        exit_code: int = EXIT_INTERNAL,
        *,
        code: str = "lcb_error",
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = int(exit_code)
        self.code = code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        """Serialize error into a machine-readable JSON payload."""
        payload: dict[str, Any] = {
            "ok": False,
            "error": self.message,
            "code": self.code,
            "exit_code": self.exit_code,
        }
        if self.details:
            payload["details"] = self.details
        return payload


def diag(message: str) -> None:
    """Emit a diagnostic line to stderr so stdout remains strict JSON."""
    sys.stderr.write(f"{message}\n")
    sys.stderr.flush()


def json_emit(
    payload: Any,
    pretty: bool = False,
    stream: TextIO | None = None,
) -> None:
    """Emit compact single-line JSON (or indented JSON when pretty=True) to stdout."""
    out = stream if stream is not None else sys.stdout
    serialized = (
        json.dumps(payload, indent=2, ensure_ascii=False)
        if pretty
        else json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    )
    out.write(f"{serialized}\n")
    out.flush()


def run_git(
    repo: str | Path,
    args: Sequence[str],
    env: Mapping[str, str] | None = None,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    """Run git against ``repo`` via ``git -C <repo>`` without mutating ambient env."""
    proc_env = os.environ.copy()
    # Prevent an ambient GIT_DIR/GIT_WORK_TREE (e.g. from a parent git hook) from
    # hijacking `-C <repo>` unless explicitly supplied in `env`.
    if env is None or "GIT_DIR" not in env:
        proc_env.pop("GIT_DIR", None)
    if env is None or "GIT_WORK_TREE" not in env:
        proc_env.pop("GIT_WORK_TREE", None)
    if env is not None:
        proc_env.update(env)

    cmd = ["git", "-C", str(repo), *args]
    try:
        proc = subprocess.run(
            cmd,
            env=proc_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except FileNotFoundError as exc:
        raise LcbError(
            "git executable not found in PATH",
            EXIT_MISSING_BINARY,
            code="missing_binary",
            details={"binary": "git"},
        ) from exc

    if check and proc.returncode != 0:
        raise LcbError(
            f"git {' '.join(args)} failed (exit {proc.returncode}): {proc.stderr.strip()}",
            EXIT_INTERNAL,
            code="git_error",
            details={
                "args": list(args),
                "returncode": proc.returncode,
                "stderr": proc.stderr.strip(),
            },
        )
    return proc


def repo_root(path: str | Path = ".") -> Path:
    """Resolve the physical top-level directory of the git repository or worktree."""
    candidate = Path(path)
    if not candidate.exists():
        raise LcbError(
            f"Repository path does not exist: {path}",
            EXIT_CLI_ERROR,
            code="invalid_repo_path",
            details={"path": str(path)},
        )
    search_dir = candidate if candidate.is_dir() else candidate.parent
    res = run_git(search_dir, ["rev-parse", "--show-toplevel"])
    if res.returncode != 0 or not res.stdout.strip():
        raise LcbError(
            f"Not a git repository: {path}",
            EXIT_CLI_ERROR,
            code="not_a_git_repo",
            details={"path": str(path), "stderr": res.stderr.strip()},
        )
    return Path(res.stdout.strip()).resolve()


def head_sha(repo: str | Path) -> str | None:
    """Return resolved 40-char HEAD SHA, or None when HEAD is unborn."""
    root = repo_root(repo)
    res = run_git(root, ["rev-parse", "--verify", "HEAD"])
    if res.returncode != 0:
        return None
    sha = res.stdout.strip()
    return sha or None


def resolve_git_index(repo: str | Path) -> Path | None:
    """Resolve the real git index file path via ``git rev-parse --git-path index``.

    Handles linked worktrees (where ``.git`` is a file) and unborn repositories
    (where no index file exists on disk yet, returning ``None``).
    """
    root = repo_root(repo)
    res = run_git(root, ["rev-parse", "--git-path", "index"], check=True)
    raw = res.stdout.strip()
    if not raw:
        return None
    idx = Path(raw)
    if not idx.is_absolute():
        idx = root / idx
    resolved = idx.resolve(strict=False)
    return resolved if resolved.exists() else None


def compute_tree_hash(repo: str | Path, exclude_lcb: bool = True) -> str:
    """Compute working-tree OID without mutating the repository's real git index.

    Copies any non-empty existing index into a temporary ``GIT_INDEX_FILE`` (or
    uses an absent temp path for unborn repos so Git creates a valid index
    without a 0-byte index error), stages all tracked/untracked non-ignored
    files (excluding ``.lcb`` when ``exclude_lcb=True``, and untracked files inside tool cache
    directories, see ``is_tool_cache_file``), and runs ``git write-tree``.
    """
    root = repo_root(repo)
    real_index = resolve_git_index(root)
    with tempfile.TemporaryDirectory(prefix="lcb-idx-") as tmpdir:
        temp_index = Path(tmpdir) / "index"
        if real_index is not None and real_index.is_file() and real_index.stat().st_size > 0:
            shutil.copy2(real_index, temp_index)

        git_env = {"GIT_INDEX_FILE": str(temp_index)}
        add_args = ["add", "-A", "--", "."]
        # Git rejects `add` when any pathspec (even an exclude) names an ignored
        # path. An ignored `.lcb` is already skipped by `add -A`, so the exclude
        # is only needed when `.lcb` is not ignored.
        if exclude_lcb and run_git(root, ["check-ignore", "-q", ".lcb"]).returncode != 0:
            add_args.append(":!.lcb")
        # Untracked files are listed against the real index, before `add` stages them.
        caches = [
            rel
            for rel in run_git(
                root, ["-c", "core.quotePath=false", "ls-files", "--others", "--exclude-standard", "-z"], check=True
            ).stdout.split("\0")
            if rel and is_tool_cache_file(rel)
        ]
        run_git(root, add_args, env=git_env, check=True)
        if caches:
            spec_file = Path(tmpdir) / "tool-caches"
            spec_file.write_text("".join(f":(literal){rel}\0" for rel in caches), encoding="utf-8")
            run_git(
                root,
                ["rm", "-q", "--cached", "--ignore-unmatch", f"--pathspec-from-file={spec_file}", "--pathspec-file-nul"],
                env=git_env,
                check=True,
            )

        if exclude_lcb and real_index is not None:
            # Ensure `.lcb` cannot leak in from a copied index if previously tracked.
            run_git(
                root,
                ["rm", "-r", "-f", "--cached", "--ignore-unmatch", "--quiet", "--", ".lcb"],
                env=git_env,
                check=True,
            )

        tree_res = run_git(root, ["write-tree"], env=git_env, check=True)
        return tree_res.stdout.strip()


def is_test_path(relpath: str | Path) -> bool:
    """Return True if ``relpath`` matches LCB test-file classification rules."""
    normalized = str(relpath).replace("\\", "/").strip()
    while normalized.startswith("./"):
        normalized = normalized[2:]
    normalized = normalized.rstrip("/")
    if not normalized or normalized == ".":
        return False

    posix = PurePosixPath(normalized)
    parts = posix.parts
    if any(part in _TEST_DIR_SEGMENTS for part in parts[:-1]):
        return True

    name = posix.name.lower()
    if fnmatch(name, "*.spec.*") or fnmatch(name, "*.test.*"):
        return True
    if fnmatch(name, "test_*.py") or fnmatch(name, "*_test.*"):
        return True
    return False


def realpath_in_repo(repo: str | Path, target: str | Path) -> Path:
    """Resolve ``target`` physically and assert it remains inside ``repo`` root."""
    root = repo_root(repo)
    try:
        target_path = Path(target)
        candidate = target_path if target_path.is_absolute() else (root / target_path)
        resolved = candidate.resolve(strict=False)
    except (OSError, ValueError) as exc:
        raise LcbError(
            f"Invalid path inside repository: {target}",
            EXIT_CLI_ERROR,
            code="invalid_path",
            details={"target": str(target), "error": str(exc)},
        ) from exc

    if not resolved.is_relative_to(root):
        raise LcbError(
            f"Path escapes repository root: {target}",
            EXIT_POLICY_FAIL,
            code="path_escapes_repo",
            details={
                "target": str(target),
                "resolved": str(resolved),
                "repo_root": str(root),
            },
        )
    return resolved
