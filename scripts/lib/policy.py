"""Committed repository policy (`.lcb-policy.json`), always read from git, never the working tree."""

from __future__ import annotations

import json
import os
import re
import shlex
from collections.abc import Iterator
from fnmatch import fnmatchcase
from pathlib import Path, PurePosixPath
from typing import Any

from . import policy_dirs
from .git_ops import EXIT_CLI_ERROR, EXIT_POLICY_FAIL, LcbError, run_git
from .triage import _glob_syntax_problem, _matches_glob, _normalize_rel

POLICY_PATH = ".lcb-policy.json"
POLICY_SCHEMA_VERSION = "1.0"
_ARGV_LIST_KEYS = ("verify_commands", "ci_commands")
_STR_LIST_KEYS = ("protected_paths", "locked_tests", "approvers")
_ALLOWED_KEYS = frozenset({"schema_version", *_ARGV_LIST_KEYS, *_STR_LIST_KEYS})


def _invalid(message: str, ref: str) -> LcbError:
    return LcbError(
        f"Invalid {POLICY_PATH} at {ref}: {message}",
        EXIT_POLICY_FAIL,
        code="invalid_policy",
        details={"ref": ref, "path": POLICY_PATH},
    )


def validate_policy(data: Any, ref: str = "?") -> dict[str, Any]:
    """Stdlib mirror of `schemas/policy.schema.json`. Returns the policy or raises `invalid_policy`.

    Beyond the schema, `protected_paths` and `locked_tests` must compile as triage globs: a pattern the
    matcher cannot compile (a reversed bracket range such as `[z-a]`) is refused here, at load, with an
    exact code instead of a runtime `re.error` on every later match. Both lists are repository-relative:
    an entry starting with `/` is refused for the same reason.
    """
    if not isinstance(data, dict):
        raise _invalid("expected a JSON object", ref)
    missing = [k for k in ("schema_version", *_ARGV_LIST_KEYS, *_STR_LIST_KEYS) if k not in data]
    if missing:
        raise _invalid(f"missing required keys: {', '.join(missing)}", ref)
    unknown = sorted(set(data) - _ALLOWED_KEYS)
    if unknown:
        raise _invalid(f"unknown keys: {', '.join(unknown)}", ref)
    if data["schema_version"] != POLICY_SCHEMA_VERSION:
        raise _invalid(f"schema_version must be {POLICY_SCHEMA_VERSION!r}", ref)
    for key in _ARGV_LIST_KEYS:
        val = data[key]
        if not isinstance(val, list) or not all(
            isinstance(argv, list) and argv and all(isinstance(a, str) for a in argv) for argv in val
        ):
            raise _invalid(f"{key} must be a list of non-empty argv lists of strings", ref)
    for key in _STR_LIST_KEYS:
        val = data[key]
        if not isinstance(val, list) or not all(isinstance(s, str) and s for s in val):
            raise _invalid(f"{key} must be a list of non-empty strings", ref)
    for key in ("protected_paths", "locked_tests"):
        for pattern in data[key]:
            problem = _glob_syntax_problem(pattern)
            if problem is not None:
                raise _invalid(f"{key} pattern {pattern!r} is not a valid glob ({problem})", ref)
            if pattern.startswith("/"):
                raise _invalid(
                    f"{key} pattern {pattern!r} must be repository-relative; "
                    "remove the leading '/'",
                    ref,
                )
    return data


