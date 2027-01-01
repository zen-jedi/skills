"""Run an explicit argv in a directory-only, scope-aware Linux namespace (ADR 0001)."""

from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from . import isolation
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_POLICY_FAIL,
    LcbError,
    head_sha,
    repo_root,
    require_files_ref_storage,
    run_git,
    system_binary,
)
from .policy import POLICY_PATH, read_policy_at
from .scope_paths import _normalize_rel
from .scope_record import scope_state
from .scope_rules import locked_link_closure, validate_scope


def _refuse(reason: str) -> LcbError:
    return LcbError(
        f"Cannot start sandbox-exec. {reason} Check the policy and recorded directory scope with `scope show`.",
        EXIT_POLICY_FAIL,
        code="unsafe_sandbox_scope",
    )


def _directory_name(entry: str) -> str:
    # triage encodes a directory as dir/**. A bare name is ambiguous if a file
    # has since been replaced by a directory, so require the directory form.
    name = entry.removesuffix("/**")
    if (not entry.endswith("/**") or not name or name != _normalize_rel(name)
            or Path(name).is_absolute() or any(c in name for c in "*?[\0\n\r")
            or any(p in ("", ".", "..", ".lcb", ".git", POLICY_PATH) for p in name.split("/"))):
        raise _refuse(f"Each entry must name a whole directory such as src/**. Got {entry!r}.")
    return name


def _overlaps(directory: str, pattern: str) -> bool:
    """Prove disjointness before the first wildcard, including files yet to be created."""
    for part, component in zip(directory.split("/"), _normalize_rel(pattern).lstrip("/").split("/"), strict=False):
        if any(c in component for c in "*?[") or component in ("", ".", ".."):
            return True
        if part != component:
            return False
    return True


def _protected(root: Path, scope: dict[str, Any]) -> set[str]:
    base = scope["base_ref"]
    head = head_sha(root)
    locked = scope.get("locked_tests_base_ref") or base
    denied = set(scope["locked_test_paths"])
    if not head:
        raise _refuse("A committed repository is required.")
    pins = (base, head, locked)
    if not all(isinstance(s, str) and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", s) for s in pins):
        raise _refuse("The scope must pin its history.")
    revisions = dict.fromkeys(pins)
    for sha in revisions:
        policy = read_policy_at(root, sha)
        if policy is None:
            raise _refuse(f"Missing committed {POLICY_PATH} at {sha}.")
        denied.update(policy["protected_paths"])
        denied.update(policy["locked_tests"])
    # A locked or protected link can point into an otherwise writable tree.
    patterns = sorted(denied)
    for sha in revisions:
        reached, unresolved = locked_link_closure(root, sha, patterns)
        if unresolved:
            raise _refuse("Cannot resolve protected links.")
        denied.update(reached)
    return denied


def _scope_directories(root: Path) -> list[str]:
    require_files_ref_storage(root)
    if not (root / ".git").is_dir() or (root / ".git").is_symlink():
        raise _refuse("A standalone checkout is required.")
    git = root / ".git"
    hooks = git / "hooks"
    if (any((git / name).is_symlink() for name in ("config", "config.worktree", "hooks"))
            or (hooks.is_dir() and any(p.is_symlink() for p in hooks.iterdir()))):
        raise _refuse("Git configuration and hooks must not be redirected.")
    # Neither a custom hook location nor a linked worktree has the default
    # read-only .git/hooks boundary.
    for location in ("--local", "--worktree"):
        result = run_git(root, ["config", location, "--get-all", "core.hooksPath"])
        if result.returncode != 1:
            raise _refuse("Cannot establish the default Git hooks directory.")
    state = scope_state(root)
    if not state.recorded or state.tampered or not state.scope:
        raise _refuse("Use triage under a committed policy to record an intact scope.")
    scope = validate_scope(state.scope)
    if scope["lane"] == "stop_for_human" or scope.get("tampered"):
        raise _refuse("The scope is stopped for human review.")
    if (not scope["allowed_paths"] or scope.get("literal_paths")
            or not all(isinstance(p, str) for p in scope["allowed_paths"] + scope["locked_test_paths"])):
        raise _refuse("A nonempty directory-only scope is required.")
    names = {_directory_name(p) for p in scope["allowed_paths"]}
    denied = _protected(root, scope)
    for name in names:
        if any(_overlaps(name, pattern) for pattern in denied):
            raise _refuse(f"{name!r} may contain protected or locked paths.")
        if any(parent.as_posix() in names for parent in Path(name).parents):
            raise _refuse("Nested write mounts are ambiguous.")
    return sorted(names)


def _open_directory(stack: ExitStack, name: str | Path, parent: int | None = None) -> int:
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


def _check_tree(fd: int, name: str) -> None:
    """A writable inode with another name could also change a read-only path."""
    def fail(error: OSError) -> None:
        raise error

    for _, dirs, files, parent in os.fwalk(".", dir_fd=fd, onerror=fail):
        for entry in dirs + files:
            info = os.stat(entry, dir_fd=parent, follow_symlinks=False)
            if entry in (".git", ".lcb") or not (
                stat.S_ISDIR(info.st_mode) or (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
            ):
                raise _refuse(f"{name!r} contains nested state, a link or a special file.")


def _check_mounts(root: Path, names: list[str]) -> None:
    # Same-device bind mounts are invisible to st_dev comparisons.
    for line in Path("/proc/self/mountinfo").read_bytes().splitlines():
        mount = re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), line.split()[4])
        point = Path(os.fsdecode(mount))
        if point != root and point.is_relative_to(root):
            if any(_overlaps(name, point.relative_to(root).as_posix()) for name in names):
                raise _refuse("A writable tree intersects another mount.")


def _run_scoped(root: Path, argv: list[str]) -> int:
    isolation.assert_supported_role("scoped shell")
    binary = system_binary("bwrap")
    if not binary or sys.platform != "linux":
        raise LcbError("sandbox-exec requires Linux and bwrap.", EXIT_POLICY_FAIL, code="isolation_unavailable")
    names = _scope_directories(root)
    _check_mounts(root, names)
    command = [binary, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL"]
    for path in ("/usr", "/bin", "/lib", "/lib64"):
        if Path(path).exists():
            command.extend(["--ro-bind", path, path])
    command.extend(["--dev", "/dev", "--remount-ro", "/dev"])
    with ExitStack() as stack:
        repo = _open_directory(stack, root)
        command.extend(["--ro-bind-fd", str(repo), "/repo"])
        fds = [repo]
        for name in names:
            fd = repo
            for part in name.split("/"):
                fd = _open_directory(stack, part, fd)
            _check_tree(fd, name)
            command.extend(["--bind-fd", str(fd), f"/repo/{name}"])
            fds.append(fd)
        command.extend(["--remount-ro", "/", "--chdir", "/repo", "--", *argv])
        env = {"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8", "HOME": "/nonexistent",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"}
        result = isolation.run_bwrap(command, pass_fds=tuple(fds), env=env, stdin=subprocess.DEVNULL)
    return result.returncode if result.returncode >= 0 else 128 - result.returncode


def handle_sandbox_exec(args: argparse.Namespace) -> int:
    if len(args.argv) < 2 or args.argv[0] != "--" or not args.argv[1]:
        raise LcbError("Use sandbox-exec -- PROGRAM [ARG ...].", EXIT_CLI_ERROR, code="cli_error")
    try:
        return _run_scoped(repo_root(args.repo), args.argv[1:])
    except OSError as exc:
        raise _refuse(f"Cannot prepare the directory sandbox ({exc}).") from exc
