"""Shared work limits and directory state for a single shell command and its nested checks."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import policy_dirs
from . import shell_tokens as shell
from .git_ops import LcbError, realpath_in_repo
from .policy import (
    creation_candidates,
    creation_directories,
    possible_creation_leaf,
    protected_tracked_files,
    protected_write_reason,
    wildcard_creation_hit,
)
from .scope_paths import _normalize_rel

_DIR_CHANGE_CMDS = ("cd", "pushd", "popd")
_DIR_CHANGE_PREFIXES = ("builtin", "command", "time")
# Tokens after which a word is at command position in a token list (`&` included: a single `&`
# separates commands exactly as `;` does).
_SEGMENT_STARTERS = (";", "&&", "||", "|", "&", "do", "then", "else", "{", "}", "(")


def is_dir_change_at(toks: list[str], i: int) -> bool:
    """`toks[i]` is `cd`/`pushd`/`popd` run as a command: at command position, or after any chain
    of `builtin`/`command`/`time` prefixes and their options (`command -p cd`, `time -p cd`)
    that itself starts at command position."""
    if toks[i] not in _DIR_CHANGE_CMDS:
        return False
    j = i - 1
    while j >= 0 and (toks[j] in _DIR_CHANGE_PREFIXES or (toks[j].startswith("-") and j > 0)):
        j -= 1
    if j < i - 1 and toks[j + 1] not in _DIR_CHANGE_PREFIXES:
        return False  # an option word with no prefix before it (`ls -l cd`)
    return j < 0 or toks[j] in _SEGMENT_STARTERS


# `check_write(root, cwd, scope, raw_target, existing_nontest, *, allow_outside_tmp, policy,
# content_write)`: a deny reason for writing `raw_target`, or None. `content_write` is True only for
# operations that rewrite an existing file's content in place (the hard-link refusal needs it).
WriteCheck = Callable[..., "str | None"]
_NEXT_LITERAL_CD = (
    "use a literal directory (`cd src && ...`) or a repo-relative or absolute path, so the guard can see "
    "the target."
)


class _Hinted(str):
    """A deny reason that already ends with a code-written "Next:" hint."""


def _with_next(reason: str, hint: str) -> str:
    """`reason` followed by "Next: <hint>", unless `_with_next` already added one.

    The reason may quote agent-controlled text (a path, an error), so "Next:" inside it does not count.
    """
    if isinstance(reason, _Hinted):
        return reason
    return _Hinted(f"{reason.rstrip().rstrip('.')}. Next: {hint}")


def _resolve_hook_target_rel(root: Path, base_cwd: Path, raw_target: str) -> tuple[str | None, str | None]:
    """Resolve hook target path relative to base_cwd inside root.

    Returns (relpath_or_none, error_reason_or_none). Special harmless devices like /dev/null
    or /tmp/ paths (not containing '..') return (None, None) when allowed for shell redirects.
    """
    cleaned = raw_target.strip().strip("\"'")
    if not cleaned or cleaned in ("/dev/null", "/dev/stderr", "/dev/stdout") or cleaned.startswith("&"):
        return None, None
    candidate = Path(cleaned)
    if candidate.is_absolute():
        target_arg = str(candidate)
    else:
        target_arg = str(base_cwd / candidate)
    try:
        resolved = realpath_in_repo(root, target_arg)
    except LcbError as exc:
        return None, exc.message
    rel = _normalize_rel(resolved.relative_to(root).as_posix()) if resolved != root else "."
    return rel, None


_MAX_ALTERNATIVE_CWDS = 16
# The shared budget holds remaining work and the recheck character allowance in slots
# 0 and 1. Append a sticky overflow marker only after both have been initialized.
_CWD_OVERFLOW = 2


def _budget_charge(work_budget: list[int], what: str) -> str | None:
    """Charge one unit to the per-command work budget; an oversized refusal above the cap."""
    work_budget[0] -= 1
    if work_budget[0] < 0:
        return _with_next(
            f"Blocked {what}: the guard cannot check that many targets in one command",
            "run it on fewer, literal paths below the repository root.",
        )
    return None


@dataclass
class _Directories:
    """Location of the next occurrence, plus bounded conditional destinations."""

    current: Path
    dynamic: bool = False
    alternatives: set[Path] = field(default_factory=set)
    jobs: set[Path] = field(default_factory=set)
    # Keep the original tracked-path decision for pushd and HOME. For a new
    # leaf we can additionally locate a single, unambiguous destination.
    creation_base: Path | None = None

    def copy(self) -> _Directories:
        return _Directories(self.current, self.dynamic, self.alternatives.copy(), self.jobs.copy(), self.creation_base)

    def include(self, dest: Path, work: list[int], *, job: bool = False) -> None:
        if dest in self.alternatives:
            if not job:
                self.jobs.discard(dest)
            return
        if len(self.alternatives) < _MAX_ALTERNATIVE_CWDS:
            self.alternatives.add(dest)
            if job:
                self.jobs.add(dest)
        elif len(work) == _CWD_OVERFLOW:
            work.append(1)

    def advance(
        self, command: shell.Command, tokens: list[str], work: list[int], *, has_policy: bool, initial: bool,
    ) -> None:
        idx = next((i for i in range(len(tokens)) if is_dir_change_at(tokens, i)), None)
        if idx is None:
            return
        args = [a for a in tokens[idx + 1:] if not a.startswith("-")]
        self.creation_base = None
        if tokens[idx] != "cd" or len(args) != 1 or any(c in args[0] for c in "$`~"):
            if has_policy and not self.dynamic and not self.alternatives:
                if (
                    initial and len(tokens) == 2 and tokens[0] == "cd"
                    and tokens[1] in {"$HOME", "${HOME}"} and tokens[1].dynamic
                    and (home := os.environ.get("HOME")) and Path(home).is_absolute()
                ):
                    self.creation_base = Path(home)
                elif (
                    tokens[idx] == "pushd" and len(tokens) == idx + 2
                    and not tokens[-1].startswith(("-", "+"))
                    and not any(c in tokens[-1] for c in "$`~*?[")
                ):
                    self.creation_base = self.current / tokens[-1]
            self.dynamic = True
            return
        dest = Path(args[0])
        if idx or command.separator in {"&", "||"} or command.pipeline:
            # Preserve W20's additional checks without moving the caller.
            for start in (self.current, *self.alternatives):
                self.include((start / dest).resolve(), work, job=command.separator == "&" or command.pipeline)
        else:
            self.current = (self.current / dest).resolve()
            self.dynamic = self.dynamic and not dest.is_absolute()
            # Background jobs never move the caller. Their extra W20 checks
            # end at the next explicit foreground change of directory.
            self.alternatives = {(base / dest).resolve() for base in self.alternatives - self.jobs}
            self.jobs.clear()


class _Budget(list[int]):
    """Shared counters. Restore the caller's execution context on return."""

    deadline: float | None = None
    compound = False
    uncertain = False
    location: _Directories | None = None
    arguments: list[str] | None = None
    find_action: str | None = None
    word_denial: str | None = None
    _protected: list[str] | None = None
    _tracked_dirs: set[str] | None = None
    _creation_dirs: tuple[str, ...] | None = None
    _wildcard_dirs: dict[str, tuple[str, ...]] | None = None

    def time_denial(self) -> str | None:
        """Check the host deadline shared by all scripts and targets in this invocation."""
        if self.deadline is not None and time.monotonic() >= self.deadline:
            return _with_next(
                "Blocked shell command: the guard reached its time budget",
                "split the command into smaller steps with fewer targets.",
            )
        return None

    def protected(self, root: Path, policy: dict[str, Any]) -> list[str]:
        """One index snapshot for this invocation and its nested shell walks only."""
        if self._protected is None:
            self._tracked_dirs = set()
            self._protected = protected_tracked_files(root, policy, directories=self._tracked_dirs)
        return self._protected

    def creation_denial(self, root: Path, policy: dict[str, Any], target: str) -> str | None:
        """Check a possible creation without treating a removal as a new file."""
        if not policy["protected_paths"] or not target or Path(target).is_absolute():
            return None
        if self.location is None or not self.location.dynamic:
            return None
        if charge := _budget_charge(self, "possible protected destinations"):
            return charge
        name = os.path.normpath(_normalize_rel(target))
        if name == ".." or name.startswith("../"):
            return _with_next("Blocked relative creation above an unknown directory near protected paths", _NEXT_LITERAL_CD)
        if self.location.creation_base is not None:
            rel, _ = _resolve_hook_target_rel(root, self.location.creation_base, target)
            if rel is None:
                return None
            candidates = iter((rel,))
        else:
            if not possible_creation_leaf(name, policy):
                return None
            if self._creation_dirs is None:
                self.protected(root, policy)
                self._creation_dirs = creation_directories(root, policy, self._tracked_dirs or set())
            candidates = creation_candidates(root, name, self._creation_dirs)
        for index, candidate in enumerate(candidates):
            if index and (charge := _budget_charge(self, "possible protected destinations")):
                return charge
            if protected_write_reason(candidate, policy) and (root / candidate).parent.is_dir():
                break
        else:
            if self.location.creation_base is not None:
                return None
            if self._wildcard_dirs is None:
                self._wildcard_dirs = {}
            try:
                if not wildcard_creation_hit(root, name, policy, self, self._wildcard_dirs):
                    return None
            except (OSError, policy_dirs.DirectoryLimit, RecursionError):
                return _with_next(
                    "Blocked creation after dynamic cd: cannot check all protected directories",
                    _NEXT_LITERAL_CD,
                )
        return _with_next(
            f"Blocked creation of '{target}' after dynamic cd/pushd/popd: it may resolve to a "
            "protected path (LCB policy protected_paths)",
            _NEXT_LITERAL_CD,
        )


