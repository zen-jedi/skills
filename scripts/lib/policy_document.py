"""Decode a committed policy through the caller's Git reader and project exact profile paths."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from subprocess import CompletedProcess
from typing import Any

from .errors import EXIT_CLI_ERROR, EXIT_POLICY_FAIL, LcbError
from .scope_paths import _glob_syntax_problem, _normalize_rel

_WILDCARDS = "*?["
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


def read_policy_at(
    root: Path, ref: str, run_git: Callable[[Path, list[str]], CompletedProcess[str]]
) -> dict[str, Any] | None:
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


def is_policy_glob(pattern: str) -> bool:
    """True for a glob entry; False for a directory pattern (`dir/`, `dir/**`, `**`) or an exact path."""
    norm = _normalize_rel(pattern).lstrip("/")
    if not any(ch in norm for ch in _WILDCARDS):
        return False
    if norm == "**":
        return False
    return not (norm.endswith("/**") and not any(ch in norm[:-3] for ch in _WILDCARDS))


def denied_paths(policy: dict[str, Any] | None) -> set[str]:
    """Exact policy paths only. Directory patterns name their directory."""
    paths = {POLICY_PATH}
    if policy is None:
        return paths
    for pattern in [*policy["protected_paths"], *policy["locked_tests"]]:
        if is_policy_glob(pattern):
            continue
        norm = _normalize_rel(pattern).lstrip("/")
        if norm and norm != "**":
            paths.add(norm.removesuffix("/**"))
    return paths
