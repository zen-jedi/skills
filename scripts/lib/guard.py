"""LCB scope, verify, and guard subsystems (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import ast
import glob
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import time
from contextlib import nullcontext
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any

from .approval import approval_id, approved_targets, verify_approval
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    compute_tree_hash,
    git_state_dir,
    head_sha,
    is_test_path,
    is_tool_cache_file,
    json_emit,
    realpath_in_repo,
    repo_root,
    run_git,
    write_state_file,
)
from .junit import (
    PROBE_ENV,
    JUnitReportError,
    Probe,
    case_is_test,
    ci_report_args,
    executed_cases,
    executed_tests,
    fresh_report_path,
    node_id_for,
    node_id_is,
    read_probe,
    split_node_id,
    with_report,
    write_probe,
)
from .policy import (
    POLICY_PATH,
    inline_write_regex,
    is_policy_path,
    policy_ref,
    protected_tracked_files,
    protected_write_reason,
    read_policy_at,
    relative_target_may_hit,
    require_verify_command,
)
from .triage import (
    RELEASABLE_LANES,
    SCOPE_REL,
    _dirty_status_paths,
    _is_lcb_path,
    _matches_glob,
    _normalize_rel,
    _utc_now_iso,
    clear_scope_record,
    read_active_scope,
    scope_state,
    tamper_next_step,
    write_scope,
)

_WRITE_TOOLS = frozenset(
    {
        "write_file",
        "edit_file",
        "write_to_file",
        "replace_file_content",
        "multi_replace_file_content",
        "sed_file",
        "notebook_edit",
    }
)
_ZCODE_WRITE_TOOLS = frozenset({"write", "edit", "notebookedit"})
_PATCH_TOOLS = frozenset({"applypatch", "apply_patch", "patch"})
_ZCODE_PATCH_TOOLS = _PATCH_TOOLS
_ZCODE_SHELL_TOOLS = frozenset({"bash", "run_command"})
_OPENCODE_MULTIEDIT_TOOLS = frozenset({"multiedit"})
_PATH_ARG_KEYS = ("Path", "path", "file_path", "filePath", "notebook_path", "TargetFile", "target_file")
_APPLY_PATCH_TEXT_KEYS = ("patchText", "patch", "input", "diff", "patch_text", "raw_patch")
_APPLY_PATCH_HEADER_RE = re.compile(r"^\*\*\*\s+(?:(?:Update|Add|Delete)\s+File|Move\s+to):\s*(.+?)\s*$")
_UNIFIED_DIFF_HEADER_RE = re.compile(r"^(?:\+\+\+|---)\s+(.+?)\s*$")
_REQUIRED_SCOPE_KEYS = ("lane", "allowed_paths", "locked_test_paths", "max_nontest_files", "base_ref")
_SHELL_SPLIT_RE = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")
_REDIRECT_RE = re.compile(r"(?:^|\s)(?:\d+|&)?>>?\|?\s*([^\s;&|]+)")
_INLINE_LCB_WRITE_RE = re.compile(
    r"(?:\bopen\s*\([^)]*\.lcb|\bwrite(?:File|Text|Bytes)|unlink|rmtree|remove|rmSync|rmdir|truncate|rename)[^;\n]*\.lcb"
    r"|\.lcb[^;\n]*(?:open\s*\(|write|unlink|rmtree|remove|rmSync|rmdir|truncate|rename)",
    re.IGNORECASE,
)
_PROJECT_MEMORY_ROOTS = (
    (".zcode", "cli", "memories", "projects"),
    (".zcode", "memories", "projects"),
    (".zcode", "projects"),
    (".claude", "projects"),
)
_AGENT_MEMORY_ROOTS = (
    (".zcode", "agent-memory"),
    (".zcode", "cli", "agent-memory"),
    (".claude", "agent-memory"),
)
_BRAIN_MEMORY_ROOTS = ((".gemini", "antigravity", "brain"),)
_EXTERNAL_WRITE_ENV_VAR = "LCB_ALLOW_EXTERNAL_WRITE_PATHS"
# The quirks log: writable under any active scope except `stop_for_human`, and not counted toward the cap.
QUIRKS_REL = "QUIRKS.md"

# "Next:" hints. Every hook deny reason ends with one (`_with_next`); emitters add `_NEXT_GENERIC` if a
# reason has none.
_NEXT_LCB_STATE = (
    "change LCB state only through lcb.py (`triage`, `scope lock-tests`, `scope release`, `verify`, "
    "`goldfish pack`)."
)
_NEXT_STOP = (
    "stop editing and ask a human to review the stop: they sign the approval_request from "
    "`lcb.py triage --dry-run` (`git tag -s -m \"lcb-approve <id>\" <tag>`), then run "
    "`lcb.py triage --approval <tag>`, or `lcb.py scope release --approval <tag>`."
)
_NEXT_PAYLOAD = (
    "the harness sent a hook payload the guard cannot read; check that the adapter's hooks.json passes the "
    "tool call JSON on stdin (see adapters/README.md), then retry the tool call."
)
_NEXT_BROKEN_STATE = (
    "run `lcb.py scope show` and `lcb.py guard` to see the error, then ask a human: a broken .lcb/scope.json "
    "is released with `lcb.py scope release --approval <tag>`, and a broken .lcb-policy.json or base_ref is "
    "fixed by a human in a reviewed commit."
)
_NEXT_EDIT_TOOLS = "make the change with the file edit tools (Write/Edit), whose target paths the guard can check."
_NEXT_LITERAL_CD = (
    "use a literal directory (`cd src && ...`) or a repo-relative or absolute path, so the guard can see "
    "the target."
)
_NEXT_NO_BYPASS = "run the git command without the bypass and fix what the git hooks report."
_NEXT_GENERIC = (
    "run `lcb.py guard` to see the active scope's checks; keep the call within the scope, or record what you "
    "need in QUIRKS.md for a human."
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


def _record_hint(scope: dict[str, Any] | None) -> str:
    """Where the agent writes down work it may not do: QUIRKS.md, except when the scope stopped for a human."""
    if scope is not None and scope.get("lane") == "stop_for_human":
        return "report it to a human; the scope stopped for human review"
    return "record it in QUIRKS.md"


def _quirks_exempt(root: Path, scope: dict[str, Any]) -> bool:
    """True when a changed QUIRKS.md is exempt from out_of_scope and the cap at stop/commit time.

    Same rules as the pretool: a regular single-link file, not protected by the policy at the scope's base.
    """
    if not _is_quirks_log(root, QUIRKS_REL):
        return False
    return protected_write_reason(QUIRKS_REL, read_policy_at(root, policy_ref(scope)), root) is None


def _is_quirks_log(root: Path, rel: str) -> bool:
    """True when `rel` is the repo-root QUIRKS.md and it is absent or a regular file with one link.

    A symlink or hard link would let a write to QUIRKS.md change another file, so neither counts.
    """
    if _normalize_rel(rel) != QUIRKS_REL:
        return False
    try:
        st = (root / QUIRKS_REL).lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and st.st_nlink == 1


def _read_json_file(path: Path, *, missing_code: str, invalid_code: str, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise LcbError(
            f"Missing {label}: {path}",
            EXIT_CLI_ERROR,
            code=missing_code,
            details={"path": str(path)},
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise LcbError(
            f"Malformed {label} JSON at {path}: {exc}",
            EXIT_CLI_ERROR,
            code=invalid_code,
            details={"path": str(path), "error": str(exc)},
        ) from exc
    if not isinstance(data, dict):
        raise LcbError(
            f"Invalid {label}: expected JSON object at {path}",
            EXIT_CLI_ERROR,
            code=invalid_code,
            details={"path": str(path)},
        )
    return data


def _load_and_validate_scope(scope_path: Path) -> dict[str, Any]:
    scope = _read_json_file(
        scope_path,
        missing_code="missing_scope",
        invalid_code="invalid_scope",
        label="scope.json",
    )
    return _validate_scope(scope)


def _validate_scope(scope: dict[str, Any]) -> dict[str, Any]:
    missing = [k for k in _REQUIRED_SCOPE_KEYS if k not in scope]
    if missing:
        raise LcbError(
            f"Invalid scope.json missing required keys: {', '.join(missing)}",
            EXIT_CLI_ERROR,
            code="invalid_scope",
            details={"missing": missing},
        )
    if not isinstance(scope["allowed_paths"], list) or not isinstance(scope["locked_test_paths"], list):
        raise LcbError(
            "Invalid scope.json: allowed_paths and locked_test_paths must be lists",
            EXIT_CLI_ERROR,
            code="invalid_scope",
        )
    if not isinstance(scope["max_nontest_files"], int) or isinstance(scope["max_nontest_files"], bool):
        raise LcbError(
            "Invalid scope.json: max_nontest_files must be an integer",
            EXIT_CLI_ERROR,
            code="invalid_scope",
        )
    return scope


def _active_guard_scope(root: Path, scope_path: Path) -> dict[str, Any] | None:
    """The scope the guard enforces, or None when no scope is active.

    A tampered scope (`scope_state`: `.lcb/scope.json` missing, replaced or a symlink while triage's
    record exists) is the recorded copy turned `stop_for_human`. A recorded scope that still matches is
    validated from the bytes that were compared, so it cannot be swapped between check and use.
    """
    state = scope_state(root)
    if state.tampered is not None:
        return state.scope
    if state.recorded and scope_path == root / SCOPE_REL:
        return _validate_scope(state.scope or {})
    if not scope_path.is_file():
        return None
    return _load_and_validate_scope(scope_path)


def _guard_path(root: Path, raw: str) -> Path:
    """`realpath_in_repo`, except that a tampered scope (e.g. `.lcb` linked outside the repository) keeps
    the lexical path, so the guard reports the stop and its way out instead of a path error."""
    try:
        return realpath_in_repo(root, raw)
    except LcbError:
        if scope_state(root).tampered is None:
            raise
        return Path(os.path.normpath(Path(raw) if Path(raw).is_absolute() else root / raw))


def _tamper_error(scope: dict[str, Any]) -> LcbError:
    return LcbError(
        f"LCB scope state was removed or replaced: {scope.get('tampered')}. The scope stopped for a human. "
        f"Next: {tamper_next_step(scope)}",
        EXIT_STOP_FOR_HUMAN,
        code="scope_state_tampered",
        details={"tampered": scope.get("tampered"), "scope_path": SCOPE_REL},
    )


def _state_rel(root: Path, raw: str) -> str:
    """Repo-relative path of an lcb state file argument, without resolving symlinks (the writer refuses them)."""
    realpath_in_repo(root, raw)  # containment check on the physical path
    cand = Path(raw) if Path(raw).is_absolute() else root / raw
    lexical = Path(os.path.normpath(cand))
    if not lexical.is_relative_to(root):  # e.g. an absolute path through a symlinked prefix of the root
        lexical = lexical.parent.resolve() / lexical.name
    rel = lexical.relative_to(root).as_posix() if lexical.is_relative_to(root) else ""
    if not rel.startswith(".lcb/"):
        raise LcbError(
            f"Invalid state path: {raw}; lcb writes its state only under .lcb/. Next: omit the option to use the "
            "default path.",
            EXIT_CLI_ERROR,
            code="invalid_path",
            details={"path": raw},
        )
    return rel


def _resolve_commit_sha(root: Path, ref: str) -> str | None:
    res = run_git(root, ["rev-parse", "--verify", f"{ref}^{{commit}}"])
    if res.returncode != 0:
        return None
    sha = res.stdout.strip()
    return sha or None


def _git_nul_paths(root: Path, args: list[str], *, skip_tool_caches: bool = False) -> set[str]:
    res = run_git(root, ["-c", "core.quotePath=false", *args])
    if res.returncode != 0 or not res.stdout:
        return set()
    paths: set[str] = set()
    for raw in res.stdout.split("\0"):
        # Classify git's own `/`-separated path: normalizing first would turn `x\.mypy_cache/` into a cache dir.
        if skip_tool_caches and is_tool_cache_file(raw):
            continue
        norm = _normalize_rel(raw)
        if norm and not _is_lcb_path(norm):
            paths.add(norm)
    return paths


def _collect_working_changes(root: Path) -> set[str]:
    # `--no-renames`: a rename names both its old and new path.
    staged = _git_nul_paths(root, ["diff", "--cached", "--no-renames", "--name-only", "-z"])
    unstaged = _git_nul_paths(root, ["diff", "--no-renames", "--name-only", "-z"])
    untracked = _git_nul_paths(root, ["ls-files", "--others", "--exclude-standard", "-z"], skip_tool_caches=True)
    return staged | unstaged | untracked


def _collect_diff_changes(root: Path, ref_spec: str | None) -> set[str]:
    if not ref_spec:
        return set()
    if ".." in ref_spec and "..." not in ref_spec:
        left, right = ref_spec.split("..", 1)
        if not left or not right:
            return set()
        if _resolve_commit_sha(root, left) is None or _resolve_commit_sha(root, right) is None:
            return set()
        return _git_nul_paths(root, ["diff", "--no-renames", "--name-only", "-z", ref_spec])

    cur_head = head_sha(root)
    if cur_head is None:
        return set()
    if _resolve_commit_sha(root, ref_spec) is None:
        raise LcbError(
            f"Cannot resolve base_ref '{ref_spec}' in repository",
            EXIT_CLI_ERROR,
            code="invalid_base_ref",
            details={"base_ref": ref_spec},
        )
    return _git_nul_paths(root, ["diff", "--no-renames", "--name-only", "-z", f"{ref_spec}..HEAD"])


def _commands_match(receipt_cmd: Any, scope_cmd: str | None) -> bool:
    if not scope_cmd or not scope_cmd.strip():
        return True
    expected = scope_cmd.strip()
    if isinstance(receipt_cmd, str):
        return receipt_cmd.strip() == expected
    if isinstance(receipt_cmd, list):
        cmd_strs = [str(x) for x in receipt_cmd]
        if " ".join(cmd_strs).strip() == expected:
            return True
        try:
            if cmd_strs == shlex.split(expected):
                return True
        except ValueError:
            pass
        if len(cmd_strs) == 3 and cmd_strs[0] in ("sh", "bash") and cmd_strs[1] == "-c":
            return cmd_strs[2].strip() == expected
    return False


def _check_verify_receipt(
    root: Path,
    receipt_path: Path,
    current_tree_hash: str,
    scope_cmd: str | None,
) -> tuple[bool, str | None]:
    """Return (verify_fresh, failure_reason_or_none)."""
    if not receipt_path.is_file():
        return False, f"Verification receipt missing: {receipt_path.relative_to(root).as_posix()}"
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return False, f"Malformed verify_receipt.json: {exc}"
    if not isinstance(receipt, dict):
        return False, "Invalid verify_receipt.json: expected JSON object"

    if receipt.get("passed") is not True or receipt.get("exit_code") != 0:
        return False, "Latest verification receipt did not pass (passed != true or exit_code != 0)"

    rec_cwd = receipt.get("cwd")
    if not isinstance(rec_cwd, str) or not rec_cwd:
        return False, "Verification receipt missing cwd"
    try:
        if Path(rec_cwd).resolve(strict=False) != root.resolve():
            return False, f"Verification receipt cwd mismatch ({rec_cwd} != {root})"
    except OSError:
        return False, f"Verification receipt invalid cwd: {rec_cwd}"

    rec_hash = receipt.get("tree_hash")
    if rec_hash != current_tree_hash:
        return False, f"Stale verification receipt: tree_hash {rec_hash} != current {current_tree_hash}"

    if not _commands_match(receipt.get("cmd"), scope_cmd):
        return False, f"Verification receipt cmd {receipt.get('cmd')!r} does not match scope.verification_cmd {scope_cmd!r}"

    return True, None


def _rel_display(root: Path, path: Path) -> str:
    try:
        return _normalize_rel(path.relative_to(root).as_posix())
    except ValueError:
        return str(path)


def _locked_files_changed_between(root: Path, scope: dict[str, Any], new_sha: str) -> list[str] | None:
    """Currently locked files whose content differs between the scope's locked base and `new_sha`.

    The locked base is `locked_tests_base_ref`, else `base_ref` (what the guard diffs against).
    Returns None when that base cannot be resolved or diffed, so the caller fails closed.
    """
    patterns = [str(p) for p in scope["locked_test_paths"]]
    if not patterns:
        return []
    old = scope.get("locked_tests_base_ref") or scope.get("base_ref")
    old_sha = _resolve_commit_sha(root, str(old)) if old else None
    if old_sha is None:
        return None
    if old_sha == new_sha:
        return []
    res = run_git(
        root, ["-c", "core.quotePath=false", "diff", "--no-renames", "--name-only", "-z", old_sha, new_sha, "--"]
    )
    if res.returncode != 0:
        return None
    changed = {_normalize_rel(raw) for raw in res.stdout.split("\0") if raw}
    return sorted(rel for rel in changed if any(_matches_glob(rel, pat) for pat in patterns))


def _handle_scope_lock_tests(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    scope_file = realpath_in_repo(root, args.scope)
    state = scope_state(root)
    is_active_scope = scope_file == root / SCOPE_REL
    if is_active_scope and state.tampered is not None and state.scope is not None:
        raise _tamper_error(state.scope)
    scope = _validate_scope(state.scope or {}) if is_active_scope and state.recorded else _load_and_validate_scope(scope_file)

    sha = _resolve_commit_sha(root, args.ref)
    if sha is None:
        raise LcbError(
            f"Cannot resolve --ref '{args.ref}' to a commit SHA",
            EXIT_CLI_ERROR,
            code="invalid_ref",
            details={"ref": args.ref},
        )

    if read_policy_at(root, policy_ref(scope)) is not None:
        moved = _locked_files_changed_between(root, scope, sha)
        if moved is None or moved:
            reason = (
                f"locked files changed since the locked base: {moved}"
                if moved
                else "the current locked base cannot be resolved"
            )
            raise LcbError(
                f"Cannot move locked_tests_base_ref to {sha}: {reason}. A new base must keep every locked "
                "file byte-identical; revert the locked files, or release the scope with `scope release` "
                "and triage again.",
                EXIT_POLICY_FAIL,
                code="scope_widening_blocked",
                details={"ref": sha, "changed_locked_files": moved or []},
            )

    locked = list(scope["locked_test_paths"])
    if args.paths is not None:
        for raw in args.paths:
            norm = _normalize_rel(raw)
            if not norm:
                continue
            prefix = norm.split("*", 1)[0].split("?", 1)[0].split("[", 1)[0].rstrip("/")
            if prefix:
                realpath_in_repo(root, prefix)
            if norm not in locked:
                locked.append(norm)

    scope["locked_test_paths"] = locked
    scope["locked_tests_base_ref"] = sha
    scope["updated_at"] = _utc_now_iso()

    text = json.dumps(scope, indent=2) + "\n"
    if is_active_scope:
        has_policy = state.recorded or read_policy_at(root, policy_ref(scope)) is not None
        write_scope(root, text, record=has_policy)
    else:
        write_state_file(root, _state_rel(root, args.scope), text)
    payload = {
        "ok": True,
        "scope_path": _rel_display(root, scope_file),
        "locked_test_paths": locked,
        "locked_tests_base_ref": sha,
        "scope": scope,
    }
    json_emit(payload, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def _handle_scope_show(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    scope_file = realpath_in_repo(root, args.scope)
    scope = _active_guard_scope(root, scope_file) if scope_file == root / SCOPE_REL else None
    if scope is None:
        scope = _load_and_validate_scope(scope_file)
    result: dict[str, Any] = {"ok": True, "scope_path": _rel_display(root, scope_file), "scope": scope}
    if scope.get("tampered"):
        result["tampered"] = scope["tampered"]
        result["next"] = tamper_next_step(scope)
        if scope.get("targets") is not None:
            from .approval import approval_request

            try:
                result["approval_request"] = approval_request(str(scope["base_ref"]), scope["targets"])
            except (TypeError, ValueError):
                pass
    json_emit(result, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def _hidden_tracked_changes(root: Path) -> list[str]:
    """Tracked files outside .lcb/ whose edits `git status` cannot see (assume-unchanged / skip-worktree).

    Content on disk is hashed and compared with HEAD. A skip-worktree file absent from disk is a
    sparse checkout and counts as clean; any other absent or symlinked flagged file counts as dirty.
    """
    listing = run_git(root, ["-c", "core.quotePath=false", "ls-files", "-v", "-z"])
    hidden: list[str] = []
    for item in listing.stdout.split("\0"):
        if len(item) < 3:
            continue
        tag, rel = item[0], _normalize_rel(item[2:])
        if _is_lcb_path(rel) or not (tag.islower() or tag == "S"):
            continue
        path = root / rel
        if path.is_symlink() or not path.is_file():
            if tag != "S" or path.exists() or path.is_symlink():
                hidden.append(rel)
            continue
        head_blob = run_git(root, ["rev-parse", "-q", "--verify", f"HEAD:{rel}"]).stdout.strip()
        disk_blob = run_git(root, ["hash-object", "--", rel]).stdout.strip()
        if not head_blob or head_blob != disk_blob:
            hidden.append(rel)
    return hidden


def _scope_request_id(scope: dict[str, Any]) -> str:
    """The approval id of the request that created `scope` (its base_ref and targets); "" when unknown."""
    base, targets = scope.get("base_ref"), scope.get("targets")
    if not isinstance(base, str) or not isinstance(targets, list) or not all(isinstance(t, str) for t in targets):
        return ""
    return approval_id(base, targets)


def _handle_scope_release(args: argparse.Namespace) -> int:
    """Delete the active scope and its receipt: from a releasable lane, or with a verified human approval
    for the scope's request, and only on a clean tracked tree."""
    root = repo_root(args.repo)
    scope = read_active_scope(root)
    approval: dict[str, str] | None = None
    if scope is not None:
        lane = scope.get("lane")
        if lane not in RELEASABLE_LANES:
            if args.approval is None and scope.get("tampered"):
                raise _tamper_error(scope)
            if args.approval is None:
                raise LcbError(
                    f"The active scope ({SCOPE_REL}, lane {lane!r}) stopped for a human; releasing it requires "
                    "a human approval. Next: a human signs the approval_request from `triage --dry-run` "
                    "(`git tag -s -m \"lcb-approve <id>\" <tag>`), then run `scope release --approval <tag>`.",
                    EXIT_STOP_FOR_HUMAN,
                    code="approval_required",
                    details={"lane": lane, "scope_path": SCOPE_REL},
                )
            request_id = _scope_request_id(scope)
            if not request_id and scope.get("tampered"):
                raise _tamper_error(scope)
            approval = verify_approval(root, read_policy_at(root, policy_ref(scope)), args.approval, request_id)
        dirty = sorted(set(_dirty_status_paths(root, untracked=False)) | set(_hidden_tracked_changes(root)))
        if dirty:
            raise LcbError(
                "Tracked files outside .lcb/ differ from HEAD; commit or revert them before `scope release`.",
                EXIT_POLICY_FAIL,
                code="release_requires_clean_tree",
                details={"paths": sorted(dirty)[:50], "count": len(dirty)},
            )
    removed: list[str] = []
    if (root / ".lcb").is_symlink():
        if approval is None:
            raise LcbError(".lcb is a symlink; refusing to delete through it", EXIT_POLICY_FAIL, code="invalid_path")
        (root / ".lcb").unlink()  # an approved release of a tampered scope removes the link itself
        removed.append(".lcb")
    else:
        for rel in (SCOPE_REL, ".lcb/verify_receipt.json"):
            path = root / rel  # unresolved on purpose: unlink a symlink itself, never its target
            if path.is_symlink() or path.is_file():
                path.unlink()
                removed.append(rel)
    # Last: if anything above fails, the record still stops the scope instead of lifting it.
    clear_scope_record(root)
    result: dict[str, Any] = {"ok": True, "released": scope is not None, "removed": removed}
    if approval is not None:
        result["approval"] = approval
    json_emit(result, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


_PYTHON_EXE_RE = re.compile(r"^python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?$", re.IGNORECASE)
# `python -<flags>m <module>`: flags that take no argument may be bundled before `m`.
_PYTHON_BUNDLED_M_RE = re.compile(r"^-[bBdEhiIOPqRsSuvx]*m(.*)$")
# Environment that changes what pytest runs without showing in argv; dropped under a policy.
_PYTEST_ENV_OVERRIDES = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")


def _is_pytest_command(argv: list[str]) -> bool:
    """True for `pytest ...`, `py.test ...` and `<python> [-flags] -m pytest ...`."""
    if not argv:
        return False
    exe = Path(argv[0]).name
    if exe.lower() in ("pytest", "py.test", "pytest.exe", "py.test.exe"):
        return True
    if not _PYTHON_EXE_RE.match(exe):
        return False
    i = 1
    while i < len(argv):
        arg = argv[i]
        bundled = _PYTHON_BUNDLED_M_RE.match(arg)
        if bundled:
            module = bundled.group(1) or (argv[i + 1] if i + 1 < len(argv) else "")
            return module == "pytest"
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            continue
        if not arg.startswith("-") or arg == "-" or arg.startswith("-c"):
            return False
        i += 1
    return False


def _handle_verify(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    receipt_file = realpath_in_repo(root, args.receipt)
    receipt_rel = _state_rel(root, args.receipt)
    if (root / receipt_rel).is_symlink():  # refuse before running anything; the writer re-checks
        raise LcbError(
            f"{receipt_rel} is a symlink; lcb never writes its state through one. Next: remove the link with "
            "`lcb.py scope release` or ask a human, then run verify again.",
            EXIT_POLICY_FAIL,
            code="invalid_path",
            details={"path": receipt_rel},
        )
    # Validate --scope path safety if passed; scope does not have to exist for standalone verify.
    realpath_in_repo(root, args.scope)

    cmd_list = list(args.cmd or [])
    if cmd_list and cmd_list[0] == "--":
        cmd_list = cmd_list[1:]
    if not cmd_list:
        raise LcbError(
            "Missing verification command after `--`",
            EXIT_CLI_ERROR,
            code="missing_cmd",
        )

    # The policy comes from git: the active scope's base_ref, else HEAD (unreadable scope -> HEAD).
    active_scope = read_active_scope(root)
    ref = policy_ref(active_scope or None)
    policy = read_policy_at(root, ref)
    require_verify_command(cmd_list, policy, ref)
    run_env = os.environ.copy()
    env_removed: list[str] = []
    if policy is not None:
        env_removed = [k for k in _PYTEST_ENV_OVERRIDES if k in run_env]
        for key in env_removed:
            run_env.pop(key)

    pre_tree_hash = compute_tree_hash(root, exclude_lcb=True)
    current_head = head_sha(root)
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()

    # pytest: count executed tests from a JUnit report lcb owns, never from stdout (test code controls it).
    is_pytest = _is_pytest_command(cmd_list)
    tests_executed: int | None = None
    report_error: str | None = None
    # Only pytest gets a report directory, so TMPDIR cannot affect other runners.
    with fresh_report_path(root) if is_pytest else nullcontext() as report:
        run_argv = with_report(cmd_list, report) if report is not None else cmd_list
        try:
            proc = subprocess.run(
                run_argv,
                cwd=str(root),
                env=run_env,
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
        except FileNotFoundError as exc:
            raise LcbError(
                f"Verification executable not found: {cmd_list[0]}",
                EXIT_MISSING_BINARY,
                code="missing_binary",
                details={"executable": cmd_list[0], "cmd": cmd_list},
            ) from exc
        if report is not None:
            try:
                tests_executed = executed_tests(report)
            except JUnitReportError as exc:
                report_error = str(exc)

    duration_ms = round((time.monotonic() - t0) * 1000.0, 3)
    finished_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    post_tree_hash = compute_tree_hash(root, exclude_lcb=True)
    tree_mutated = post_tree_hash != pre_tree_hash
    passed = (proc.returncode == 0) and (not tree_mutated or bool(args.allow_tree_mutation))

    # Empty oracle: a recognized runner that exits 0 without executing a test proves nothing.
    # A missing or unreadable report fails closed (and is an empty oracle when the command exited 0).
    if report_error is not None:
        passed = False
    empty_oracle = proc.returncode == 0 and is_pytest and (report_error is not None or tests_executed == 0)
    if empty_oracle:
        passed = False

    combined_output = ""
    if proc.stdout:
        combined_output += proc.stdout
    if proc.stderr:
        if combined_output and not combined_output.endswith("\n"):
            combined_output += "\n"
        combined_output += proc.stderr
    output_tail = combined_output[-4000:]

    receipt: dict[str, Any] = {
        "schema_version": "1.0",
        "cmd": cmd_list,
        "exit_code": int(proc.returncode),
        "passed": bool(passed),
        "tree_hash": post_tree_hash,
        "pre_tree_hash": pre_tree_hash,
        "post_tree_hash": post_tree_hash,
        "tree_mutated": bool(tree_mutated),
        "allow_tree_mutation": bool(args.allow_tree_mutation),
        "head_sha": current_head,
        "cwd": str(root),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": duration_ms,
        "tests_executed": tests_executed,
        "test_report_error": report_error,
        "env_removed": env_removed,
        "output_tail": output_tail,
    }

    write_state_file(root, receipt_rel, json.dumps(receipt, indent=2) + "\n")

    if empty_oracle:
        if report_error is None:
            why = "its JUnit report shows no executed test (all skipped, xfail, or none collected)"
        else:
            why = f"left no usable JUnit report ({report_error})"
        raise LcbError(
            f"Empty oracle: the verification command exited 0 but pytest {why}. "
            "Next: run a command that executes at least one test, without --collect-only, -p no:junitxml, "
            "or a -k/-m filter that deselects everything.",
            EXIT_POLICY_FAIL,
            code="empty_oracle",
            details={
                "receipt_path": _rel_display(root, receipt_file),
                "cmd": cmd_list,
                "tests_executed": tests_executed,
                "test_report_error": report_error,
                "output_tail": output_tail[-1000:],
            },
        )

    payload = {
        "ok": passed,
        "receipt_path": _rel_display(root, receipt_file),
        **receipt,
    }
    json_emit(payload, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK if passed else EXIT_POLICY_FAIL


def _evaluate_guard(
    root: Path,
    *,
    scope_rel_or_abs: str,
    receipt_rel_or_abs: str,
    base_ref_override: str | None,
    mode: str,
    no_require_verify: bool,
) -> tuple[dict[str, Any], int]:
    """Run all deterministic guard checks and return (result_payload, exit_code)."""
    scope_file = _guard_path(root, scope_rel_or_abs)
    receipt_file = _guard_path(root, receipt_rel_or_abs)
    require_scope_env = os.environ.get("LCB_REQUIRE_SCOPE") == "1"
    active = _active_guard_scope(root, scope_file)

    if active is None:
        if mode in ("pre-commit", "pre-push") and not require_scope_env:
            return (
                {
                    "schema_version": "1.0",
                    "ok": True,
                    "skipped": "no_scope",
                    "mode": mode,
                    "violations": [],
                    "nontest_count": 0,
                    "test_count": 0,
                    "nontest_files": [],
                    "test_files": [],
                    "changed_files": [],
                    "verify_fresh": False,
                    "tree_hash": None,
                    "scope_path": None,
                    "receipt_path": None,
                },
                EXIT_OK,
            )
        if mode == "ci" and not require_scope_env:
            return _evaluate_ci_without_scope(root, base_ref_override, receipt_file)
        raise LcbError(
            f"Missing required scope file: {_rel_display(root, scope_file)}",
            EXIT_CLI_ERROR,
            code="missing_scope",
            details={"scope_path": _rel_display(root, scope_file), "mode": mode},
        )

    scope = active
    effective_base_ref = base_ref_override if base_ref_override is not None else str(scope["base_ref"])
    locked_base_ref = scope.get("locked_tests_base_ref") or effective_base_ref

    working_changed = _collect_working_changes(root)
    committed_changed = _collect_diff_changes(root, effective_base_ref)
    changed_files = sorted(working_changed | committed_changed)

    locked_committed_changed = _collect_diff_changes(root, str(locked_base_ref) if locked_base_ref else None)
    locked_scope_changed = sorted(working_changed | locked_committed_changed)

    violations: list[dict[str, Any]] = []
    allowed_paths: list[str] = [str(p) for p in scope["allowed_paths"]]
    locked_test_paths: list[str] = [str(p) for p in scope["locked_test_paths"]]
    has_pinned_locked_base = bool(scope.get("locked_tests_base_ref"))

    if scope.get("tampered"):
        violations.append(
            {
                "code": "scope_state_tampered",
                "message": f"LCB scope state was removed or replaced ({scope['tampered']}); the scope stopped "
                "for a human and blocks all edits",
                "path": SCOPE_REL,
                "next": tamper_next_step(scope),
            }
        )
    elif scope.get("lane") == "stop_for_human":
        violations.append(
            {
                "code": "stop_for_human",
                "message": "Scope lane is stop_for_human; all edits are blocked until human review.",
                "path": None,
            }
        )

    locked_changed_set = set(locked_scope_changed)
    for rel in changed_files:
        try:
            resolved = realpath_in_repo(root, rel)
            resolved_rel = _normalize_rel(resolved.relative_to(root).as_posix())
        except LcbError as exc:
            violations.append({"code": exc.code, "message": exc.message, "path": rel})
            continue

        in_allowed = any(_matches_glob(rel, pat) for pat in allowed_paths) and any(
            _matches_glob(resolved_rel, pat) for pat in allowed_paths
        )
        # Baseline characterization tests pinned via `scope lock-tests` are permitted in base_ref..HEAD
        # as long as they were not modified after `locked_tests_base_ref`.
        is_unmodified_locked_baseline = (
            has_pinned_locked_base
            and any(_matches_glob(rel, pat) for pat in locked_test_paths)
            and rel not in locked_changed_set
            and resolved_rel not in locked_changed_set
        )
        is_quirks_log = rel == QUIRKS_REL and _quirks_exempt(root, scope)
        if not in_allowed and not is_unmodified_locked_baseline and not is_quirks_log:
            violations.append(
                {
                    "code": "out_of_scope",
                    "message": f"Path '{rel}' is outside allowed_paths",
                    "path": rel,
                }
            )

    for rel in locked_scope_changed:
        try:
            resolved = realpath_in_repo(root, rel)
            resolved_rel = _normalize_rel(resolved.relative_to(root).as_posix())
        except LcbError:
            resolved_rel = rel
        if any(_matches_glob(rel, pat) or _matches_glob(resolved_rel, pat) for pat in locked_test_paths):
            violations.append(
                {
                    "code": "locked_test_modified",
                    "message": f"Locked characterization/repro test modified: '{rel}'",
                    "path": rel,
                }
            )

    test_files = [p for p in changed_files if is_test_path(p)]
    nontest_files = [p for p in changed_files if not is_test_path(p)]
    capped = [p for p in nontest_files if not (p == QUIRKS_REL and _quirks_exempt(root, scope))]
    effective_cap = min(int(scope["max_nontest_files"]), 10)
    if len(capped) > effective_cap:
        violations.append(
            {
                "code": "nontest_file_cap_exceeded",
                "message": f"Modified {len(capped)} non-test files, exceeding cap {effective_cap}",
                "path": None,
            }
        )

    if mode == "pre-push" and working_changed:
        violations.append(
            {
                "code": "dirty_working_tree",
                "message": "Working tree contains uncommitted changes before push",
                "path": None,
            }
        )

    current_tree_hash = compute_tree_hash(root, exclude_lcb=True)
    verify_fresh, verify_err = _check_verify_receipt(
        root,
        receipt_file,
        current_tree_hash,
        scope.get("verification_cmd"),
    )
    if not no_require_verify and not verify_fresh:
        violations.append(
            {
                "code": "stale_or_missing_verify_receipt",
                "message": verify_err or "Verification receipt is missing or stale",
                "path": _rel_display(root, receipt_file),
            }
        )

    ok = len(violations) == 0
    payload: dict[str, Any] = {
        "schema_version": "1.0",
        "ok": ok,
        "mode": mode,
        "violations": violations,
        "nontest_count": len(nontest_files),
        "test_count": len(test_files),
        "nontest_files": nontest_files,
        "test_files": test_files,
        "changed_files": changed_files,
        "verify_fresh": verify_fresh,
        "tree_hash": current_tree_hash,
        "scope_path": _rel_display(root, scope_file),
        "receipt_path": _rel_display(root, receipt_file) if receipt_file.is_file() else None,
    }
    return payload, (EXIT_OK if ok else EXIT_POLICY_FAIL)


def _evaluate_ci_without_scope(
    root: Path,
    base_ref_override: str | None,
    receipt_file: Path,
) -> tuple[dict[str, Any], int]:
    """Fallback CI mode when no .lcb/scope.json exists: enforce <=10 non-test file cap."""
    working_changed = _collect_working_changes(root)
    ref_to_diff = base_ref_override
    if ref_to_diff is None and _resolve_commit_sha(root, "HEAD~1") is not None:
        ref_to_diff = "HEAD~1"
    committed_changed = _collect_diff_changes(root, ref_to_diff)
    changed_files = sorted(working_changed | committed_changed)

    test_files = [p for p in changed_files if is_test_path(p)]
    nontest_files = [p for p in changed_files if not is_test_path(p)]
    violations: list[dict[str, Any]] = []
    if len(nontest_files) > 10:
        violations.append(
            {
                "code": "nontest_file_cap_exceeded",
                "message": f"Modified {len(nontest_files)} non-test files, exceeding cap 10",
                "path": None,
            }
        )
    tree_hash = compute_tree_hash(root, exclude_lcb=True)
    ok = len(violations) == 0
    return (
        {
            "schema_version": "1.0",
            "ok": ok,
            "mode": "ci",
            "violations": violations,
            "nontest_count": len(nontest_files),
            "test_count": len(test_files),
            "nontest_files": nontest_files,
            "test_files": test_files,
            "changed_files": changed_files,
            "verify_fresh": False,
            "tree_hash": tree_hash,
            "scope_path": None,
            "receipt_path": _rel_display(root, receipt_file) if receipt_file.is_file() else None,
        },
        EXIT_OK if ok else EXIT_POLICY_FAIL,
    )


# pytest's default `python_files`: the locked files `locked_tests_not_run` expects tests from.
_PYTEST_FILE_PATTERNS = ("test_*.py", "*_test.py")
# Locked tests named in one violation message before it says "and N more".
_MISSING_SHOWN = 5


def _git_z_list(root: Path, args: list[str], what: str) -> list[str]:
    """NUL-separated paths from a git plumbing command; any git failure is an error (fail closed)."""
    res = run_git(root, ["-c", "core.quotePath=false", *args])
    if res.returncode != 0:
        raise LcbError(
            f"git failed while listing {what}: {res.stderr.strip()}",
            EXIT_CLI_ERROR,
            code="git_error",
            details={"args": args},
        )
    return [_normalize_rel(raw) for raw in res.stdout.split("\0") if raw]


def _ci_changed_paths(root: Path, base_sha: str | None) -> list[str]:
    """Every path whose tree entry differs between `base_sha` and HEAD, plus uncommitted tracked changes.

    Plumbing `diff-tree` ignores `diff.*` config, and `--no-renames` lists both sides of a move, so a
    rename, deletion, mode-only change or file-to-symlink swap each name the path they touch.
    Tracked working-tree edits count (an install step may rewrite a checked-out file before the
    oracle runs); untracked files such as build leftovers are not part of the change.
    """
    changed: set[str] = set()
    for args in (["diff-index", "--cached", "--name-only", "-z", "HEAD"], ["diff-files", "--name-only", "-z"]):
        if head_sha(root) is not None:
            changed.update(_git_z_list(root, args, "uncommitted changes"))
    cur = head_sha(root)
    if base_sha and cur and base_sha != cur:
        changed.update(
            _git_z_list(root, ["diff-tree", "-r", "-z", "--no-renames", "--name-only", base_sha, cur], "changed paths")
        )
    return sorted(changed)


def _ci_policy_violations(changed: list[str], policy: dict[str, Any], ref_label: str) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for rel in changed:
        if rel == POLICY_PATH:
            violations.append(
                {
                    "code": "policy_modified",
                    "message": f"'{POLICY_PATH}' changed since {ref_label}; CI keeps enforcing the base policy. "
                    "Next: keep the policy change out of this change; a human reviews it on its own and merges "
                    "it past this check.",
                    "path": rel,
                }
            )
        locked = next((pat for pat in policy["locked_tests"] if _matches_glob(rel, pat)), None)
        if locked is not None:
            violations.append(
                {
                    "code": "locked_test_modified",
                    "message": f"Locked test '{rel}' changed since {ref_label} (policy locked_tests: '{locked}'). "
                    "Next: restore it from the base commit (git checkout <base> -- <path>) and fix the code instead.",
                    "path": rel,
                }
            )
        protected = next((pat for pat in policy["protected_paths"] if _matches_glob(rel, pat)), None)
        if protected is not None:
            violations.append(
                {
                    "code": "protected_path_modified",
                    "message": f"Protected path '{rel}' changed since {ref_label} (policy protected_paths: "
                    f"'{protected}'). Next: restore it, or have a human make this change in a reviewed commit.",
                    "path": rel,
                }
            )
    return violations


def _is_fixture_def(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    for deco in node.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        name = target.attr if isinstance(target, ast.Attribute) else getattr(target, "id", "")
        if name == "fixture":
            return True
    return False


def _sets_test_false(body: list[ast.stmt]) -> bool:
    return any(
        isinstance(stmt, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__test__" for t in stmt.targets)
        and isinstance(stmt.value, ast.Constant)
        and not stmt.value.value
        for stmt in body
    )


def _module_disables_collection(source: str) -> bool:
    """True when the module sets `__test__ = False` at top level (pytest then collects nothing from it)."""
    try:
        return _sets_test_false(ast.parse(source).body)
    except (SyntaxError, ValueError):
        return False


def _static_tests(source: str) -> set[tuple[tuple[str, ...], str]]:
    """`(classes, function)` of the tests pytest collects from a module by default, read without running it.

    Top-level `test*` functions and `test*` methods defined in `Test*` classes (nested too) that have
    no `__init__`/`__new__`; fixtures and `__test__ = False` are skipped. Tests pytest finds another way
    (unittest classes not named `Test*`, inherited methods, assignment, `if`/`try` blocks) are not
    listed; a locked file with none listed still needs one executed test (`_locked_test_violations`).
    """
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return set()
    if _sets_test_false(tree.body):
        return set()
    found: set[tuple[tuple[str, ...], str]] = set()
    funcs = (ast.FunctionDef, ast.AsyncFunctionDef)

    def walk(body: list[ast.stmt], classes: tuple[str, ...]) -> None:
        for stmt in body:
            if isinstance(stmt, funcs) and stmt.name.startswith("test") and not _is_fixture_def(stmt):
                found.add((classes, stmt.name))
            elif isinstance(stmt, ast.ClassDef) and stmt.name.startswith("Test"):
                if _sets_test_false(stmt.body) or any(
                    isinstance(m, funcs) and m.name in ("__init__", "__new__") for m in stmt.body
                ):
                    continue
                walk(stmt.body, (*classes, stmt.name))

    walk(tree.body, ())
    return found


def _expected_locked_tests(
    root: Path, base_sha: str, policy: dict[str, Any]
) -> dict[str, set[tuple[tuple[str, ...], str]]]:
    """Every locked file at the base commit (default pytest file names) mapped to the tests `ast` lists there.

    Read from the base commit, not the working tree, so the change under review cannot shrink the list.
    A file is kept even when nothing is listed (unparsable, a symlink, tests pytest finds another way),
    unless its base copy sets module-level `__test__ = False`, so pytest collects nothing from it by design.
    """
    if not policy["locked_tests"]:
        return {}
    files = _git_z_list(root, ["ls-tree", "-r", "-z", "--name-only", base_sha], "base files")
    expected: dict[str, set[tuple[tuple[str, ...], str]]] = {}
    for rel in files:
        if not any(_matches_glob(rel, pat) for pat in policy["locked_tests"]):
            continue
        if not any(fnmatchcase(PurePosixPath(rel).name, pat) for pat in _PYTEST_FILE_PATTERNS):
            continue
        blob = run_git(root, ["cat-file", "blob", f"{base_sha}:{rel}"])
        if blob.returncode == 0 and _module_disables_collection(blob.stdout):
            continue
        expected[rel] = _static_tests(blob.stdout) if blob.returncode == 0 else set()
    return expected


def _python_ignores_pythonpath(argv: list[str]) -> bool:
    """True for `<python> -I/-E ... -m pytest`: lcb's probe on PYTHONPATH cannot load there."""
    if not argv or not _PYTHON_EXE_RE.match(Path(argv[0]).name):
        return False
    i = 1
    while i < len(argv):
        arg = argv[i]
        if arg in ("-W", "-X", "--check-hash-based-pycs"):
            i += 2
            continue
        if not arg.startswith("-") or arg.startswith("--"):
            return False
        flags = arg[1 : arg.index("m")] if "m" in arg else arg[1:]
        if "I" in flags or "E" in flags:
            return True
        if "m" in arg:
            return False
        i += 1
    return False


def _executed_in_file(rel: str, executed: set[str]) -> list[tuple[tuple[str, ...], str]]:
    """`(classes, function)` of each executed node id in module file `rel`."""
    found = []
    for nid in executed:
        parsed = split_node_id(nid)
        if parsed is not None and parsed[0] == rel:
            found.append(parsed[1:])
    return found


def _locked_test_violations(
    expected: dict[str, set[tuple[tuple[str, ...], str]]],
    reported: set[str],
    executed: set[str],
    cases: set[tuple[str, str, str]],
    probe_errors: list[str],
) -> list[dict[str, Any]]:
    """`locked_tests_not_run` for each locked file with a missing test or no executed test.

    Missing: no pytest report at all for a test the base file defines (deselected or not collected).
    Executed: the probe saw its call phase run unskipped and the JUnit report agrees. A file whose
    tests `ast` cannot list needs one such test from that file, whatever its name.
    """
    violations: list[dict[str, Any]] = []
    for rel in sorted(expected):
        tests = sorted(expected[rel])
        if probe_errors:
            violations.append(
                {
                    "code": "locked_tests_not_run",
                    "message": f"Cannot tell whether locked tests in '{rel}' ran: {'; '.join(probe_errors)}. "
                    "Next: remove what stops or imitates lcb's probe plugin (python -I/-E ignores PYTHONPATH; use -P).",
                    "path": rel,
                }
            )
            continue
        missing = [
            node_id_for(rel, classes, func)
            for classes, func in tests
            if not any(node_id_is(nid, node_id_for(rel, classes, func)) for nid in reported)
        ]
        ran = any(
            any(node_id_is(nid, node_id_for(rel, classes, func)) for nid in executed)
            and any(case_is_test(case, rel, classes, func) for case in cases)
            for classes, func in (tests or _executed_in_file(rel, executed))
        )
        if not missing and ran:
            continue
        if missing:
            shown = ", ".join(missing[:_MISSING_SHOWN])
            more = f" and {len(missing) - _MISSING_SHOWN} more" if len(missing) > _MISSING_SHOWN else ""
            why = f"{len(missing)} of its {len(tests)} tests never reached pytest's reports ({shown}{more})"
        else:
            why = "none of its tests executed (all skipped, xfailed or errored before the call)"
        violations.append(
            {
                "code": "locked_tests_not_run",
                "message": f"Locked test file '{rel}': {why}. Deselection by conftest.py, -k, -m, --deselect, "
                "--ignore or addopts in pytest config does this. Next: remove what deselects or skips it.",
                "path": rel,
                "missing_tests": missing,
            }
        )
    return violations


def _run_ci_commands(
    root: Path, policy: dict[str, Any], base_sha: str
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run every `ci_commands` entry; report `verify_failed` and `locked_tests_not_run`.

    Once the first entry runs, the change's code controls the checkout and `.git` (replace refs,
    `core.fsmonitor`, textconv, hooks), so everything read from git is read before it and no git
    call follows it.
    """
    expected = _expected_locked_tests(root, base_sha, policy)
    base_env = os.environ.copy()
    for key in (*_PYTEST_ENV_OVERRIDES, PROBE_ENV, "GIT_NO_REPLACE_OBJECTS"):
        base_env.pop(key, None)
    results: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    cases: set[tuple[str, str, str]] = set()
    reported: set[str] = set()
    executed: set[str] = set()
    probe_errors: list[str] = []
    ran_pytest = False
    for argv in policy["ci_commands"]:
        is_pytest = _is_pytest_command(argv)
        ran_pytest = ran_pytest or is_pytest
        tests_executed: int | None = None
        report_error: str | None = None
        env = dict(base_env)
        with fresh_report_path(root) if is_pytest else nullcontext() as report:
            run_argv = list(argv)
            probe: Probe | None = None
            if report is not None:
                probe = write_probe(report.parent)
                run_argv = [*argv, *ci_report_args(report, root, probe.module)]
                env[PROBE_ENV] = str(probe.out)
                env["PYTHONPATH"] = os.pathsep.join(p for p in (str(report.parent), env.get("PYTHONPATH")) if p)
            try:
                proc = subprocess.run(
                    run_argv,
                    cwd=str(root),
                    env=env,
                    shell=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    check=False,
                )
                exit_code, output = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
            except OSError as exc:
                exit_code, output = 127, f"cannot run {argv[0]}: {exc}"
            if report is not None and probe is not None:
                try:
                    tests_executed = executed_tests(report)
                    cases |= executed_cases(report)
                except JUnitReportError as exc:
                    report_error = str(exc)
                try:
                    run_reported, run_executed = read_probe(probe)
                    reported |= run_reported
                    executed |= run_executed
                except JUnitReportError as exc:
                    hint = " (python -I/-E ignores PYTHONPATH)" if _python_ignores_pythonpath(argv) else ""
                    probe_errors.append(f"{argv}: {exc}{hint}")
        results.append(
            {
                "cmd": list(argv),
                "exit_code": exit_code,
                "tests_executed": tests_executed,
                "test_report_error": report_error,
                "output_tail": output[-2000:],
            }
        )
        if exit_code != 0:
            why = f"exited {exit_code}"
        elif is_pytest and report_error is not None:
            why = f"left no usable JUnit report ({report_error})"
        elif is_pytest and tests_executed == 0:
            why = "executed no test (empty oracle)"
        else:
            continue
        violations.append(
            {
                "code": "verify_failed",
                "message": f"ci_commands entry {argv} {why}. Next: run it locally, fix the code until it passes.",
                "path": None,
                "cmd": list(argv),
                "exit_code": exit_code,
                "tests_executed": tests_executed,
            }
        )

    if policy["locked_tests"] and not ran_pytest:
        violations.append(
            {
                "code": "locked_tests_not_run",
                "message": "Policy has locked_tests but no ci_commands entry runs pytest, so none of them ran. "
                "Next: a human adds a pytest command to ci_commands in a reviewed commit.",
                "path": None,
            }
        )
    elif ran_pytest:
        violations.extend(_locked_test_violations(expected, reported, executed, cases, probe_errors))
    return results, violations


def _ci_base(
    root: Path, base_ref_override: str | None
) -> tuple[str | None, dict[str, Any] | None, list[dict[str, Any]]]:
    """`(base_sha, policy at base or None, violations)` for CI; no base (no --base-ref, no HEAD~1) is legacy."""
    violations: list[dict[str, Any]] = []
    if base_ref_override is None:
        base_sha = _resolve_commit_sha(root, "HEAD~1")
        return base_sha, (read_policy_at(root, base_sha) if base_sha else None), violations
    base_sha = _resolve_commit_sha(root, base_ref_override)
    if base_sha is None:
        raise LcbError(
            f"Cannot resolve base_ref '{base_ref_override}' in repository",
            EXIT_CLI_ERROR,
            code="invalid_base_ref",
            details={"base_ref": base_ref_override},
        )
    anc = run_git(root, ["merge-base", "--is-ancestor", base_sha, head_sha(root) or "HEAD"])
    if anc.returncode != 0:
        violations.append(
            {
                "code": "base_ref_not_ancestor",
                "message": f"--base-ref {base_ref_override} ({base_sha}) is not an ancestor of HEAD"
                + (f" (git: {anc.stderr.strip()})" if anc.returncode != 1 and anc.stderr.strip() else "")
                + ", so its diff and policy do not describe this change. Next: pass the pull request's base "
                "commit and fetch full history (actions/checkout fetch-depth: 0).",
                "path": None,
            }
        )
    return base_sha, read_policy_at(root, base_sha), violations


def _evaluate_ci_policy(root: Path, base_ref_override: str | None, run_verify: bool) -> dict[str, Any]:
    """CI checks against the policy committed at the base: changed paths, then (optionally) the oracle."""
    base_sha, policy, violations = _ci_base(root, base_ref_override)
    out: dict[str, Any] = {"policy_ref": None, "violations": violations}
    if policy is None or base_sha is None:
        if run_verify:
            out["ci_commands"] = {"skipped": "no_policy"}
        return out
    out["policy_ref"] = base_sha
    violations.extend(_ci_policy_violations(_ci_changed_paths(root, base_sha), policy, base_ref_override or "HEAD~1"))
    if run_verify:
        results, verify_violations = _run_ci_commands(root, policy, base_sha)
        out["ci_commands"] = results
        out["tests_executed"] = sum(r["tests_executed"] or 0 for r in results)
        violations.extend(verify_violations)
    return out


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


def _safe_home() -> Path | None:
    try:
        return Path.home()
    except (RuntimeError, OSError):
        return None


def _expand_external_path(raw: str, home: Path | None) -> Path | None:
    cleaned = raw.strip().strip("\"'")
    if not cleaned or cleaned == "~":
        return None
    raw_path = Path(cleaned)
    if ".." in raw_path.parts:
        return None
    if cleaned.startswith("~/") or (os.sep != "/" and cleaned.startswith(f"~{os.sep}")):
        if home is None:
            return None
        return home / cleaned[2:]
    if raw_path.is_absolute():
        return raw_path
    return None


def _is_allowed_external_write(root: Path, raw_target: str) -> bool:
    """Return True if raw_target resolves outside root into an allowed harness memory directory."""
    home = _safe_home()
    cand = _expand_external_path(raw_target, home)
    if cand is None:
        return False
    try:
        root_res = root.resolve()
        cand_res = cand.resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        return False

    if cand_res == root_res or cand_res.is_relative_to(root_res):
        return False

    if home is not None:
        try:
            home_res = home.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            home_res = None
        for parts in _PROJECT_MEMORY_ROOTS:
            base = home.joinpath(*parts).resolve(strict=False)
            if cand_res.is_relative_to(base):
                rel_parts = cand_res.relative_to(base).parts
                if len(rel_parts) >= 3 and rel_parts[0] not in ("", ".", "..") and rel_parts[1] == "memory":
                    return True
        for parts in _AGENT_MEMORY_ROOTS:
            base = home.joinpath(*parts).resolve(strict=False)
            if cand_res.is_relative_to(base):
                rel_parts = cand_res.relative_to(base).parts
                if len(rel_parts) >= 2 and rel_parts[0] not in ("", ".", ".."):
                    return True
        for parts in _BRAIN_MEMORY_ROOTS:
            base = home.joinpath(*parts).resolve(strict=False)
            if cand_res != base and cand_res.is_relative_to(base):
                return True
    else:
        home_res = None

    for entry in os.environ.get(_EXTERNAL_WRITE_ENV_VAR, "").split(os.pathsep):
        if not entry.strip():
            continue
        prefix = _expand_external_path(entry, home)
        if prefix is None:
            continue
        try:
            prefix_res = prefix.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            continue
        if prefix_res == prefix_res.parent or (home_res is not None and prefix_res == home_res):
            continue
        if cand_res == prefix_res or cand_res.is_relative_to(prefix_res):
            return True

    return False


def _check_proposed_write(
    root: Path,
    base_cwd: Path,
    scope: dict[str, Any] | None,
    raw_target: str,
    existing_nontest: set[str],
    *,
    allow_outside_tmp: bool = False,
    allow_external_memory: bool = False,
    policy: dict[str, Any] | None = None,
) -> str | None:
    """Validate a prospective write/delete path against the committed policy and active scope.

    With `scope=None` only the policy applies (protected paths and the policy file); everything
    else keeps the no-scope behavior. Returns a denial reason or None.
    """
    cleaned = raw_target.strip().strip("\"'")
    if (scope is not None or policy is not None) and _hits_lcb_state(root, base_cwd, raw_target, ancestors=False):
        return _with_next(f"Direct modification of internal LCB state path '{cleaned}' is blocked", _NEXT_LCB_STATE)
    if scope is not None and _hits_git_dir(root, base_cwd, raw_target):
        return _with_next(
            f"Blocked write to '{cleaned}' inside the git directory while an LCB scope is active",
            "change git state with git commands; a human edits .git/ by hand if it is needed.",
        )
    if allow_outside_tmp:
        if cleaned in ("/dev/null", "/dev/stderr", "/dev/stdout") or cleaned.startswith("&"):
            return None
        if ".." not in Path(cleaned).parts:
            try:
                root_res = root.resolve()
                tmp_res = Path("/tmp").resolve()
                cand_tmp = Path(cleaned) if Path(cleaned).is_absolute() else (base_cwd / cleaned)
                cand_res = cand_tmp.resolve(strict=False)
                if not cand_res.is_relative_to(root_res) and (
                    cand_res == tmp_res or cand_res.is_relative_to(tmp_res)
                ):
                    return None
            except OSError:
                pass

    if allow_external_memory and _is_allowed_external_write(root, cleaned):
        return None

    rel, err = _resolve_hook_target_rel(root, base_cwd, raw_target)
    if err is not None:
        if scope is None:
            return None
        return _with_next(
            f"Blocked path escaping repository root: {raw_target}",
            "keep the write inside the repository; a human can allow an outside directory with "
            f"{_EXTERNAL_WRITE_ENV_VAR}.",
        )
    if rel is None:
        return None

    if (scope is not None or policy is not None) and _is_lcb_path(rel):
        return _with_next(f"Direct modification of internal LCB state path '{rel}' is blocked", _NEXT_LCB_STATE)

    protected = protected_write_reason(rel, policy, root)
    if protected is not None and not _approved_protected_write(root, scope, policy, rel):
        if is_policy_path(rel):
            return _with_next(protected, f"leave it unchanged and {_record_hint(scope)}.")
        return _with_next(
            protected,
            f"leave it unchanged and {_record_hint(scope)}; only a human-approved scope may change it "
            "(`lcb.py triage --dry-run` shows the approval_request a human signs).",
        )
    if scope is None:
        return None

    if scope.get("lane") == "stop_for_human":
        return _stop_lane_denial(scope, "all file modifications")

    locked_test_paths = [str(p) for p in scope["locked_test_paths"]]
    has_wild = any(ch in rel for ch in ("*", "?", "["))
    if any(_matches_glob(rel, pat) or (has_wild and _matches_glob(pat, rel)) for pat in locked_test_paths):
        return _with_next(
            f"Blocked modification to locked test path: '{rel}'",
            "leave the locked test unchanged and fix the code under test; if the test itself is wrong, "
            "record it in QUIRKS.md.",
        )

    if _normalize_rel(rel) == QUIRKS_REL:
        if _is_quirks_log(root, rel):
            return None
        return _with_next(
            f"Blocked write to '{QUIRKS_REL}': it is not a regular file with a single link, so the write "
            "could change another file",
            f"replace {QUIRKS_REL} with a regular file (remove it, then write it again), or log quirks in "
            "the final report.",
        )

    allowed_paths = [str(p) for p in scope["allowed_paths"]]
    if not any(_matches_glob(rel, pat) for pat in allowed_paths):
        return _with_next(
            f"Blocked write outside allowed_paths: '{rel}'",
            "if the file belongs to this task, commit or revert your edits, run `lcb.py scope release`, and "
            "triage again with it in `lcb.py triage --allowed-paths`; otherwise record it in QUIRKS.md.",
        )

    counted = existing_nontest - {QUIRKS_REL}
    effective_cap = min(int(scope["max_nontest_files"]), 10)
    cap_next = (
        f"keep this wave within {effective_cap} non-test files: revert a file you do not need, or record "
        "the rest in QUIRKS.md for a later wave."
    )
    if not is_test_path(rel) and rel not in counted:
        if len(counted) + 1 > effective_cap:
            return _with_next(
                f"Blocked write to '{rel}': would modify {len(counted) + 1} non-test files (cap {effective_cap})",
                cap_next,
            )
    elif len(counted) > effective_cap:
        return _with_next(
            f"Blocked write: existing modified non-test files ({len(counted)}) exceed cap {effective_cap}",
            cap_next,
        )

    return None


def _approved_protected_write(
    root: Path, scope: dict[str, Any] | None, policy: dict[str, Any] | None, rel: str
) -> bool:
    """True when `rel` is exactly one of the scope's approved targets and the approval tag verifies now.

    Never true for the policy file. The tag is re-verified on every call, so deleting or moving it
    revokes the permission.
    """
    norm = _normalize_rel(rel)
    record = scope.get("approval") if scope is not None else None
    if not isinstance(record, dict) or not isinstance(record.get("targets"), list) or is_policy_path(norm):
        return False
    if norm not in {_normalize_rel(str(t)) for t in record["targets"]}:
        return False
    return norm in approved_targets(root, scope, policy)


_GIT_VALUE_OPTS = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--super-prefix",
        "--config-env",
        "--list-cmds",
    }
)
_GIT_ATTACHED_VAL_PREFIXES = (
    "--git-dir=",
    "--work-tree=",
    "--namespace=",
    "--super-prefix=",
    "--config-env=",
    "--exec-path=",
    "--list-cmds=",
)


def _parse_git_invocation(
    tokens: list[str],
) -> tuple[list[str], list[tuple[str, str]], str | None, list[str]]:
    """Parse git global options to extract -C dirs, global opts, subcommand, and sub_args."""
    c_dirs: list[str] = []
    global_opts: list[tuple[str, str]] = []
    idx = 1
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok in _GIT_VALUE_OPTS:
            val = tokens[idx + 1] if idx + 1 < len(tokens) else ""
            global_opts.append((tok, val))
            if tok == "-C" and val:
                c_dirs.append(val)
            idx += 2
            continue
        if tok.startswith("-C") and len(tok) > 2:
            val = tok[2:]
            global_opts.append(("-C", val))
            c_dirs.append(val)
            idx += 1
            continue
        if tok.startswith("-c") and len(tok) > 2:
            val = tok[2:]
            global_opts.append(("-c", val))
            idx += 1
            continue
        if any(tok.startswith(prefix) for prefix in _GIT_ATTACHED_VAL_PREFIXES):
            opt_name, opt_val = tok.split("=", 1)
            global_opts.append((opt_name, opt_val))
            idx += 1
            continue
        if tok.startswith("-"):
            global_opts.append((tok, ""))
            idx += 1
            continue
        return c_dirs, global_opts, tok, tokens[idx + 1 :]
    if idx < len(tokens):
        return c_dirs, global_opts, tokens[idx], tokens[idx + 1 :]
    return c_dirs, global_opts, None, []


def _extract_shell_write_targets(segment: str) -> tuple[list[str], bool]:
    """Return (candidate_write_paths, has_mutating_command) for a single shell pipeline segment."""
    targets: list[str] = []
    mutating = False

    for match in _REDIRECT_RE.finditer(segment):
        targets.append(match.group(1))
        mutating = True

    cleaned_seg = _REDIRECT_RE.sub(" ", segment).strip()
    if not cleaned_seg:
        return targets, mutating

    try:
        tokens = shlex.split(cleaned_seg)
    except ValueError:
        tokens = cleaned_seg.split()
    if not tokens:
        return targets, mutating

    tokens = _strip_env_prefix(tokens)
    if not tokens:
        return targets, mutating

    cmd = Path(tokens[0]).name
    rest = tokens[1:]

    if cmd == "tee":
        mutating = True
        targets.extend(arg for arg in rest if not arg.startswith("-"))
    elif cmd == "sed":
        has_inplace = any(
            arg == "--in-place" or arg.startswith("--in-place=") or (arg.startswith("-") and not arg.startswith("--") and "i" in arg[1:])
            for arg in rest
        )
        if has_inplace:
            mutating = True
            non_flags: list[str] = []
            skip_next = False
            has_expr_flag = False
            for arg in rest:
                if skip_next:
                    skip_next = False
                    continue
                if arg in ("-e", "-f", "--expression", "--file"):
                    has_expr_flag = True
                    skip_next = True
                    continue
                if arg.startswith("-"):
                    continue
                non_flags.append(arg)
            # Without -e/-f, the first positional argument is the sed script expression.
            file_args = non_flags if has_expr_flag else non_flags[1:]
            targets.extend(file_args)
    elif cmd in ("rm", "touch", "truncate", "unlink", "rmdir", "shred"):
        mutating = True
        targets.extend(arg for arg in rest if not arg.startswith("-"))
    elif cmd == "ln":
        mutating = True
        pos: list[str] = []
        skip_next = False
        target_dir: str | None = None
        for idx, arg in enumerate(rest):
            if skip_next:
                skip_next = False
                continue
            if arg in ("-t", "--target-directory"):
                target_dir = rest[idx + 1] if idx + 1 < len(rest) else None
                skip_next = True
            elif arg.startswith("--target-directory="):
                target_dir = arg.split("=", 1)[1]
            elif arg in ("-S", "--suffix"):
                skip_next = True
            elif not arg.startswith("-") or arg == "-":
                pos.append(arg)
        symbolic = any(a in ("-s", "--symbolic") or (a.startswith("-") and not a.startswith("--") and "s" in a[1:]) for a in rest)
        if target_dir is not None:
            targets.append(target_dir)
        elif len(pos) >= 2:
            targets.append(pos[-1])
        elif pos:
            targets.append(Path(pos[0]).name)  # `ln -s x/y` creates ./y
        if not symbolic:
            # A hard link makes the source writable through the new name.
            targets.extend(pos if target_dir is not None else pos[:-1])
    elif cmd == "rsync":
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        if pos:
            targets.append(pos[-1])
    elif cmd == "find":
        if _find_is_destructive(rest):
            mutating = True
        for idx, arg in enumerate(rest):
            if arg in _FIND_WRITE_ACTIONS and idx + 1 < len(rest):
                mutating = True
                targets.append(rest[idx + 1])
    elif cmd == "xargs":
        if _xargs_command(rest) not in _READ_ONLY_CMDS:
            mutating = True
    elif cmd == "mv":
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        targets.extend(pos)
    elif cmd in ("cp", "install"):
        mutating = True
        pos = [arg for arg in rest if not arg.startswith("-")]
        if pos:
            targets.append(pos[-1])
    elif cmd == "dd":
        mutating = True
        for arg in rest:
            if arg.startswith("of="):
                targets.append(arg[3:])
    elif cmd == "patch":
        if "--dry-run" not in rest:
            mutating = True
    elif cmd == "git" and rest:
        _c_dirs, _global_opts, sub, sub_rest = _parse_git_invocation(tokens)
        if sub in ("mv", "rm", "restore"):
            mutating = True
            targets.extend(arg for arg in sub_rest if not arg.startswith("-") and arg != "--")
        elif sub == "checkout":
            mutating = True
            if "--" in sub_rest:
                dash_idx = sub_rest.index("--")
                targets.extend(arg for arg in sub_rest[dash_idx + 1 :] if arg)
        elif sub in ("commit", "push", "reset", "clean", "apply", "am"):
            mutating = True

    return targets, mutating


def _strip_env_prefix(tokens: list[str]) -> list[str]:
    idx = 0
    while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
        name_part = tokens[idx].split("=", 1)[0]
        if name_part.isidentifier():
            idx += 1
        else:
            break
    return tokens[idx:]


def _patch_like_command(tokens: list[str]) -> str | None:
    """Name of a patch-applying command whose target files cannot be read from argv, else None."""
    if not tokens:
        return None
    cmd = Path(tokens[0]).name
    if cmd == "patch" and "--dry-run" not in tokens[1:]:
        return "patch"
    if cmd == "git":
        _c, _g, sub, sub_args = _parse_git_invocation(tokens)
        if sub == "am":
            return "git am"
        if sub == "apply" and not any(a in ("--check", "--stat", "--numstat", "--summary") for a in sub_args):
            return "git apply"
    return None


@lru_cache(maxsize=16)
def _lcb_state_dirs(root: Path) -> tuple[Path, ...]:
    """`.lcb/` and `<git-dir>/lcb/`: the state the hooks keep every tool away from."""
    dirs = [root / ".lcb"]
    try:
        dirs.append(git_state_dir(root))
    except LcbError:
        pass
    return tuple(dirs)


@lru_cache(maxsize=16)
def _git_dirs(root: Path) -> tuple[Path, ...]:
    """`<root>/.git` (a directory, or a worktree's gitlink file), the absolute git dir and the common dir."""
    dirs = {root / ".git"}
    for flag in ("--absolute-git-dir", "--git-common-dir"):
        res = run_git(root, ["rev-parse", "--path-format=absolute", flag] if flag != "--absolute-git-dir" else
                      ["rev-parse", flag])  # fmt: skip
        if res.returncode == 0 and res.stdout.strip():
            dirs.add(Path(res.stdout.strip()).resolve())
    return tuple(sorted(dirs))


def _hits_git_dir(root: Path, base_cwd: Path, raw_target: str) -> bool:
    """True when a target is the git dir (or the `.git` gitlink) or inside it."""
    cleaned = raw_target.strip().strip("\"'")
    if not cleaned or cleaned.startswith("&"):
        return False
    lexical = Path(os.path.normpath(Path(cleaned) if Path(cleaned).is_absolute() else base_cwd / cleaned))
    forms = {lexical}
    try:
        forms.add(lexical.parent.resolve() / lexical.name if lexical.name else lexical.resolve())
        forms.add(lexical.resolve())
    except (OSError, RuntimeError):
        pass
    gits = _git_dirs(root)
    git_ids = {fid for g in gits if (fid := _file_id(g)) is not None}
    for form in forms:
        if any(form == g or form.is_relative_to(g) for g in gits):
            return True
        if git_ids and any(_file_id(q) in git_ids for q in (form, *form.parents)):
            return True
    return False


def _file_id(path: Path) -> tuple[int, int] | None:
    try:
        st = path.lstat()
    except (OSError, ValueError):
        return None
    return st.st_dev, st.st_ino


def _hits_lcb_state(root: Path, base_cwd: Path, raw_target: str, *, ancestors: bool) -> bool:
    """True when a target is LCB state (`.lcb/`, `<git-dir>/lcb/`) or inside it; with `ancestors`, also
    when it contains that state, for commands that delete or move a whole tree (`rm -rf .git`, `find .`).

    The target is compared as written (a link itself), with its parent resolved, fully resolved, and by
    inode, so another spelling (`x/../.lcb`, a symlinked directory, other letter case on a
    case-insensitive filesystem) still matches.
    """
    cleaned = raw_target.strip().strip("\"'")
    if not cleaned or cleaned.startswith("&") or cleaned in ("/dev/null", "/dev/stdout", "/dev/stderr"):
        return False
    cand = Path(cleaned) if Path(cleaned).is_absolute() else base_cwd / cleaned
    lexical = Path(os.path.normpath(cand))
    forms = {lexical}
    try:
        forms.add(lexical.parent.resolve() / lexical.name if lexical.name else lexical.resolve())
        forms.add(lexical.resolve())
    except (OSError, RuntimeError):
        pass
    states = _lcb_state_dirs(root)
    state_ids = {fid for s in states if (fid := _file_id(s)) is not None}
    above_ids = {fid for s in states for a in s.parents if (fid := _file_id(a)) is not None} if ancestors else set()
    for form in forms:
        if any(form == s or form.is_relative_to(s) or (ancestors and s.is_relative_to(form)) for s in states):
            return True
        if state_ids and any(_file_id(q) in state_ids for q in (form, *form.parents)):
            return True
        if ancestors and _file_id(form) in above_ids:
            return True
    return False


# Commands that remove or move their operands; with a scope active, an operand that holds LCB state
# (`.lcb/`, `<git-dir>/lcb/`, or a directory above them) is denied.
_REMOVAL_CMDS = frozenset({"rm", "rmdir", "unlink", "shred", "mv", "trash", "trash-put"})
# Commands that read files and run nothing else; used to tell a read of LCB state from a change to it.
_READ_ONLY_CMDS = frozenset(
    {
        "cat", "head", "tail", "less", "more", "ls", "stat", "wc", "jq", "grep", "egrep", "fgrep", "diff",
        "cmp", "sha1sum", "sha256sum", "md5sum", "readlink", "realpath", "test", "[", "echo", "printf",
        "true", "pwd", "du", "basename", "dirname", "cd",
    }
)  # fmt: skip
# git subcommands that cannot remove untracked or ignored files.
_STATE_SAFE_GIT = frozenset({"status", "log", "diff", "show", "rev-parse", "ls-files", "check-ignore", "cat-file",
                             "ls-tree", "commit", "add"})  # fmt: skip
_FIND_EXEC_ACTIONS = ("-exec", "-execdir", "-ok", "-okdir")
_FIND_WRITE_ACTIONS = ("-fprint", "-fprint0", "-fprintf", "-fls")
_XARGS_VALUE_OPTS = frozenset({"-I", "-n", "-P", "-d", "-E", "-L", "-s", "-a"})
_LCB_DIR_MENTION_RE = re.compile(r"(?<![\w.-])\.lcb(?![\w-])", re.IGNORECASE)
_LCB_WORD_RE = re.compile(r"(?<![\w.-])lcb(?![\w.-])", re.IGNORECASE)
_GIT_DIR_MENTION_RE = re.compile(
    r"(?<![\w.-])\.git(?![\w-])|\bGIT_DIR\b|--(?:absolute-)?git-(?:dir|path|common-dir)\b", re.IGNORECASE
)
_NEXT_STATE_SHELL = (
    "leave .lcb/ and <git-dir>/lcb/ alone and change LCB state only through lcb.py (`triage`, `scope "
    "lock-tests`, `scope release`, `verify`, `goldfish pack`); read it with `lcb.py scope show`, or delete "
    "specific files with `rm <path>` below the repository root."
)


_BRACE_RE = re.compile(r"\{([^{}]*,[^{}]*)\}")


def _brace_expand(word: str, limit: int = 64) -> list[str]:
    """Shell brace expansion of `{a,b}` lists (nested too; quoting ignored, so it may over-expand).
    Ranges (`{a..c}`) are not expanded. Past `limit` words the rest are returned unexpanded."""
    done: list[str] = []
    todo = [word]
    while todo and len(done) + len(todo) <= limit:
        cur = todo.pop()
        match = _BRACE_RE.search(cur)
        if match is None:
            done.append(cur)
            continue
        todo.extend(cur[: match.start()] + alt + cur[match.end() :] for alt in match.group(1).split(","))
    return done + todo


def _find_is_destructive(args: list[str]) -> bool:
    """`find` deletes, or runs a command that is not a plain reader, on what it finds."""
    for idx, arg in enumerate(args):
        if arg == "-delete":
            return True
        if arg in _FIND_EXEC_ACTIONS:
            nxt = args[idx + 1] if idx + 1 < len(args) else ""
            if Path(nxt).name not in _READ_ONLY_CMDS - {"cd"}:
                return True
    return False


def _find_start_points(args: list[str]) -> list[str]:
    starts: list[str] = []
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in ("-H", "-L", "-P") or arg.startswith("-O"):
            continue
        if arg == "-D":
            skip = True
            continue
        if arg.startswith("-") or arg in ("(", "!", ")", "\\(", "\\)"):
            break
        starts.append(arg)
    return starts or ["."]


def _xargs_command(args: list[str]) -> str:
    skip = False
    for arg in args:
        if skip:
            skip = False
            continue
        if arg in _XARGS_VALUE_OPTS:
            skip = True
            continue
        if arg.startswith("-"):
            continue
        return Path(arg).name
    return "echo"


def _is_lcb_cli(tokens: list[str]) -> bool:
    """argv runs lcb itself (`lcb.py ...` or `<python> [flags] .../lcb.py ...`)."""
    name = Path(tokens[0]).name
    if name == "lcb.py":
        return True
    if _PYTHON_EXE_RE.match(name):
        first = next((t for t in tokens[1:] if not t.startswith("-")), "")
        return Path(first).name == "lcb.py" and "-c" not in tokens[1:] and "-m" not in tokens[1:]
    return False


def _mentions_lcb_state(root: Path, cmd_line: str) -> bool:
    """The command names `.lcb`, or both the git dir (`.git`, `$GIT_DIR`, `rev-parse --git-dir`, its
    absolute path) and `lcb`: a candidate for reaching LCB state through a variable, `$(...)`, `xargs`
    or a script the guard cannot follow."""
    if "{" in cmd_line:
        cmd_line = " ".join([cmd_line, *(w for tok in cmd_line.split() if "{" in tok for w in _brace_expand(tok))])
    if _LCB_DIR_MENTION_RE.search(cmd_line):
        return True
    if not _LCB_WORD_RE.search(cmd_line):
        return False
    if _GIT_DIR_MENTION_RE.search(cmd_line):
        return True
    return any(str(state.parent) in cmd_line for state in _lcb_state_dirs(root)[1:])


def _command_is_read_only(cmd_line: str) -> bool:
    """Every segment only reads (a plain reader, a non-destructive `find`, a safe git subcommand, or lcb
    itself), without command substitution, variable assignments, or redirects to files."""
    if any(tok in cmd_line for tok in ("$(", "`", "<(", ">(")):
        return False
    for seg in (s.strip() for s in _SHELL_SPLIT_RE.split(cmd_line) if s.strip()):
        for match in _REDIRECT_RE.finditer(seg):
            if not (match.group(1).startswith("&") or match.group(1) in ("/dev/null", "/dev/stdout", "/dev/stderr")):
                return False
        try:
            tokens = shlex.split(_REDIRECT_RE.sub(" ", seg))
        except ValueError:
            return False
        stripped = _strip_env_prefix(tokens)
        if not stripped or len(stripped) != len(tokens):
            return False
        name = Path(stripped[0]).name
        if name in _READ_ONLY_CMDS or _is_lcb_cli(stripped):
            continue
        if name == "find" and not _find_is_destructive(stripped[1:]) and not any(
            a in _FIND_WRITE_ACTIONS for a in stripped[1:]
        ):
            continue
        if name == "git":
            _c, global_opts, sub, _args = _parse_git_invocation(stripped)
            if sub in _STATE_SAFE_GIT and not global_opts:
                continue
        return False
    return True


_ARCHIVE_EXTRACTORS = frozenset({"tar", "bsdtar", "gtar", "unzip", "cpio", "7z", "7za"})
_COPY_CMDS = frozenset({"cp", "rsync", "install"})
_DYNAMIC_PATH_CHARS = ("$", "`", "~")


def _archive_destination(cmd: str, rest: list[str]) -> str | None:
    """Directory an archive command extracts into ("." when not given), or None when it does not extract."""
    if cmd in ("tar", "bsdtar", "gtar"):
        first = rest[0] if rest else ""
        extracting = any(a in ("--extract", "--get") or (a.startswith("-") and not a.startswith("--") and "x" in a)
                         for a in rest) or (bool(first) and not first.startswith("-") and "x" in first)  # fmt: skip
        if not extracting:
            return None
        for idx, arg in enumerate(rest):
            if arg in ("-C", "--directory") and idx + 1 < len(rest):
                return rest[idx + 1]
            if arg.startswith("--directory="):
                return arg.split("=", 1)[1]
        return "."
    if cmd == "unzip":
        for idx, arg in enumerate(rest):
            if arg == "-d" and idx + 1 < len(rest):
                return rest[idx + 1]
        return "."
    if cmd == "cpio":
        return "." if any(a in ("-i", "--extract") or (a.startswith("-") and not a.startswith("--") and "i" in a)
                          for a in rest) else None  # fmt: skip
    if cmd in ("7z", "7za"):
        if not rest or rest[0] not in ("x", "e"):
            return None
        return next((a[2:] for a in rest if a.startswith("-o") and len(a) > 2), ".")
    return None


def _git_state_denial(sub: str | None, sub_args: list[str]) -> str | None:
    """git subcommands that remove untracked or ignored files, or move or replace the git dir."""
    shorts = "".join(a[1:] for a in sub_args if a.startswith("-") and not a.startswith("--"))
    if sub == "clean":
        return _with_next(
            "Blocked git clean while an LCB scope is active: it deletes untracked and ignored files, LCB state "
            "included",
            "delete specific untracked files with `rm <path>`.",
        )
    if sub == "stash" and (
        any(a in ("--all", "--include-untracked") for a in sub_args) or "a" in shorts or "u" in shorts
    ):
        return _with_next(
            "Blocked git stash of untracked or ignored files while an LCB scope is active: it removes them, LCB "
            "state included",
            "stash tracked changes only (`git stash` without -u/-a).",
        )
    if sub == "worktree" and sub_args[:1] and sub_args[0] in ("remove", "move"):
        return _with_next(
            f"Blocked git worktree {sub_args[0]} while an LCB scope is active: it deletes or moves a worktree's "
            ".lcb/ and its record",
            "ask a human to remove or move worktrees.",
        )
    if sub == "init":
        return _with_next("Blocked git init while an LCB scope is active: it can move the git dir",
                          "ask a human.")  # fmt: skip
    if sub == "config" and any(k in a.lower() for a in sub_args for k in ("core.bare", "core.worktree")):
        return _with_next(
            "Blocked git config core.bare/core.worktree while an LCB scope is active: it changes where the guard "
            "finds the repository",
            "ask a human.",
        )
    return None


def _lcb_state_segment_denial(
    root: Path, seg_cwd: Path, tokens: list[str], sub: str | None, sub_args: list[str]
) -> str | None:
    """Deny one shell segment that would remove, move or replace LCB state (only called under a scope)."""
    if not tokens:
        return None
    cmd, rest = Path(tokens[0]).name, tokens[1:]
    operands: list[str] = []
    if cmd in _REMOVAL_CMDS:
        operands = [a for a in rest if not a.startswith("-")]
    elif cmd == "find" and _find_is_destructive(rest):
        if any(a in ("-L", "-follow") for a in rest):
            return _with_next(
                "Blocked destructive `find -L`/`-follow` while an LCB scope is active: it follows symlinks, so its "
                "start points do not show what it deletes",
                "run find without -L, on a literal directory below the repository root.",
            )
        operands = _find_start_points(rest)
    elif cmd in ("xargs", "parallel") and (
        _xargs_command(rest) in _REMOVAL_CMDS or _xargs_command(rest) in ("find", "ln", "cp", "rsync", "tar")
    ):
        return _with_next(
            f"Blocked `{cmd} {_xargs_command(rest)}` while an LCB scope is active: the paths it changes come from "
            "stdin, so the guard cannot see whether they include .lcb/ or <git-dir>/lcb/",
            "run the command on literal paths, whose targets the guard can check.",
        )
    elif cmd == "git":
        denial = _git_state_denial(sub, sub_args)
        if denial is not None:
            return denial
    elif cmd in _ARCHIVE_EXTRACTORS:
        dest = _archive_destination(cmd, rest)
        if dest is not None:
            operands = [dest]
    elif cmd in _COPY_CMDS and (cmd == "rsync" or any(
        a in ("--recursive", "--archive") or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("rRa"))
        for a in rest
    )):  # fmt: skip
        pos = [a for a in rest if not a.startswith("-")]
        operands = pos[-1:]  # a recursive copy into a directory above the state can replace it
    for operand in operands:
        if any(ch in operand for ch in _DYNAMIC_PATH_CHARS):
            return _with_next(
                f"Blocked `{cmd}` on '{operand}' while an LCB scope is active: the path depends on a variable or "
                "expansion, so the guard cannot see whether it holds LCB state",
                "use a literal path below the repository root.",
            )
    for operand in operands:
        expanded = _brace_expand(operand)
        for word in list(expanded):
            if any(ch in word for ch in "*?["):
                pattern = Path(word) if Path(word).is_absolute() else seg_cwd / word
                expanded += sorted(glob.glob(str(pattern), recursive=True))  # shell rules: `*` skips dotfiles
        if any(
            _hits_lcb_state(root, seg_cwd, item, ancestors=True) or _hits_git_dir(root, seg_cwd, item) for item in expanded
        ):
            return _with_next(
                f"Blocked `{cmd}` on '{operand}': it would remove or move LCB state (.lcb/ or <git-dir>/lcb/)",
                _NEXT_STATE_SHELL,
            )
    return None


_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "busybox"})
# Prefix commands that run the rest of argv as a command, with the options that take a value.
_PREFIX_CMDS: dict[str, frozenset[str]] = {
    "env": frozenset({"-u", "--unset", "-C", "--chdir"}),
    "command": frozenset(),
    "exec": frozenset({"-a"}),
    "nohup": frozenset(),
    "setsid": frozenset(),
    "time": frozenset({"-f", "-o"}),
    "nice": frozenset({"-n", "--adjustment"}),
    "ionice": frozenset({"-c", "-n", "-p"}),
    "stdbuf": frozenset({"-i", "-o", "-e"}),
    "timeout": frozenset({"-s", "--signal", "-k", "--kill-after"}),
    "sudo": frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U"}),
    "doas": frozenset({"-u", "-C"}),
    "chronic": frozenset(),
    "unbuffer": frozenset(),
}


def _unwrap_command(tokens: list[str]) -> tuple[list[str] | None, str | None]:
    """(inner argv, inner script) of a wrapper: `env/nice/timeout/sudo/... cmd`, `bash -c '<script>'`,
    `env -S '<cmd>'`, `eval <words>`. (None, None) when `tokens` is not a wrapper."""
    if not tokens:
        return None, None
    name = Path(tokens[0]).name
    rest = tokens[1:]
    if name == "eval":
        return None, " ".join(rest)
    if name in _SHELLS:
        if name == "busybox" and rest and rest[0] in _SHELLS:
            rest = rest[1:]
        for idx, arg in enumerate(rest):
            if arg.startswith("-") and not arg.startswith("--") and "c" in arg[1:]:
                return None, rest[idx + 1] if idx + 1 < len(rest) else ""
            if not arg.startswith("-") and not arg.startswith("+"):
                break  # a script file: its contents are not visible
        return None, None
    value_opts = _PREFIX_CMDS.get(name)
    if value_opts is None:
        return None, None
    idx = 0
    while idx < len(rest):
        arg = rest[idx]
        if name == "env" and arg in ("-S", "--split-string") and idx + 1 < len(rest):
            return None, " ".join(rest[idx + 1 :])
        if name == "env" and arg.startswith("--split-string="):
            return None, " ".join([arg.split("=", 1)[1], *rest[idx + 1 :]])
        if arg in value_opts:
            idx += 2
            continue
        if arg.startswith("-") or (name == "env" and "=" in arg and arg.split("=", 1)[0].isidentifier()):
            idx += 1
            continue
        break
    inner = rest[idx:]
    if name == "timeout" and inner:
        inner = inner[1:]  # the duration
    return (inner or None), None


def _stop_lane_denial(scope: dict[str, Any], what: str) -> str:
    if scope.get("tampered"):
        return _with_next(
            f"LCB scope state was removed or replaced ({scope['tampered']}); the scope stopped for a human and "
            f"{what} are blocked",
            tamper_next_step(scope),
        )
    return _with_next(f"LCB scope lane is stop_for_human; {what} are blocked", _NEXT_STOP)


def _check_run_command(
    root: Path,
    base_cwd: Path,
    scope: dict[str, Any] | None,
    cmd_line: str,
    existing_nontest: set[str],
    policy: dict[str, Any] | None = None,
    _depth: int = 0,
) -> str | None:
    """Validate a run_command CommandLine against the committed policy and active LCB scope lock.

    With `scope=None` only write targets are checked, and only against the policy.
    """
    if not cmd_line.strip():
        return None

    if policy is not None and inline_write_regex(policy).search(cmd_line):
        return _with_next(
            "Blocked inline command attempting to write a protected path (LCB policy protected_paths or "
            ".lcb-policy.json)",
            f"leave protected files unchanged and {_record_hint(scope)}; write other files with an edit tool "
            "or a shell redirect, whose target the guard can see.",
        )

    # Check inline script `.lcb` tampering.
    if (scope is not None or policy is not None) and _INLINE_LCB_WRITE_RE.search(cmd_line):
        return _with_next("Blocked inline command attempting to modify .lcb/ state", _NEXT_LCB_STATE)
    # Variables, `$(...)`, `xargs` and scripts hide their targets; a command that names LCB state must
    # only read.
    if scope is not None and _mentions_lcb_state(root, cmd_line) and not _command_is_read_only(cmd_line):
        return _with_next(
            "Blocked command that names LCB state (.lcb/ or <git-dir>/lcb/) and does more than read it",
            _NEXT_STATE_SHELL,
        )

    protected_files: list[str] | None = None

    cur_cwd = base_cwd
    cwd_uncertain = False
    prospective_nontest = set(existing_nontest)

    segments = [seg.strip() for seg in _SHELL_SPLIT_RE.split(cmd_line) if seg.strip()]
    for seg in segments:
        try:
            raw_tokens = shlex.split(seg)
        except ValueError:
            raw_tokens = seg.split()
        tokens = _strip_env_prefix(raw_tokens)
        cmd = Path(tokens[0]).name if tokens else ""
        rest = tokens[1:] if tokens else []

        write_targets, is_mutating = _extract_shell_write_targets(seg)

        # A wrapper runs another command: check that command (or script) as its own command line.
        inner_argv, inner_script = _unwrap_command(tokens)
        if inner_script is not None or inner_argv is not None:
            inner_line = inner_script if inner_script is not None else shlex.join(inner_argv or [])
            if _depth >= 4:
                return _with_next("Blocked deeply nested wrapper commands", "run the inner command directly.")
            inner_denial = _check_run_command(
                root, cur_cwd, scope, inner_line, existing_nontest, policy, _depth=_depth + 1
            )
            if inner_denial is not None:
                return inner_denial

        # Update tracked working directory for cd / pushd / popd before enforcing writes.
        if cmd == "cd":
            pos = [arg for arg in rest if arg != "--" and not arg.startswith("-")]
            if len(pos) == 1:
                dest = pos[0]
                if any(ch in dest for ch in ("$", "`", "~")):
                    cwd_uncertain = True
                else:
                    cand = Path(dest) if Path(dest).is_absolute() else (cur_cwd / dest)
                    cur_cwd = cand.resolve(strict=False)
                    cwd_uncertain = False
            elif len(pos) == 0:
                cwd_uncertain = True
            else:
                cwd_uncertain = True
            # Note: `cd -` has '-' skipped by startswith("-"), giving len(pos) == 0 -> uncertain.
            if not write_targets:
                continue
        elif cmd in ("pushd", "popd"):
            cwd_uncertain = True
            if not write_targets:
                continue

        seg_cwd = cur_cwd
        if cmd == "git":
            c_dirs, global_opts, sub, sub_args = _parse_git_invocation(tokens)
            for c_dir in c_dirs:
                cand_c = Path(c_dir) if Path(c_dir).is_absolute() else (seg_cwd / c_dir)
                seg_cwd = cand_c.resolve(strict=False)
            # Bypass checks apply only under a scope lock; policy-only mode checks write targets below.
            if scope is not None:
                for opt_name, opt_val in global_opts:
                    if opt_name == "-c" and "core.hookspath" in opt_val.lower():
                        return _with_next(
                            "Blocked git -c core.hooksPath override while LCB scope lock is active", _NEXT_NO_BYPASS
                        )

                if sub in ("commit", "push") and "--no-verify" in sub_args:
                    return _with_next("Blocked git --no-verify while LCB scope lock is active", _NEXT_NO_BYPASS)
                if sub == "commit" and any(
                    a == "-n" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:])
                    for a in sub_args
                ):
                    return _with_next(
                        "Blocked git commit -n (--no-verify) while LCB scope lock is active", _NEXT_NO_BYPASS
                    )
                if sub == "push":
                    if any(
                        a in ("-f", "--force", "--force-with-lease", "--force-if-includes")
                        or (a.startswith("-") and not a.startswith("--") and "f" in a[1:])
                        or a.startswith("+")
                        for a in sub_args
                    ):
                        return _with_next(
                            "Blocked force push while LCB scope lock is active",
                            "push without force; if history must be rewritten, ask a human.",
                        )
                if sub == "config" and any("core.hookspath" in a.lower() for a in sub_args):
                    return _with_next(
                        "Blocked git config core.hooksPath modification while LCB scope lock is active",
                        _NEXT_NO_BYPASS,
                    )
                if sub == "apply" and not any(
                    a in ("--check", "--stat", "--numstat", "--summary") for a in sub_args
                ):
                    return _with_next("Blocked git apply while LCB scope lock is active", _NEXT_EDIT_TOOLS)
                if sub == "am":
                    return _with_next("Blocked git am while LCB scope lock is active", _NEXT_EDIT_TOOLS)
        if scope is not None:
            git_sub, git_args = (_parse_git_invocation(tokens)[2:] if cmd == "git" else (None, []))
            state_denial = _lcb_state_segment_denial(root, seg_cwd, tokens, git_sub, git_args)
            if state_denial is not None:
                return state_denial

        if scope is None and policy is not None:
            # Policy-only mode: no scope lock, but protected paths must stay untouched.
            patch_like = _patch_like_command(tokens)
            if patch_like is not None:
                return _with_next(
                    f"Blocked {patch_like}: the files it changes are unknown and the LCB policy has protected paths",
                    _NEXT_EDIT_TOOLS,
                )
            if cwd_uncertain and write_targets:
                if protected_files is None:
                    protected_files = protected_tracked_files(root, policy)
                for target in write_targets:
                    if not Path(target.strip("\"'")).is_absolute() and relative_target_may_hit(target, protected_files):
                        return _with_next(
                            f"Blocked write to '{target}' after dynamic cd/pushd/popd: it may resolve to a "
                            "protected path (LCB policy protected_paths)",
                            _NEXT_LITERAL_CD,
                        )

        if scope is not None:
            if cmd == "patch" and "--dry-run" not in rest:
                return _with_next("Blocked shell patch command while LCB scope lock is active", _NEXT_EDIT_TOOLS)
            if cwd_uncertain and (write_targets or is_mutating):
                return _with_next(
                    "Blocked mutating command after dynamic cd/pushd/popd while LCB scope lock is active",
                    _NEXT_LITERAL_CD,
                )
            if scope.get("lane") == "stop_for_human" and is_mutating:
                return _stop_lane_denial(scope, "mutating shell commands")

        for target in (word for raw in write_targets for word in _brace_expand(raw)):
            has_glob = any(ch in target for ch in ("*", "?", "["))
            if has_glob:
                pat_path = Path(target) if Path(target).is_absolute() else (seg_cwd / target)
                matches = sorted(glob.glob(str(pat_path), recursive=True))
                if matches:
                    for match_path in matches:
                        denial = _check_proposed_write(
                            root,
                            seg_cwd,
                            scope,
                            match_path,
                            prospective_nontest,
                            allow_outside_tmp=True,
                            policy=policy,
                        )
                        if denial is not None:
                            return denial
                        rel, _err = _resolve_hook_target_rel(root, seg_cwd, match_path)
                        if rel is not None and not is_test_path(rel):
                            prospective_nontest.add(rel)
                    continue

            denial = _check_proposed_write(
                root,
                seg_cwd,
                scope,
                target,
                prospective_nontest,
                allow_outside_tmp=True,
                policy=policy,
            )
            if denial is not None:
                return denial
            rel, _err = _resolve_hook_target_rel(root, seg_cwd, target)
            if rel is not None and not is_test_path(rel):
                prospective_nontest.add(rel)

    return None


def _read_hook_stdin() -> tuple[dict[str, Any], str | None]:
    raw = sys.stdin.read()
    if not raw.strip():
        return {}, None
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        return {}, f"Malformed hook stdin JSON: {exc}"
    if not isinstance(parsed, dict):
        return {}, "Hook stdin JSON must be an object"
    return parsed, None


def _resolve_hook_repo_and_scope(
    cwd_raw: str | None,
    fallback_repo: str,
    scope_arg: str,
) -> tuple[Path | None, Path | None, Path]:
    base_dir = Path(cwd_raw) if cwd_raw else Path(fallback_repo)
    try:
        root = repo_root(base_dir)
    except LcbError:
        return None, None, base_dir
    scope_file = _guard_path(root, scope_arg)
    # A missing scope file is still an active (stopped) scope while triage's record exists.
    if not scope_file.is_file() and not scope_state(root).recorded:
        return root, None, base_dir.resolve() if base_dir.exists() else root
    base_resolved = base_dir.resolve() if base_dir.exists() else root
    if not base_resolved.is_relative_to(root):
        base_resolved = root
    return root, scope_file, base_resolved


def _load_hook_scope_and_policy(
    root: Path, scope_file: Path | None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Load the active scope (if any) and the policy committed at its base_ref (HEAD without a scope)."""
    scope = _active_guard_scope(root, scope_file) if scope_file is not None else None
    return scope, read_policy_at(root, policy_ref(scope))


def _hook_existing_nontest(root: Path, scope: dict[str, Any] | None, base_ref_override: str | None) -> set[str]:
    if scope is None:
        return set()
    effective_base = base_ref_override if base_ref_override is not None else str(scope["base_ref"])
    changed = _collect_working_changes(root) | _collect_diff_changes(root, effective_base)
    return {p for p in changed if not is_test_path(p)}


def _missing_tool_reason(scope: dict[str, Any] | None) -> str:
    active = "LCB scope lock" if scope is not None else "LCB policy"
    return _with_next(f"Missing hook tool payload while {active} is active", _NEXT_PAYLOAD)


def _deny_reason(reason: str) -> str:
    """Final form of every pretool deny reason: it always says what to do next."""
    return _with_next(reason, _NEXT_GENERIC)


def _stdin_error_reason(err: str) -> str:
    return _with_next(err, _NEXT_PAYLOAD)


def _state_error_reason(exc: LcbError) -> str:
    return _with_next(exc.message, _NEXT_BROKEN_STATE)  # appended even when the message has its own hint


def _missing_path_reason(tool_name: str) -> str:
    return _with_next(
        f"Missing target path argument for write tool '{tool_name}'",
        "retry the call with its file path argument (file_path or path).",
    )


def _unknown_patch_targets_reason(kind: str, tool_name: str) -> str:
    return _with_next(
        f"Unable to determine target path(s) for {kind} tool '{tool_name}'",
        "edit each file with Write/Edit, or give the patch explicit file headers "
        "(`*** Update File: <path>` or `+++ b/<path>`).",
    )


# What resolves each stop-hook violation, by code.
_STOP_NEXT = {
    "stop_for_human": "ask a human to review the stop (`lcb.py triage --dry-run` shows the approval_request)",
    "out_of_scope": "revert files outside allowed_paths, or release the scope and triage again with them in "
    "--allowed-paths",
    "locked_test_modified": "restore locked tests (`git checkout <locked base> -- <path>`) and fix the code instead",
    "nontest_file_cap_exceeded": "revert non-test files until the wave is within the cap; log the rest in QUIRKS.md",
    "dirty_working_tree": "commit or revert uncommitted changes before pushing",
    "stale_or_missing_verify_receipt": "re-run `lcb.py verify -- <scope verification_cmd>` after your last edit",
}


def _stop_reason(violations: list[dict[str, Any]]) -> str:
    summary = "; ".join(f"{v['code']}: {v['message']}" for v in violations)
    hints: list[str] = []
    for v in violations:
        hint = _STOP_NEXT.get(str(v.get("code")), "run `lcb.py guard` and fix what it reports")
        if v.get("code") == "scope_state_tampered" and isinstance(v.get("next"), str):
            hint = str(v["next"]).rstrip(".")
        if hint not in hints:
            hints.append(hint)
    return f"LCB guard blocked stop: {summary}. Next: {'; '.join(hints)}."


def _stop_error_reason(message: str, hint: str = _NEXT_BROKEN_STATE) -> str:
    return _with_next(f"LCB guard check failed: {message}", hint)


def _handle_hook_pretool(args: argparse.Namespace) -> int:
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(_plain_deny(_stdin_error_reason(stdin_err)), pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    root, scope_file, base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    if root is None:
        json_emit({"decision": "allow"}, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    try:
        scope, policy = _load_hook_scope_and_policy(root, scope_file)
    except LcbError as exc:
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK
    if scope is None and policy is None:
        json_emit({"decision": "allow"}, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    tool_call = payload.get("toolCall")
    if not isinstance(tool_call, dict):
        json_emit(
            _plain_deny(_missing_tool_reason(scope)),
            pretty=bool(getattr(args, "pretty", False)),
        )
        return EXIT_OK

    raw_name = tool_call.get("name")
    if not isinstance(raw_name, str) or not raw_name.strip():
        active = "LCB scope lock" if scope is not None else "LCB policy"
        json_emit(
            _plain_deny(_with_next(f"Missing hook tool name while {active} is active", _NEXT_PAYLOAD)),
            pretty=bool(getattr(args, "pretty", False)),
        )
        return EXIT_OK
    tool_name = raw_name.strip().lower()
    tool_args = tool_call.get("args")
    if not isinstance(tool_args, dict):
        tool_args = {}

    try:
        existing_nontest = _hook_existing_nontest(root, scope, args.base_ref)
    except LcbError as exc:
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    denial: str | None = None
    if tool_name in _WRITE_TOOLS:
        target_val: str | None = None
        for key in _PATH_ARG_KEYS:
            val = tool_args.get(key)
            if isinstance(val, str) and val.strip():
                target_val = val.strip()
                break
        if target_val is None:
            denial = _missing_path_reason(tool_name)
        else:
            denial = _check_proposed_write(
                root,
                base_cwd,
                scope,
                target_val,
                existing_nontest,
                allow_external_memory=True,
                policy=policy,
            )
    elif tool_name == "run_command":
        cmd_line = ""
        for key in ("CommandLine", "command", "cmd"):
            val = tool_args.get(key)
            if isinstance(val, str) and val.strip():
                cmd_line = val
                break
        denial = _check_run_command(root, base_cwd, scope, cmd_line, existing_nontest, policy)

    if denial is not None:
        json_emit(_plain_deny(denial), pretty=bool(getattr(args, "pretty", False)))
    else:
        json_emit({"decision": "allow"}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def _handle_hook_stop(args: argparse.Namespace) -> int:
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(
            {"decision": "continue", "reason": _stop_error_reason(stdin_err, _NEXT_PAYLOAD)},
            pretty=bool(getattr(args, "pretty", False)),
        )
        return EXIT_OK
    if payload.get("continuationActive") is True:
        json_emit({"decision": "allow"}, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    if root is None or scope_file is None:
        json_emit({"decision": "allow"}, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    try:
        report, code = _evaluate_guard(
            root,
            scope_rel_or_abs=args.scope,
            receipt_rel_or_abs=args.receipt,
            base_ref_override=args.base_ref,
            mode="hook-stop",
            no_require_verify=bool(args.no_require_verify),
        )
    except LcbError as exc:
        json_emit(
            {"decision": "continue", "reason": _stop_error_reason(exc.message)},
            pretty=bool(getattr(args, "pretty", False)),
        )
        return EXIT_OK

    if code == EXIT_OK:
        json_emit({"decision": "allow"}, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    json_emit(
        {"decision": "continue", "reason": _stop_reason(report["violations"])},
        pretty=bool(getattr(args, "pretty", False)),
    )
    return EXIT_OK


def _extract_apply_patch_targets(tool_input: dict[str, Any]) -> list[str]:
    """Extract all target paths from a ZCode ApplyPatch tool_input, deduplicated in order."""
    targets: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any, *, strip_ab: bool = False) -> None:
        if not isinstance(raw, str):
            return
        val = raw.strip()
        if not val:
            return
        if strip_ab:
            val = val.split("\t", 1)[0].strip().strip("\"'")
            if not val or val == "/dev/null":
                return
            if val.startswith(("a/", "b/")):
                val = val[2:]
        else:
            val = val.strip("\"'")
        if not val or val == "/dev/null":
            return
        if val not in seen:
            seen.add(val)
            targets.append(val)

    for key in ("file_path", "path", "Path", "TargetFile", "target_file"):
        _add(tool_input.get(key))

    op = tool_input.get("operation")
    if isinstance(op, dict):
        for key in ("path", "file_path", "Path", "TargetFile", "target_file"):
            _add(op.get(key))

    ops = tool_input.get("operations")
    if isinstance(ops, list):
        for item in ops:
            if isinstance(item, dict):
                for key in ("path", "file_path", "Path", "TargetFile", "target_file"):
                    _add(item.get(key))

    for key in _APPLY_PATCH_TEXT_KEYS:
        text = tool_input.get(key)
        if not isinstance(text, str) or not text:
            continue
        for line in text.splitlines():
            m = _APPLY_PATCH_HEADER_RE.match(line)
            if m:
                _add(m.group(1), strip_ab=False)
                continue
            um = _UNIFIED_DIFF_HEADER_RE.match(line)
            if um:
                _add(um.group(1), strip_ab=True)

    return targets


def _zcode_pretool_allow() -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
        }
    }


def _plain_deny(reason: str) -> dict[str, Any]:
    """Antigravity and OpenCode deny payload."""
    return {"decision": "deny", "reason": _deny_reason(reason)}


def _zcode_pretool_deny(reason: str) -> dict[str, Any]:
    reason = _deny_reason(reason)
    return {
        "continue": False,
        "reason": reason,
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        },
    }


def _handle_hook_zcode_pretool(args: argparse.Namespace) -> int:
    pretty = bool(getattr(args, "pretty", False))
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(_zcode_pretool_deny(_stdin_error_reason(stdin_err)), pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    except LcbError as exc:
        json_emit(_zcode_pretool_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK

    if root is None:
        json_emit(_zcode_pretool_allow(), pretty=pretty)
        return EXIT_OK

    try:
        scope, policy = _load_hook_scope_and_policy(root, scope_file)
    except LcbError as exc:
        json_emit(_zcode_pretool_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK
    if scope is None and policy is None:
        json_emit(_zcode_pretool_allow(), pretty=pretty)
        return EXIT_OK

    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    raw_tool_name = payload.get("tool_name")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = payload.get("toolName")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = tool_call.get("name")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        json_emit(_zcode_pretool_deny(_missing_tool_reason(scope)), pretty=pretty)
        return EXIT_OK
    tool_name = raw_tool_name.strip().lower()

    raw_tool_input = payload.get("tool_input")
    if not isinstance(raw_tool_input, dict):
        raw_tool_input = payload.get("toolInput")
    if not isinstance(raw_tool_input, dict):
        raw_tool_input = tool_call.get("args")
    tool_input: dict[str, Any] = raw_tool_input if isinstance(raw_tool_input, dict) else {}

    try:
        existing_nontest = _hook_existing_nontest(root, scope, args.base_ref)
    except LcbError as exc:
        json_emit(_zcode_pretool_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK

    denial: str | None = None
    if tool_name in _ZCODE_WRITE_TOOLS or tool_name in _WRITE_TOOLS:
        target_val: str | None = None
        for key in _PATH_ARG_KEYS:
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                target_val = val.strip()
                break
        if target_val is None:
            denial = _missing_path_reason(tool_name)
        else:
            denial = _check_proposed_write(
                root,
                base_cwd,
                scope,
                target_val,
                existing_nontest,
                allow_external_memory=True,
                policy=policy,
            )
    elif tool_name in _ZCODE_PATCH_TOOLS or tool_name in _OPENCODE_MULTIEDIT_TOOLS:
        if tool_name in _OPENCODE_MULTIEDIT_TOOLS:
            targets = _extract_multiedit_targets(tool_input)
        else:
            targets = _extract_apply_patch_targets(tool_input)
        if not targets:
            denial = _unknown_patch_targets_reason("patch", tool_name)
        else:
            prospective_nontest = set(existing_nontest)
            for target in targets:
                denial = _check_proposed_write(
                    root,
                    base_cwd,
                    scope,
                    target,
                    prospective_nontest,
                    allow_external_memory=True,
                    policy=policy,
                )
                if denial is not None:
                    break
                rel, _err = _resolve_hook_target_rel(root, base_cwd, target)
                if rel is not None and not is_test_path(rel):
                    prospective_nontest.add(rel)
    elif tool_name in _ZCODE_SHELL_TOOLS:
        cmd_line = ""
        for key in ("command", "CommandLine", "cmd"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                cmd_line = val
                break
        denial = _check_run_command(root, base_cwd, scope, cmd_line, existing_nontest, policy)

    if denial is not None:
        json_emit(_zcode_pretool_deny(denial), pretty=pretty)
    else:
        json_emit(_zcode_pretool_allow(), pretty=pretty)
    return EXIT_OK


def _handle_hook_zcode_stop(args: argparse.Namespace) -> int:
    pretty = bool(getattr(args, "pretty", False))
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(stdin_err, _NEXT_PAYLOAD)},
            pretty=pretty,
        )
        return EXIT_OK
    if payload.get("stop_hook_active") is True or payload.get("stopHookActive") is True:
        json_emit({}, pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    except LcbError as exc:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
        return EXIT_OK

    if root is None or scope_file is None:
        json_emit({}, pretty=pretty)
        return EXIT_OK

    try:
        report, code = _evaluate_guard(
            root,
            scope_rel_or_abs=args.scope,
            receipt_rel_or_abs=args.receipt,
            base_ref_override=args.base_ref,
            mode="hook-zcode-stop",
            no_require_verify=bool(args.no_require_verify),
        )
    except LcbError as exc:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
        return EXIT_OK

    if code == EXIT_OK:
        json_emit({}, pretty=pretty)
        return EXIT_OK

    json_emit(
        {"decision": "block", "reason": _stop_reason(report["violations"])},
        pretty=pretty,
    )
    return EXIT_OK


def _extract_multiedit_targets(tool_input: dict[str, Any]) -> list[str]:
    """Extract unique target file paths in order from OpenCode multiedit input."""
    targets: list[str] = []
    seen: set[str] = set()

    def _add(raw: Any) -> None:
        if isinstance(raw, str):
            cleaned = raw.strip()
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                targets.append(cleaned)

    for key in _PATH_ARG_KEYS:
        _add(tool_input.get(key))

    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for item in edits:
            if isinstance(item, dict):
                for key in _PATH_ARG_KEYS:
                    _add(item.get(key))

    return targets


def _handle_hook_opencode_pretool(args: argparse.Namespace) -> int:
    pretty = bool(getattr(args, "pretty", False))
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(_plain_deny(_stdin_error_reason(stdin_err)), pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    except LcbError as exc:
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK

    if root is None:
        json_emit({"decision": "allow"}, pretty=pretty)
        return EXIT_OK

    try:
        scope, policy = _load_hook_scope_and_policy(root, scope_file)
    except LcbError as exc:
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK
    if scope is None and policy is None:
        json_emit({"decision": "allow"}, pretty=pretty)
        return EXIT_OK

    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    raw_tool_name = payload.get("tool")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = payload.get("tool_name")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = payload.get("toolName")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = tool_call.get("name")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        json_emit(_plain_deny(_missing_tool_reason(scope)), pretty=pretty)
        return EXIT_OK
    tool_name = raw_tool_name.strip().lower()

    raw_tool_input = payload.get("args")
    if not isinstance(raw_tool_input, dict):
        raw_tool_input = payload.get("tool_input")
    if not isinstance(raw_tool_input, dict):
        raw_tool_input = payload.get("toolInput")
    if not isinstance(raw_tool_input, dict):
        raw_tool_input = tool_call.get("args")
    tool_input: dict[str, Any] = raw_tool_input if isinstance(raw_tool_input, dict) else {}

    try:
        existing_nontest = _hook_existing_nontest(root, scope, args.base_ref)
    except LcbError as exc:
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK

    denial: str | None = None
    if tool_name in _ZCODE_WRITE_TOOLS or tool_name in _WRITE_TOOLS:
        target_val: str | None = None
        for key in _PATH_ARG_KEYS:
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                target_val = val.strip()
                break
        if target_val is None:
            denial = _missing_path_reason(tool_name)
        else:
            denial = _check_proposed_write(
                root,
                base_cwd,
                scope,
                target_val,
                existing_nontest,
                allow_external_memory=True,
                policy=policy,
            )
    elif tool_name in _OPENCODE_MULTIEDIT_TOOLS:
        targets = _extract_multiedit_targets(tool_input)
        if not targets:
            denial = _unknown_patch_targets_reason("multiedit", tool_name)
        else:
            prospective_nontest = set(existing_nontest)
            for target in targets:
                denial = _check_proposed_write(
                    root,
                    base_cwd,
                    scope,
                    target,
                    prospective_nontest,
                    allow_external_memory=True,
                    policy=policy,
                )
                if denial is not None:
                    break
                rel, _err = _resolve_hook_target_rel(root, base_cwd, target)
                if rel is not None and not is_test_path(rel):
                    prospective_nontest.add(rel)
    elif tool_name in _PATCH_TOOLS:
        targets = _extract_apply_patch_targets(tool_input)
        if not targets:
            denial = _unknown_patch_targets_reason("patch", tool_name)
        else:
            prospective_nontest = set(existing_nontest)
            for target in targets:
                denial = _check_proposed_write(
                    root,
                    base_cwd,
                    scope,
                    target,
                    prospective_nontest,
                    allow_external_memory=True,
                    policy=policy,
                )
                if denial is not None:
                    break
                rel, _err = _resolve_hook_target_rel(root, base_cwd, target)
                if rel is not None and not is_test_path(rel):
                    prospective_nontest.add(rel)
    elif tool_name in _ZCODE_SHELL_TOOLS:
        cmd_line = ""
        for key in ("command", "CommandLine", "cmd"):
            val = tool_input.get(key)
            if isinstance(val, str) and val.strip():
                cmd_line = val
                break
        bash_cwd = base_cwd
        raw_workdir = tool_input.get("workdir")
        if isinstance(raw_workdir, str) and raw_workdir.strip():
            wd = raw_workdir.strip()
            wd_path = Path(wd) if Path(wd).is_absolute() else (base_cwd / wd)
            bash_cwd = wd_path.resolve(strict=False)
        denial = _check_run_command(root, bash_cwd, scope, cmd_line, existing_nontest, policy)

    if denial is not None:
        json_emit(_plain_deny(denial), pretty=pretty)
    else:
        json_emit({"decision": "allow"}, pretty=pretty)
    return EXIT_OK


def _handle_hook_opencode_stop(args: argparse.Namespace) -> int:
    pretty = bool(getattr(args, "pretty", False))
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(stdin_err, _NEXT_PAYLOAD)},
            pretty=pretty,
        )
        return EXIT_OK
    if (
        payload.get("continuationActive") is True
        or payload.get("stop_hook_active") is True
        or payload.get("stopHookActive") is True
    ):
        json_emit({"decision": "allow"}, pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    except LcbError as exc:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
        return EXIT_OK

    if root is None or scope_file is None:
        json_emit({"decision": "allow"}, pretty=pretty)
        return EXIT_OK

    try:
        report, code = _evaluate_guard(
            root,
            scope_rel_or_abs=args.scope,
            receipt_rel_or_abs=args.receipt,
            base_ref_override=args.base_ref,
            mode="hook-opencode-stop",
            no_require_verify=bool(args.no_require_verify),
        )
    except LcbError as exc:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
        return EXIT_OK

    if code == EXIT_OK:
        json_emit({"decision": "allow"}, pretty=pretty)
        return EXIT_OK

    json_emit(
        {"decision": "block", "reason": _stop_reason(report["violations"])},
        pretty=pretty,
    )
    return EXIT_OK


_HOOK_HANDLERS = {
    "hook-pretool": _handle_hook_pretool,
    "hook-stop": _handle_hook_stop,
    "hook-zcode-pretool": _handle_hook_zcode_pretool,
    "hook-zcode-stop": _handle_hook_zcode_stop,
    "hook-opencode-pretool": _handle_hook_opencode_pretool,
    "hook-opencode-stop": _handle_hook_opencode_stop,
}


def _hook_failure(mode: str, exc: Exception) -> dict[str, Any]:
    """Fail-closed hook output for an unexpected error: harnesses treat a crashed hook as "allow"."""
    message = exc.message if isinstance(exc, LcbError) else f"{type(exc).__name__}: {exc}"
    reason = _with_next(
        f"LCB guard failed: {message}",
        "retry the tool call; if it fails again, run `lcb.py guard` and report the error to a human.",
    )
    if mode == "hook-zcode-pretool":
        return _zcode_pretool_deny(reason)
    if mode.endswith("-pretool"):
        return _plain_deny(reason)
    return {"decision": "continue" if mode == "hook-stop" else "block", "reason": reason}


def _handle_guard(args: argparse.Namespace) -> int:
    # Every git call the guard makes inherits this: a replace ref must not change what a commit contains.
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    hook = _HOOK_HANDLERS.get(args.mode)
    if hook is not None:
        try:
            return hook(args)
        except Exception as exc:  # noqa: BLE001 - any crash must still deny, with a Next: hint
            json_emit(_hook_failure(args.mode, exc), pretty=bool(getattr(args, "pretty", False)))
            return EXIT_OK

    run_verify = bool(getattr(args, "run_verify", False))
    if run_verify and args.mode != "ci":
        raise LcbError(
            "--run-verify is only valid with --mode ci",
            EXIT_CLI_ERROR,
            code="invalid_argument",
            details={"mode": args.mode},
        )
    root = repo_root(args.repo)
    # Under a policy, --run-verify runs the oracle for real; a local receipt proves nothing in CI.
    oracle_runs = run_verify and _ci_base(root, args.base_ref)[1] is not None
    report, code = _evaluate_guard(
        root,
        scope_rel_or_abs=args.scope,
        receipt_rel_or_abs=args.receipt,
        base_ref_override=args.base_ref,
        mode=args.mode,
        no_require_verify=bool(args.no_require_verify) or oracle_runs,
    )
    if args.mode == "ci":
        # After the scope/cap checks, so files the oracle leaves behind do not count as changes.
        ci = _evaluate_ci_policy(root, args.base_ref, run_verify)
        seen = {(v.get("code"), v.get("path")) for v in report["violations"]}
        for violation in ci.pop("violations"):
            if (violation["code"], violation["path"]) not in seen:
                report["violations"].append(violation)
        report.update(ci)
        report["ok"] = not report["violations"]
        code = EXIT_OK if report["ok"] else EXIT_POLICY_FAIL
    json_emit(report, pretty=bool(getattr(args, "pretty", False)))
    return code


def register_subparsers(subparsers: Any) -> None:
    """Register `scope`, `verify`, and `guard` subcommand parsers."""
    scope_parser = subparsers.add_parser(
        "scope",
        help="Manage .lcb/scope.json locking state",
    )
    scope_sub = scope_parser.add_subparsers(dest="scope_command", metavar="<subcommand>")

    lock_tests = scope_sub.add_parser(
        "lock-tests",
        help="Pin locked_tests_base_ref to current commit after committing characterization tests",
    )
    lock_tests.add_argument("--scope", default=".lcb/scope.json", help="Path to scope.json")
    lock_tests.add_argument("--ref", default="HEAD", help="Git ref to pin as locked_tests_base_ref")
    lock_tests.add_argument(
        "--paths",
        "--tests",
        nargs="*",
        default=None,
        dest="paths",
        help="Additional locked test path globs",
    )
    lock_tests.set_defaults(func=_handle_scope_lock_tests)

    scope_show = scope_sub.add_parser("show", help="Display current .lcb/scope.json")
    scope_show.add_argument("--scope", default=".lcb/scope.json", help="Path to scope.json")
    scope_show.set_defaults(func=_handle_scope_show)

    scope_release = scope_sub.add_parser(
        "release",
        help="Delete .lcb/scope.json and .lcb/verify_receipt.json (clean tracked tree; not in stop_for_human)",
    )
    scope_release.add_argument(
        "--approval",
        default=None,
        metavar="TAG",
        help="Signed annotated tag `lcb-approve <id>` from a policy approver (required in stop_for_human)",
    )
    scope_release.set_defaults(func=_handle_scope_release)

    verify_parser = subparsers.add_parser(
        "verify",
        help="Run verification oracle and write hash-bound .lcb/verify_receipt.json",
    )
    verify_parser.add_argument("--scope", default=".lcb/scope.json", help="Path to scope.json")
    verify_parser.add_argument("--receipt", default=".lcb/verify_receipt.json", help="Path to verify_receipt.json")
    verify_parser.add_argument(
        "--allow-tree-mutation",
        action="store_true",
        help="Allow verification command to modify tracked or untracked files",
    )
    verify_parser.add_argument(
        "cmd",
        nargs=argparse.REMAINDER,
        help="Verification command to execute (pass after --)",
    )
    verify_parser.set_defaults(func=_handle_verify)

    guard_parser = subparsers.add_parser(
        "guard",
        help="Enforce scope, locked tests, non-test file cap, and fresh verification receipt",
    )
    guard_parser.add_argument("--scope", default=".lcb/scope.json", help="Path to scope.json")
    guard_parser.add_argument("--receipt", default=".lcb/verify_receipt.json", help="Path to verify_receipt.json")
    guard_parser.add_argument("--base-ref", default=None, help="Override base_ref for diff inspection")
    guard_parser.add_argument(
        "--mode",
        choices=[
            "cli",
            "pre-commit",
            "pre-push",
            "ci",
            "hook-pretool",
            "hook-stop",
            "hook-zcode-pretool",
            "hook-zcode-stop",
            "hook-opencode-pretool",
            "hook-opencode-stop",
        ],
        default="cli",
        help="Enforcement surface mode (default: cli)",
    )
    guard_parser.add_argument(
        "--no-require-verify",
        action="store_true",
        help="Skip fresh verification receipt check",
    )
    guard_parser.add_argument(
        "--run-verify",
        action="store_true",
        help="CI only: run the base policy's ci_commands; report verify_failed and locked_tests_not_run",
    )
    guard_parser.set_defaults(func=_handle_guard)
