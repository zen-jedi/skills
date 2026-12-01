"""Committed repository policy (`.lcb-policy.json`), always read from git, never the working tree."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .git_ops import EXIT_CLI_ERROR, EXIT_POLICY_FAIL, LcbError, run_git
from .triage import _matches_glob, _normalize_rel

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
    """Stdlib mirror of `schemas/policy.schema.json`. Returns the policy or raises `invalid_policy`."""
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