def read_policy_at(root: Path, ref: str) -> dict[str, Any] | None:
    """Return the validated policy committed at `ref`, or None when `ref` has no policy (legacy mode).

    An unborn `HEAD` counts as "no policy". Any other unresolvable ref raises, so a broken
    scope cannot silently drop the policy.
    """
    res = run_git(root, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"])
    sha = res.stdout.strip()
    if res.returncode != 0 or not sha:
        if ref == "HEAD":
            return None
        raise LcbError(
            f"Cannot resolve policy ref '{ref}' in repository",
            EXIT_CLI_ERROR,
            code="invalid_base_ref",
            details={"base_ref": ref},
        )
    listing = run_git(root, ["ls-tree", "-z", sha, "--", POLICY_PATH])
    if listing.returncode != 0:
        raise LcbError(
            f"git ls-tree failed while reading {POLICY_PATH} at {ref}",
            EXIT_CLI_ERROR,
            code="git_error",
            details={"ref": ref, "stderr": listing.stderr.strip()},
        )
    entry = listing.stdout.split("\0", 1)[0]
    if not entry:
        return None
    fields = entry.partition("\t")[0].split()
    if len(fields) != 3 or fields[1] != "blob":
        raise _invalid("not a regular file", ref)
    blob = run_git(root, ["cat-file", "blob", fields[2]])
    if blob.returncode != 0:
        raise _invalid("cannot read blob", ref)
    try:
        data = json.loads(blob.stdout)
    except ValueError as exc:
        raise _invalid(f"malformed JSON ({exc})", ref) from exc
    return validate_policy(data, ref)


def policy_ref(scope: dict[str, Any] | None) -> str:
    """The ref the policy is read from outside CI: the active scope's base_ref, else HEAD."""
    if scope is not None:
        base = scope.get("base_ref")
        if isinstance(base, str) and base.strip():
            return base.strip()
    return "HEAD"


def is_policy_path(rel: str) -> bool:
    return _normalize_rel(rel) == POLICY_PATH


def _protected_match(norm: str, policy: dict[str, Any]) -> str | None:
    has_wild = any(ch in norm for ch in "*?[")
    if is_policy_path(norm) or (has_wild and _matches_glob(POLICY_PATH, norm)):
        return f"Blocked write to '{POLICY_PATH}': the policy file is protected; a human changes it in a reviewed commit"
    for pat in policy["protected_paths"]:
        if _matches_glob(norm, pat) or (has_wild and _matches_glob(pat, norm)):
            return f"Blocked write to protected path '{norm}' (policy protected_paths: '{pat}')"
    return None


def protected_write_reason(rel: str, policy: dict[str, Any] | None, root: Path | None = None) -> str | None:
    """Deny reason when `rel` touches policy-protected paths, or None.

    `rel` is repo-relative and may contain shell wildcards. When `root` is given and `rel` is a
    directory, every tracked file under it is checked too (`rm -rf migrations`).
    """
    if policy is None:
        return None
    norm = _normalize_rel(rel) or "."
    reason = _protected_match(norm, policy)
    if reason is not None or root is None or not (root / norm).is_dir():
        return reason
    listing = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-z", "--", norm])
    for item in listing.stdout.split("\0"):
        if item:
            reason = _protected_match(_normalize_rel(item), policy)
            if reason is not None:
                return reason
    return None


def protected_tracked_files(
    root: Path, policy: dict[str, Any], *, directories: set[str] | None = None,
) -> list[str]:
    """Tracked files (plus the policy file) that the policy protects."""
    listing = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-z"])
    files = {_normalize_rel(item) for item in listing.stdout.split("\0") if item}
    if directories is not None:
        # A rule such as db/*/schema/*.sql can cover the first SQL file in a
        # directory whose only tracked entry is a README. Keep the same snapshot.
        directories.update(f.rpartition("/")[0] for f in files)
    files.add(POLICY_PATH)
    return sorted(f for f in files if _protected_match(f, policy) is not None)


def relative_target_may_hit(target: str, protected_files: list[str], *, checkout: str | None = None) -> bool:
    """True when a relative `target`, resolved from an unknown directory, could name a protected file.

    Compares `target` (shell wildcards allowed) against every run of consecutive path components of
    every protected file, so `rm 001.sql` or `rm -rf migrations` after `cd "$X"` is caught.
    """
    norm = _normalize_rel(target.strip().strip("\"'"))
    if not norm or not protected_files:
        return False
    if norm in (".", "..") or norm.startswith("../"):
        return True
    # The unknown cwd can be the checkout's parent. In that case the tail
    # must match a prefix starting at the root, never an arbitrary suffix.
    # Keep the original spelling for all existing in-tree comparisons.
    first, _, tail = os.path.normpath(norm).partition("/")
    from_parent = bool(checkout and fnmatchcase(checkout, first))
    if from_parent and not tail:
        return True
    for f in protected_files:
        parts = PurePosixPath(f).parts
        if from_parent and any(fnmatchcase("/".join(parts[:j]), tail) for j in range(1, len(parts) + 1)):
            return True
        for i in range(len(parts)):
            for j in range(i + 1, len(parts) + 1):
                if fnmatchcase("/".join(parts[i:j]), norm):
                    return True
    return False


def _literal_prefix(pattern: str) -> str:
    norm = _normalize_rel(pattern)
    cut = min((norm.find(ch) for ch in "*?[" if ch in norm), default=len(norm))
    return norm[:cut]


def possible_creation_leaf(name: str, policy: dict[str, Any]) -> bool:
    """Reject a leaf mismatch once, before testing the possible parent directories."""
    if any(c in name for c in "*?["):
        return True
    leaf = name.rpartition("/")[2]
    for pattern in policy["protected_paths"]:
        # Literal policies also cover descendants. Bracket patterns retain
        # legacy matches, including classes containing a separator.
        if "[" in pattern or pattern.endswith(("/", "\\")) or not any(c in pattern for c in "*?"):
            return True
        if _matches_glob(leaf, _normalize_rel(pattern).rpartition("/")[2]):
            return True
    return False


def creation_directories(root: Path, policy: dict[str, Any], tracked: set[str]) -> tuple[str, ...]:
    """Index possible working directories once, without walking the working tree."""
    bases = {""}
    for pattern in policy["protected_paths"]:
        prefix = _literal_prefix(pattern)
        if prefix.startswith("/") or ".." in prefix.split("/"):
            continue
        # A named directory can be empty. A wildcard directory can already
        # have tracked children, none of which matches the protected leaf.
        parent = prefix.rpartition("/")[0]
        bases.add(parent)
        if prefix and (root / prefix).is_dir():
            bases.add(prefix.rstrip("/"))
        if "**" in pattern or any(c in _normalize_rel(pattern).rpartition("/")[0] for c in "*?["):
            bases.update(d for d in tracked if not parent or d.startswith(parent + "/"))
    for directory in tuple(bases):
        while "/" in directory:
            directory = directory.rpartition("/")[0]
            if directory in bases:
                break
            bases.add(directory)
    return tuple(sorted(bases))


def creation_candidates(root: Path, name: str, bases: tuple[str, ...]) -> Iterator[str]:
    """Place a new leaf under possible working directories, including the checkout's parent."""
    first, _, tail = name.partition("/")
    if tail and fnmatchcase(root.name, first):
        yield tail
    for base in bases:
        yield f"{base}/{name}" if base else name


def _possible_parent_suffix(suffix: str, pattern: str) -> bool:
    """A fixed trailing directory component must agree before any directory is listed."""
    if not suffix or any(c in suffix for c in "*?["):
        return True
    for name, part in zip(reversed(suffix.split("/")), reversed(pattern.split("/")), strict=False):
        if "**" in part:
            break
        if not _matches_glob(name, part):
            return False
    return True


def wildcard_creation_hit(
    root: Path, name: str, policy: dict[str, Any], work: list[int], cache: dict[str, tuple[str, ...]],
) -> bool:
    """Consult unindexed directories only after the fast checks have found no destination."""
    suffix, _, leaf = name.rpartition("/")
    for pattern in policy["protected_paths"]:
        norm = _normalize_rel(pattern)
        if pattern.endswith(("/", "\\")):
            norm += "/**"
        parent = norm.rpartition("/")[0]
        if not any(c in parent for c in "*?["):
            continue
        if not possible_creation_leaf(name, {"protected_paths": [pattern]}):
            continue
        if suffix and norm.endswith("/**"):
            parent = norm  # The target may be deeper than the last named directory.
        if not _possible_parent_suffix(suffix, parent):
            continue
        if parent not in cache:
            cache[parent] = policy_dirs.matching_directories(root, parent, work)
        for directory in cache[parent]:
            work[0] -= 1
            if work[0] < 0:
                raise policy_dirs.DirectoryLimit
            if suffix:
                tail = "/".join(directory.split("/")[-len(suffix.split("/")):])
                if not _matches_glob(tail, suffix):
                    continue
            candidate = f"{directory}/{leaf}" if directory else leaf
            if _protected_match(candidate, policy):
                return True
    return False


def inline_write_regex(policy: dict[str, Any]) -> re.Pattern[str]:
    """Heuristic regex for inline-script writes (python -c, node -e, ...) to protected paths.

    Matches only write-like uses: `open(<path>, "w"/"a"/"x"/"+")`, path passed to a write/remove/rename
    style call, or `Path(<path>).write_text(...)`-style method calls. Reads stay allowed.
    """
    literals = {POLICY_PATH}
    literals.update(lit for lit in (_literal_prefix(p) for p in policy["protected_paths"]) if lit)
    lit = "(?:" + "|".join(re.escape(x) for x in sorted(literals)) + ")"
    q = "['\"]"
    return re.compile(
        rf"\bopen\s*\(\s*{q}[^'\"]*{lit}[^'\"]*{q}\s*,\s*(?:mode\s*=\s*)?{q}[^'\"]*[wax+]"
        rf"|\b(?:write\w*|unlink|rmtree|remove|rmSync|truncate|rename|copy\w*|move|appendFile\w*)\s*\([^)]*{lit}"
        rf"|{lit}[^'\"]*{q}\s*\)\s*\.\s*(?:write\w*|unlink|rename|replace|touch|open\s*\(\s*{q}[^'\"]*[wax+])"
    )


def verify_command_allowed(argv: list[str], policy: dict[str, Any]) -> bool:
    """True when `argv` starts with one of the policy's `verify_commands` prefixes (exact tokens)."""
    return any(argv[: len(prefix)] == prefix for prefix in policy["verify_commands"])


def require_verify_command(cmd: list[str] | str, policy: dict[str, Any] | None, ref: str) -> None:
    """Raise `verify_command_not_allowed` unless `cmd` (argv, or a shell-quoted string) is policy-approved.

    Without a policy (legacy mode) every command is allowed.
    """
    if policy is None:
        return
    argv: list[str] | None
    if isinstance(cmd, str):
        try:
            argv = shlex.split(cmd)
        except ValueError:
            argv = None
    else:
        argv = list(cmd)
    if argv and verify_command_allowed(argv, policy):
        return
    raise LcbError(
        f"Verification command {cmd!r} is not allowed by {POLICY_PATH} at {ref}. "
        f"Next: use a command that starts with one of verify_commands {policy['verify_commands']}; "
        "a human changes that list in a reviewed commit.",
        EXIT_POLICY_FAIL,
        code="verify_command_not_allowed",
        details={"cmd": cmd, "verify_commands": policy["verify_commands"], "ref": ref},
    )