# The debt-w21 re-checks may re-read at most this many characters in all, per hook call: twice
# the first command line they see, plus a fixed allowance for short commands. That keeps their
# extra work linear in the command's size whatever the nesting (each re-read costs what main pays
# to read that text typed directly); a command that needs more is refused, never passed.
_RECHECK_FACTOR = 2
_RECHECK_SLACK = 8192


def init_recheck_allowance(work_budget: list[int], cmd_line: str | shell.Program) -> None:
    """Give `work_budget` its debt-w21 character allowance (slot 1), once per hook call."""
    if len(work_budget) < 2:
        work_budget.append(_RECHECK_FACTOR * len(cmd_line) + _RECHECK_SLACK)


def _charge_line(work_budget: list[int], line: str | shell.Program, what: str) -> str | None:
    """Charge a re-check of `line`: one unit per quote-aware segment (at least one) to the shared
    work budget, and its length to the debt-w21 character allowance. Either running out refuses
    the command (fail closed)."""
    work_budget[0] -= max(1, len(shell.program(line).commands))
    if len(work_budget) < 2:
        init_recheck_allowance(work_budget, line)
    work_budget[1] -= len(line)
    if work_budget[0] < 0 or work_budget[1] < 0:
        return _with_next(
            f"Blocked {what}: the guard cannot check that many commands in one command line",
            "run fewer commands per line, with literal paths below the repository root.",
        )
    return None
