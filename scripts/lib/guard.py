"""LCB scope, verify, and guard subsystems (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import secrets
import shlex
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from contextlib import nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import host_verify
from .approval import approved_targets, request_for_id, scope_request_id, verify_approval
from .ci_guard import (
    _PYTEST_ENV_OVERRIDES,
    _ci_base,
    _evaluate_ci_policy,
    _fresh_pycache,
    _pycache_argv,
    _resolve_commit_sha,
    _sourceless_bytecode,
)
from .ci_guard import _static_tests as _static_tests  # re-exported for tests/unit/test_ci_policy.py
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    compute_tree_hash,
    crash_point,
    git_state_dir,
    head_sha,
    is_test_path,
    is_tool_cache_file,
    json_emit,
    read_regular_file,
    realpath_in_repo,
    repo_root,
    run_git,
    unstorable_error,
    unstorable_in_tree,
    untracked_placeholder_test,
    without_crash_hook,
    without_graft_env,
    write_state_file,
)
from .junit import (
    JUnitReportError,
    executed_cases,
    executed_tests,
    fresh_report_path,
    is_pytest_command,
    is_unittest_command,
    unittest_tests_ran,
    with_pytest_flags,
)
from .policy import (
    is_policy_path,
    policy_ref,
    protected_write_reason,
    read_policy_at,
    require_verify_command,
)
from .sandbox import (
    inside_an_lcb_worktree,
    invalid_project_root,
    name_lcb_commands,
    project_not_a_repo,
    require_project_at_lcb_root,
    require_safe_git_config,
    set_hint_root,
)
from .scope_rules import commands_match as _commands_match  # noqa: F401  (goldfish imports it from here)
from .scope_rules import executed_test_files, oracle_problem, resolve_audit_base, verify_report_args
from .scope_rules import validate_scope as _validate_scope
from .shell_guard import (
    _NEXT_LCB_STATE,
    _check_run_command,
    _hits_git_dir,
    _hits_lcb_state,
    _record_hint,
    _resolve_hook_target_rel,
    _stop_lane_denial,
    _with_next,
)
from .triage import (
    RELEASABLE_LANES,
    SCOPE_REL,
    _dirty_status_paths,
    _glob_syntax_problem,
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
from .wave_caps import ci_wave_caps as _ci_wave_caps
from .weakened_tests import audit_change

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
_ZCODE_SHELL_TOOLS = frozenset({"bash", "run_command", "shell", "local_shell"})  # shell/local_shell: Codex CLI
_OPENCODE_MULTIEDIT_TOOLS = frozenset({"multiedit"})
_PATH_ARG_KEYS = ("Path", "path", "file_path", "filePath", "notebook_path", "TargetFile", "target_file")
_APPLY_PATCH_TEXT_KEYS = ("patchText", "patch", "input", "diff", "patch_text", "raw_patch")
_APPLY_PATCH_HEADER_RE = re.compile(r"^\*\*\*\s+(?:(?:Update|Add|Delete)\s+File|Move\s+to):\s*(.+?)\s*$")
_UNIFIED_DIFF_HEADER_RE = re.compile(r"^(?:\+\+\+|---)\s+(.+?)\s*$")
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

# "Next:" hints. Every hook deny reason ends with one (`_with_next`, in shell_guard.py with the hints the
# shell denials use); emitters add `_NEXT_GENERIC` if a reason has none.
_NEXT_PAYLOAD = (
    "the harness sent a hook payload the guard cannot read; check that the adapter's hooks.json passes the "
    "tool call JSON on stdin (see adapters/README.md), then retry the tool call."
)
_NEXT_BROKEN_STATE = (
    "run `lcb.py scope show` and `lcb.py guard` to see the error, then ask a human: a broken .lcb/scope.json "
    "is released with `lcb.py scope release --approval <tag>`, and a broken .lcb-policy.json or base_ref is "
    "fixed by a human in a reviewed commit."
)
_NEXT_GENERIC = (
    "run `lcb.py guard` to see the active scope's checks; keep the call within the scope, or record what you "
    "need in QUIRKS.md for a human."
)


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


def _active_guard_scope(root: Path, scope_path: Path) -> dict[str, Any] | None:
    """The scope the guard enforces, or None when no scope is active.

    A tampered scope (`scope_state`: `.lcb/scope.json` missing, replaced or a symlink while triage's
    record exists) is the recorded copy turned `stop_for_human`. A recorded scope that still matches is
    validated from the bytes that were compared, so it cannot be swapped between check and use.
    """
    state = scope_state(root)
    if state.tampered is not None:
        return state.scope
    if scope_path == root / SCOPE_REL:
        if state.malformed is not None:
            # CU-20/L157: name the JSON problem, not 'missing required keys'; the 'Invalid scope.json'
            # prefix is the reason shape the hooks' consumers match on.
            raise LcbError(
                f"Invalid scope.json: {state.malformed}",
                EXIT_CLI_ERROR,
                code="invalid_scope",
                details={"scope_path": str(scope_path), "error": state.malformed},
            )
        return None if state.scope is None else _validate_scope(state.scope)
    if not scope_path.is_file():
        return None
    return _load_and_validate_scope(scope_path)


def _guard_path(root: Path, raw: str) -> Path:
    """`realpath_in_repo`, except that a tampered scope (e.g. `.lcb` linked outside the repository) and the
    active scope path itself keep the lexical path. A symlink at `.lcb/scope.json` (a dangling one included)
    is then judged by `scope_state` — `invalid_scope`, or the recorded stop — instead of being read as a
    scope file at its target's path or reported missing there (CU-06, FOLLOWUPS L167)."""
    lexical = Path(raw) if Path(raw).is_absolute() else root / raw
    if lexical == root / SCOPE_REL:
        return Path(os.path.normpath(lexical))
    try:
        return realpath_in_repo(root, raw)
    except LcbError:
        if scope_state(root).tampered is None:
            raise
        return Path(os.path.normpath(lexical))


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


def _git_nul_paths(root: Path, args: list[str], *, skip_tool_caches: bool = False) -> set[str]:
    res = run_git(root, ["-c", "core.quotePath=false", *args])
    paths: set[str] = set()
    is_placeholder = untracked_placeholder_test(root)
    for raw in res.stdout.split("\0") if res.returncode == 0 else []:
        # Classify git's own `/`-separated path: normalizing first would turn `x\.mypy_cache/` into a cache dir.
        # Untracked lists also skip a sandbox placeholder; any other special file stays a change.
        if skip_tool_caches and (is_tool_cache_file(raw) or is_placeholder(raw)):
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


# Files `setuptools`' `egg_info` command writes into a `<name>.egg-info/` directory next to the package
# (root or `src/` layout), per its `egg_info.writers` list. An install step (`pip install -e .`) leaves
# them untracked and unignored, so the no-scope CI cap would count build leftovers as the change.
_EGG_INFO_FILES = frozenset(
    {
        "PKG-INFO",
        "SOURCES.txt",
        "dependency_links.txt",
        "eager_resources.txt",
        "entry_points.txt",
        "namespace_packages.txt",
        "requires.txt",
        "top_level.txt",
        "zip-safe",
        "not-zip-safe",
    }
)


def _untracked_egg_info(root: Path, untracked: set[str]) -> set[str]:
    """Untracked files that lie directly inside a named `<package>.egg-info/` directory.

    A generated directory qualifies only when git lists its `PKG-INFO` untracked too, as a regular file
    (setuptools writes that in every `egg_info` run; a symlink is not an accepted marker); each sibling
    file must be one of `egg_info.writers`' conventional names and a regular file, and the directory's
    name must be a real, nonempty prefix before `.egg-info` (`.egg-info` alone is not a package name).
    Tracked or staged paths never match (only git's untracked list is read; files committed, staged or
    unstaged under an identically named path stay counted by the caller, which subtracts them before
    exempting). A nested path such as `<pkg>.egg-info/sub/x` does not match either. The caller passes
    the untracked set it already read, so no extra `ls-files` runs; the checks are bounded by that set
    and group paths by their full directory (`src/x.egg-info` and `x.egg-info` are different
    directories).
    """
    by_dir: dict[str, set[str]] = {}
    for rel in untracked:
        parts = rel.split("/")
        if len(parts) < 2:  # a file at the repository root lies in no `.egg-info` directory
            continue
        *dirs, dirname, name = parts
        if not dirs and dirname == ".lcb":
            continue
        prefix = dirname[: -len(".egg-info")] if dirname.endswith(".egg-info") else ""
        if not prefix:
            continue
        by_dir.setdefault("/".join([*dirs, dirname]), set()).add(name)
    generated: set[str] = set()
    for directory, names in by_dir.items():
        if "PKG-INFO" not in names or not names <= _EGG_INFO_FILES:
            continue
        marker = root / directory / "PKG-INFO"
        try:
            if not stat.S_ISREG(marker.lstat().st_mode):
                continue
        except OSError:
            continue
        for name in names:
            try:
                info = (root / directory / name).lstat()
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                generated.add(f"{directory}/{name}")
    return generated


def _collect_diff_changes(root: Path, ref_spec: str | None) -> set[str]:
    if not ref_spec:
        return set()
    if ".." in ref_spec:
        # A range as given: `A..B` or `A...B`; both sides must name commits (the guard resolves the
        # audit base itself, so an ambiguous range never silently reads as no change there).
        sep = "..." if "..." in ref_spec else ".."
        left, _, right = ref_spec.partition(sep)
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


def _check_verify_receipt(
    root: Path,
    receipt_path: Path,
    current_tree_hash: str,
    scope: dict[str, Any],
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

    problem = oracle_problem(root, receipt, scope)
    if problem is not None:
        return False, problem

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
    _state_rel(root, args.scope)  # `scope` runs outside the sandbox: it touches state only under .lcb/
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

    if is_active_scope or read_policy_at(root, policy_ref(scope)) is not None:  # D1: any active scope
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
                "and run `triage` again.",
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
            problem = _glob_syntax_problem(norm)
            if problem is not None:
                raise LcbError(
                    f"--paths value {raw!r} is not a valid glob: {problem}",
                    EXIT_CLI_ERROR,
                    code="invalid_target",
                    details={"target": raw, "problem": problem},
                )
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
        write_scope(root, text, record=has_policy, command="scope lock-tests")  # CU-20/L160: hint names it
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
    _state_rel(root, args.scope)  # `scope` runs outside the sandbox: it touches state only under .lcb/
    scope_file = realpath_in_repo(root, args.scope)
    scope = _active_guard_scope(root, scope_file) if scope_file == root / SCOPE_REL else None
    if scope is None:
        scope = _load_and_validate_scope(scope_file)
    result: dict[str, Any] = {"ok": True, "scope_path": _rel_display(root, scope_file), "scope": scope}
    if scope.get("tampered"):
        result["tampered"] = scope["tampered"]
        result["next"] = name_lcb_commands(tamper_next_step(scope))
    # The recorded stop's own request (base_ref, targets, stop criteria): what a human signs to lift it.
    request_id = scope_request_id(scope) if scope.get("lane") == "stop_for_human" else ""
    if request_id:
        result["approval_request"] = request_for_id(request_id)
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
                    "a human approval. Next: a human signs the approval_request from `scope show` "
                    "(`git tag -s -m \"lcb-approve <id>\" <tag>`), then run `scope release --approval <tag>`.",
                    EXIT_STOP_FOR_HUMAN,
                    code="approval_required",
                    details={"lane": lane, "scope_path": SCOPE_REL},
                )
            request_id = scope_request_id(scope)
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
            if rel == SCOPE_REL and scope is None and not path.is_symlink():
                continue  # A host placeholder belongs to the running sandbox.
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


def run_verification(
    root: Path, cmd_list: list[str], *, reply: str | None = None, allow_tree_mutation: bool = False,
    isolated: bool = False,
) -> tuple[dict[str, Any], bool]:
    """Run `cmd_list` as `verify` does and return its receipt and whether it is an empty oracle; write nothing.

    `isolated` is `run resume`'s own verification (P8.U2, `host_verify`): the run is in its namespace and pytest
    writes its JUnit report into a file with no name; lcb's own `review check` is re-read and then replayed
    privately in a namespace (`host_verify.replay_review_check`, P10.U6 — re-read, never trusted alone)."""
    # The policy comes from git: the active scope's base_ref, else HEAD (unreadable scope -> HEAD).
    active_scope = read_active_scope(root)
    ref = policy_ref(active_scope or None)
    policy = read_policy_at(root, ref)
    require_verify_command(cmd_list, policy, ref)
    run_env = without_crash_hook(without_graft_env(os.environ.copy()))
    if reply is not None:
        run_env.pop("OPENCODE_SERVER_PASSWORD", None)
    env_removed: list[str] = []
    if policy is not None:
        env_removed = [k for k in _PYTEST_ENV_OVERRIDES if k in run_env]
        run_env.update(dict.fromkeys(_PYTEST_ENV_OVERRIDES, ""))

    sourceless = _sourceless_bytecode(root)
    if sourceless:
        raise LcbError(
            f"Bytecode without its source would run instead of the code in the tree: {', '.join(sourceless[:5])}. "
            "Next: delete these .pyc files (`git rm` if tracked), then run `verify` again.",
            EXIT_POLICY_FAIL,
            code="sourceless_bytecode",
            details={"paths": sourceless},
        )
    unstorable = unstorable_in_tree(root)  # FIFOs and sockets git never lists, too; the hash refuses the rest
    if unstorable:
        raise unstorable_error(unstorable)
    pre_tree_hash = compute_tree_hash(root, exclude_lcb=True)
    current_head = head_sha(root)
    started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()

    # pytest: count executed tests from a JUnit report lcb owns, never from stdout (test code controls it).
    is_pytest = is_pytest_command(cmd_list)
    tests_executed, report_error, executed_files = None, None, None
    # Every runner gets a fresh bytecode directory outside the tree; only pytest also gets a report directory.
    caches = nullcontext(host_verify.NS_PYCACHE) if isolated else _fresh_pycache(root, run_env)
    reports = (host_verify.unlinked_report() if isolated else fresh_report_path(root)) if is_pytest else nullcontext()
    replay: argparse.Namespace | None = None  # lcb's own `review check`: re-read, then replayed in a namespace
    with caches as pycache, reports as report:
        run_argv = _pycache_argv(
            with_pytest_flags(cmd_list, verify_report_args(report, root)) if report is not None else cmd_list,
            pycache,
        )
        launch: dict[str, Any] = {"env": run_env, "input": reply}
        if isolated:
            run_argv, launch, replay = host_verify.prepare_isolated(root, cmd_list, run_argv, run_env, reply, report)
        try:
            proc = host_verify.replay_review_check(root, replay) if replay is not None else subprocess.run(
                run_argv,
                cwd=str(root),
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
                **launch,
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
                executed_files = executed_test_files(root, executed_cases(report))
            except JUnitReportError as exc:
                report_error = str(exc)
    # unittest: its own summary lines, a best-effort check that only fails runs closed; the run controls its
    # output and can still forge a nonzero count (see `unittest_tests_ran`).
    is_unittest = is_unittest_command(cmd_list)
    if is_unittest:
        tests_executed = unittest_tests_ran(cmd_list, proc.stdout, proc.stderr)

    duration_ms = round((time.monotonic() - t0) * 1000.0, 3)
    finished_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    post_tree_hash = compute_tree_hash(root, exclude_lcb=True)
    tree_mutated = post_tree_hash != pre_tree_hash
    passed = (proc.returncode == 0) and (not tree_mutated or allow_tree_mutation)

    # Empty oracle: a recognized runner that exits 0 without executing a test proves nothing.
    # A missing or unreadable report fails closed (and is an empty oracle when the command exited 0).
    if report_error is not None:
        passed = False
    empty_oracle = proc.returncode == 0 and (
        (is_pytest and (report_error is not None or tests_executed == 0))
        or (is_unittest and not tests_executed)  # 0, or no "Ran N tests" summary at all
    )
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
        "receipt_id": secrets.token_hex(16),
        "cmd": cmd_list,
        "exit_code": int(proc.returncode),
        "passed": bool(passed),
        "tree_hash": post_tree_hash,
        "pre_tree_hash": pre_tree_hash,
        "post_tree_hash": post_tree_hash,
        "tree_mutated": bool(tree_mutated),
        "allow_tree_mutation": allow_tree_mutation,
        "head_sha": current_head,
        "cwd": str(root),
        "started_at": started_at,
        "finished_at": finished_at,
        "duration_ms": duration_ms,
        "tests_executed": tests_executed,
        "executed_test_files": executed_files,
        "test_report_error": report_error,
        "env_removed": env_removed,
        "output_tail": output_tail,
    }
    if reply is not None:
        receipt["stdin_sha256"] = hashlib.sha256(reply.encode()).hexdigest()
    return receipt, empty_oracle


def _handle_verify(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    receipt_file = realpath_in_repo(root, args.receipt)
    receipt_rel = _state_rel(root, args.receipt)
    if (root / receipt_rel).is_symlink():  # refuse before running anything; the writer re-checks
        raise LcbError(
            f"{receipt_rel} is a symlink; lcb never writes its state through one. Next: remove the link with "
            "`lcb.py scope release` or ask a human, then run `verify` again.",
            EXIT_POLICY_FAIL,
            code="invalid_path",
            details={"path": receipt_rel},
        )
    # Validate --scope path safety if passed; scope does not have to exist for standalone verify.
    realpath_in_repo(root, args.scope)

    reply = None
    if getattr(args, "reply_stdin", False):
        try:
            reply = sys.stdin.buffer.read().decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LcbError("Expected a UTF-8 reply on stdin.", EXIT_CLI_ERROR, code="invalid_reply") from exc
    cmd_list = list(args.cmd or [])
    if cmd_list and cmd_list[0] == "--":
        cmd_list = cmd_list[1:]
    if not cmd_list:
        raise LcbError(
            "Missing verification command after `--`",
            EXIT_CLI_ERROR,
            code="missing_cmd",
        )

    receipt, empty_oracle = run_verification(
        root, cmd_list, reply=reply, allow_tree_mutation=bool(args.allow_tree_mutation)
    )
    tests_executed, report_error = receipt["tests_executed"], receipt["test_report_error"]
    output_tail, is_unittest = receipt["output_tail"], is_unittest_command(cmd_list)
    crash_point("verify-before-receipt")
    write_state_file(root, receipt_rel, json.dumps(receipt, indent=2) + "\n")

    if empty_oracle:
        if is_unittest:
            why = (
                "unittest reports that it ran 0 tests (skipped tests and expected failures not counted)"
                if tests_executed == 0
                else "unittest printed no 'Ran N tests' summary"
            )
            hint = (
                "Next: run a command that executes at least one test (check the start directory, -p pattern "
                "and -k filter), and leave unittest's summary on stderr."
            )
        else:
            if report_error is None:
                why = "pytest's JUnit report shows no executed test (all skipped, xfail, or none collected)"
            else:
                why = f"pytest left no usable JUnit report ({report_error})"
            hint = (
                "Next: run a command that executes at least one test, without --collect-only, -p no:junitxml, "
                "or a -k/-m filter that deselects everything."
            )
        raise LcbError(
            f"Empty oracle: the verification command exited 0 but {why}. {hint}",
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
        "ok": receipt["passed"],
        "receipt_path": _rel_display(root, receipt_file),
        **receipt,
    }
    json_emit(payload, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK if receipt["passed"] else EXIT_POLICY_FAIL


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
    # An immutable basis for the audit (ranges keep their antecedent; a legacy unborn `HEAD` scope pins
    # its initial-work baseline), so a resolvable history never silently loses its test audit.
    diff_spec, audit_base = resolve_audit_base(root, effective_base_ref, explicit=base_ref_override is not None)

    working_changed = _collect_working_changes(root)
    committed_changed = _collect_diff_changes(root, diff_spec)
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
                "next": name_lcb_commands(tamper_next_step(scope)),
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

    # CI runs the same audit against its own base in `_evaluate_ci_policy`, where an approval can waive it.
    audit = None
    if audit_base is not None and mode != "ci":
        # Each mode vouches for what it hands on: a commit takes the index, a push takes HEAD, the rest the tree.
        snapshot = {"pre-commit": "index", "pre-push": "head"}.get(mode, "working_tree")
        audit = audit_change(
            root,
            audit_base,
            changed_files,
            skip=lambda rel: any(_matches_glob(rel, p) for p in locked_test_paths),
            snapshot=snapshot,
        )
        violations.extend(audit.violations)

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
        scope,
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
    if audit is not None:
        payload["test_audit"] = audit.summary
    return payload, (EXIT_OK if ok else EXIT_POLICY_FAIL)


def _evaluate_ci_without_scope(
    root: Path,
    base_ref_override: str | None,
    receipt_file: Path,
) -> tuple[dict[str, Any], int]:
    """Fallback CI mode when no .lcb/scope.json exists: enforce <=10 non-test file cap."""
    staged = _git_nul_paths(root, ["diff", "--cached", "--no-renames", "--name-only", "-z"])
    unstaged = _git_nul_paths(root, ["diff", "--no-renames", "--name-only", "-z"])
    untracked = _git_nul_paths(root, ["ls-files", "--others", "--exclude-standard", "-z"],
                              skip_tool_caches=True)
    # An install step can leave generated setuptools metadata (`<pkg>.egg-info/`) untracked and
    # unignored; CI does not count it toward the cap (docs/FOLLOWUPS.md, P0.U7 re-review D). The raw
    # lists (`changed_files`, `nontest_files`) keep it: it is still in the report and in the tree hash.
    # The untracked set is read once here and reused, instead of a second `ls-files`.
    generated = _untracked_egg_info(root, untracked)
    ref_to_diff = base_ref_override
    if ref_to_diff is None and _resolve_commit_sha(root, "HEAD~1") is not None:
        ref_to_diff = "HEAD~1"
    committed_changed = _collect_diff_changes(root, ref_to_diff)
    changed_files = sorted(staged | unstaged | untracked | committed_changed)
    # Only pure working-tree leftovers are exempt. A committed, staged or unstaged change to a path
    # that is untracked-exempt right now still counts toward the cap: staging `git rm --cached` also
    # leaves the path untracked, and a real edit of a file inside the directory is a change, so all
    # tracked-change lists (committed, staged, unstaged) are subtracted before exempting.
    exempt = generated - committed_changed - staged - unstaged
    cap_working = (staged | unstaged | untracked) - exempt

    test_files = [p for p in changed_files if is_test_path(p)]
    nontest_files = [p for p in changed_files if not is_test_path(p)]
    capped_nontest = [p for p in nontest_files if p not in exempt]
    violations, waves = _ci_wave_caps(root, ref_to_diff, capped_nontest, cap_working)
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
            "waves": waves,
        },
        EXIT_OK if ok else EXIT_POLICY_FAIL,
    )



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


def _claude_project_dir(mode: str) -> str | None:
    """`$CLAUDE_PROJECT_DIR` for the Claude Code modes: their repository, wherever the payload's `cwd` is."""
    project = os.environ.get("CLAUDE_PROJECT_DIR") if mode.startswith("hook-claude-") else None
    return project or None


def _hook_host(mode: str) -> str:
    """The host the hook payload came from, for messages naming whose project directory/root it is."""
    for prefix, host in (
        ("hook-claude-", "Claude Code"),
        ("hook-zcode-", "ZCode"),
        ("hook-opencode-", "OpenCode"),
        ("hook-pretool", "Antigravity"),
        ("hook-stop", "Antigravity"),
    ):
        if mode.startswith(prefix) or mode == prefix:
            return host
    return "the harness"


def _hook_project_dir(args: argparse.Namespace, mode: str) -> str | None:
    """The authoritative project directory: `$CLAUDE_PROJECT_DIR` for Claude modes, else `--project-root`."""
    if mode.startswith("hook-claude-"):
        return _claude_project_dir(mode)
    return getattr(args, "project_root", None) or None


def _resolve_hook_repo_and_scope(
    cwd_raw: str | None,
    fallback_repo: str,
    scope_arg: str,
    project_dir: str | None = None,
    host: str = "Claude Code",
) -> tuple[Path | None, Path | None, Path]:
    """(root, scope file, directory relative paths resolve from).

    With `project_dir` the root is that directory's repository and the payload's `cwd` only resolves relative
    paths: git never runs in a repository the agent may have made (a nested one under `cwd`). A `project_dir`
    that names no directory, or a plain file, is a typed failure — never a silent fallback to `cwd` or
    `--repo`, which would judge the tool call against a repository the host did not point at.
    """
    if project_dir and not Path(project_dir).is_dir():
        raise invalid_project_root(project_dir, "is not a directory that can hold a repository", host)
    base_dir = Path(cwd_raw) if cwd_raw else Path(project_dir or fallback_repo)
    if not base_dir.exists():  # a deleted or misspelled cwd is judged against the hook's repo, not allowed
        base_dir = Path(project_dir or fallback_repo)
    try:
        root = repo_root(project_dir if project_dir else base_dir)
    except LcbError as exc:
        if project_dir and inside_an_lcb_worktree(base_dir):
            if exc.code not in {"not_a_git_repo", "invalid_repo_path"}:
                raise
            raise project_not_a_repo(project_dir, base_dir, host) from None
        return None, None, base_dir
    set_hint_root(root)
    scope_file = _guard_path(root, scope_arg)
    # A missing scope file is still an active (stopped) scope while triage's record exists.
    if scope_file == root / SCOPE_REL:
        missing = scope_state(root).scope is None
    else:
        missing = not scope_file.is_file() and not scope_state(root).recorded
    if missing:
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
    changed = (
        _collect_working_changes(root)
        | _collect_diff_changes(root, resolve_audit_base(root, effective_base, explicit=base_ref_override is not None)[0])
    )
    return {p for p in changed if not is_test_path(p)}


def _missing_tool_reason(scope: dict[str, Any] | None) -> str:
    active = "LCB scope lock" if scope is not None else "LCB policy"
    return _with_next(f"Missing hook tool payload while {active} is active", _NEXT_PAYLOAD)


def _deny_reason(reason: str) -> str:
    """Final form of every pretool deny reason: it always says what to do next, naming lcb exactly."""
    return name_lcb_commands(_with_next(reason, _NEXT_GENERIC))


def _stdin_error_reason(err: str) -> str:
    return _with_next(err, _NEXT_PAYLOAD)


def _state_error_reason(exc: LcbError) -> str:
    return _with_next(exc.message, _NEXT_BROKEN_STATE)  # appended even when the message has its own hint


def _required_policy_problem(args: argparse.Namespace, root: Path | None, mode: str) -> str | None:
    """Typed reason when `--require-policy` finds no committed policy, else None (enrollment check).

    The option comes only from the trusted host invocation's CLI, so no hook payload or environment the
    subject controls can select or cancel it. The policy is read with the committed-policy parser
    (`read_policy_at` at `HEAD`, never the working tree): `None` is `missing_policy`; a malformed or
    invalid committed policy raises `invalid_policy`, which each host path reports in its native ABI
    through `_state_error_reason` / `_hook_failure`. No fallback to an uncommitted `.lcb-policy.json`.
    """
    if not bool(getattr(args, "require_policy", False)):
        return None
    if root is None:  # nowhere trusted to read from: the root binding itself refused (typed failure)
        return "--require-policy was set but the invocation's repository could not be resolved"
    try:
        policy = read_policy_at(root, "HEAD")
    except LcbError as exc:
        return _state_error_reason(exc)
    if policy is None:
        return (
            _with_next(
                f"This host invocation enrolled this repository in mandatory committed policy "
                f"(--require-policy on the {mode} hook), but no `.lcb-policy.json` is committed at `HEAD`",
                "a human commits a policy (see schemas/policy.schema.json) in a reviewed commit, or removes "
                "--require-policy from the harness's hook invocation",
            )
        )
    return None


def _enforce_required_policy_pretool(args: argparse.Namespace, root: Path | None) -> dict[str, Any] | None:
    """Deny payload for an enrolled repository without a valid committed policy, else None (pass through)."""
    problem = _required_policy_problem(args, root, args.mode)
    if problem is None:
        return None
    if args.mode == "hook-claude-pretool":
        return _claude_pretool_deny(problem)
    if args.mode == "hook-zcode-pretool":
        return _zcode_pretool_deny(problem)
    return _plain_deny(problem)


def _enforce_required_policy_stop(args: argparse.Namespace, root: Path | None) -> dict[str, Any] | None:
    """Block payload for an enrolled repository without a valid committed policy, else None (pass through)."""
    problem = _required_policy_problem(args, root, args.mode)
    if problem is None:
        return None
    verb = "continue" if args.mode == "hook-stop" else "block"
    return {"decision": verb, "reason": name_lcb_commands(problem)}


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
    "stop_for_human": "ask a human to review the stop (`lcb.py scope show` shows the approval_request)",
    "out_of_scope": "revert files outside allowed_paths, or run `scope release` and `triage --allowed-paths ...` "
    "with them listed",
    "locked_test_modified": "restore locked tests (`git checkout <locked base> -- <path>`) and fix the code instead",
    "nontest_file_cap_exceeded": "revert non-test files until the wave is within the cap; log the rest in QUIRKS.md",
    "dirty_working_tree": "commit or revert uncommitted changes before pushing",
    "weakened_test": "restore the weakened test from the scope's base_ref (`git checkout <base_ref> -- <path>`) or "
    "keep it at least as strong; a test that must go needs a human",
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
    return name_lcb_commands(f"LCB guard blocked stop: {summary}. Next: {'; '.join(hints)}.")


def _stop_error_reason(message: str, hint: str = _NEXT_BROKEN_STATE) -> str:
    return name_lcb_commands(_with_next(f"LCB guard check failed: {message}", hint))


def _handle_hook_pretool(args: argparse.Namespace) -> int:
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(_plain_deny(_stdin_error_reason(stdin_err)), pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, base_cwd = _resolve_hook_repo_and_scope(
            cwd_raw, args.repo, args.scope, _hook_project_dir(args, args.mode), _hook_host(args.mode)
        )
    except LcbError as exc:
        if exc.code in ("project_not_a_repo", "invalid_project_root"):
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK
    enrolled = _enforce_required_policy_pretool(args, root)
    if enrolled is not None:
        json_emit(enrolled, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK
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
        denial = _check_run_command(root, base_cwd, scope, cmd_line, existing_nontest, policy, check_write=_check_proposed_write)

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
    try:
        root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(
            cwd_raw, args.repo, args.scope, _hook_project_dir(args, args.mode), _hook_host(args.mode)
        )
    except LcbError as exc:
        if exc.code in ("project_not_a_repo", "invalid_project_root"):
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(
            {"decision": "continue", "reason": _stop_error_reason(exc.message)},
            pretty=bool(getattr(args, "pretty", False)),
        )
        return EXIT_OK
    enrolled = _enforce_required_policy_stop(args, root)
    if enrolled is not None:
        json_emit(enrolled, pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK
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


def _claude_pretool_deny(reason: str) -> dict[str, Any]:
    """Claude Code deny: `continue: false` would end the turn, and a top-level `reason` is ignored."""
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": _deny_reason(reason),
        }
    }


def _codex_pretool_deny(reason: str) -> dict[str, Any]:
    """Codex CLI deny: `decision: "block"` + hookSpecificOutput deny (`"allow"`/`continue: false` rejected)."""
    reason = _deny_reason(reason)
    return {"decision": "block", "reason": reason, "hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": reason}}


def _pretool_output(mode: str) -> tuple[Callable[[], dict[str, Any]], Callable[[str], dict[str, Any]]]:
    """(allow, deny) builders. Claude Code: no objection prints `{}`, since `"allow"` skips its permission prompt."""
    if mode == "hook-claude-pretool":
        return dict, _claude_pretool_deny
    if mode == "hook-codex-pretool":
        return dict, _codex_pretool_deny
    return _zcode_pretool_allow, _zcode_pretool_deny


def _handle_hook_zcode_pretool(args: argparse.Namespace) -> int:
    pretty = bool(getattr(args, "pretty", False))
    allow, deny = _pretool_output(args.mode)
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(deny(_stdin_error_reason(stdin_err)), pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, base_cwd = _resolve_hook_repo_and_scope(
            cwd_raw, args.repo, args.scope, _hook_project_dir(args, args.mode), _hook_host(args.mode)
        )
    except LcbError as exc:
        if exc.code in ("project_not_a_repo", "invalid_project_root"):
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK

    enrolled = _enforce_required_policy_pretool(args, root)
    if enrolled is not None:
        json_emit(enrolled, pretty=pretty)
        return EXIT_OK
    if root is None:
        json_emit(allow(), pretty=pretty)
        return EXIT_OK

    try:
        scope, policy = _load_hook_scope_and_policy(root, scope_file)
    except LcbError as exc:
        json_emit(deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK
    if scope is None and policy is None:
        json_emit(allow(), pretty=pretty)
        return EXIT_OK

    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    raw_tool_name = payload.get("tool_name")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = payload.get("toolName")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        raw_tool_name = tool_call.get("name")
    if not isinstance(raw_tool_name, str) or not raw_tool_name.strip():
        json_emit(deny(_missing_tool_reason(scope)), pretty=pretty)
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
        json_emit(deny(_state_error_reason(exc)), pretty=pretty)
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
            if isinstance(val, list):  # Codex CLI's shell tool sends an argv array
                val = " ".join(str(part) for part in val)
            if isinstance(val, str) and val.strip():
                cmd_line = val
                break
        denial = _check_run_command(root, base_cwd, scope, cmd_line, existing_nontest, policy, check_write=_check_proposed_write)

    if denial is not None:
        json_emit(deny(denial), pretty=pretty)
    else:
        json_emit(allow(), pretty=pretty)
    return EXIT_OK


_HUMAN_ONLY_CODES = frozenset({"stop_for_human", "scope_state_tampered"})


def _only_a_human_can_help(violations: list[dict[str, Any]]) -> bool:
    """A human-only stop: the first block already said to ask a human, and the agent can clear nothing else."""
    codes = {v.get("code") for v in violations}
    return bool(codes & _HUMAN_ONLY_CODES) and codes <= _HUMAN_ONLY_CODES | {"stale_or_missing_verify_receipt"}


_STOP_BLOCK = "stop_block.json"  # in <git-dir>/lcb/, never created by lcb (without scope.json it reads as tampered)


def _stop_tree(root: Path) -> str | None:
    try:
        return f"{head_sha(root)} {compute_tree_hash(root)}"  # tracked + untracked non-ignored, .lcb excluded
    except (LcbError, OSError):
        return None


def _swap_stop_record(root: Path, tree: str | None) -> str | None:
    """Replace lcb's Claude Stop record with `tree` (None or a failed write removes it); return the old one."""
    try:
        record = git_state_dir(root) / _STOP_BLOCK
        if not stat.S_ISDIR(record.parent.lstat().st_mode):
            return None
    except (LcbError, OSError):
        return None
    old = None
    with suppress(OSError, UnicodeDecodeError):
        old = read_regular_file(record).decode()
    with suppress(LcbError, OSError):
        if tree is not None:
            write_state_file(record.parent, _STOP_BLOCK, tree)  # no mkdir: the directory is the base
            return old
    with suppress(OSError):
        record.unlink()  # a symlink is unlinked, never followed
    return old


def _handle_hook_zcode_stop(args: argparse.Namespace) -> int:
    pretty = bool(getattr(args, "pretty", False))
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(stdin_err, _NEXT_PAYLOAD)},
            pretty=pretty,
        )
        return EXIT_OK
    repeat_stop = payload.get("stop_hook_active") is True or payload.get("stopHookActive") is True
    if args.mode != "hook-claude-stop" and repeat_stop:
        json_emit({}, pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(
            cwd_raw, args.repo, args.scope, _hook_project_dir(args, args.mode), _hook_host(args.mode)
        )
    except LcbError as exc:
        if exc.code in ("project_not_a_repo", "invalid_project_root"):
            if repeat_stop:
                json_emit({}, pretty=pretty)
                return EXIT_OK
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
        return EXIT_OK

    enrolled = _enforce_required_policy_stop(args, root)
    if enrolled is not None:
        json_emit(enrolled, pretty=pretty)
        return EXIT_OK
    if root is None or scope_file is None:
        json_emit({}, pretty=pretty)
        return EXIT_OK

    tree = _stop_tree(root) if args.mode == "hook-claude-stop" and repeat_stop else None
    if tree is not None and _swap_stop_record(root, tree) == tree:  # unchanged since lcb's own Claude block
        json_emit({}, pretty=pretty)
        return EXIT_OK
    if args.mode == "hook-claude-stop":
        _swap_stop_record(root, None)  # the guard runs: only a block on violations below records a tree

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

    if code == EXIT_OK or (repeat_stop and _only_a_human_can_help(report["violations"])):
        json_emit({}, pretty=pretty)
        return EXIT_OK

    if args.mode == "hook-claude-stop":
        _swap_stop_record(root, tree or _stop_tree(root))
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
        root, scope_file, base_cwd = _resolve_hook_repo_and_scope(
            cwd_raw, args.repo, args.scope, _hook_project_dir(args, args.mode), _hook_host(args.mode)
        )
    except LcbError as exc:
        if exc.code in ("project_not_a_repo", "invalid_project_root"):
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(_plain_deny(_state_error_reason(exc)), pretty=pretty)
        return EXIT_OK

    enrolled = _enforce_required_policy_pretool(args, root)
    if enrolled is not None:
        json_emit(enrolled, pretty=pretty)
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
        denial = _check_run_command(root, bash_cwd, scope, cmd_line, existing_nontest, policy, check_write=_check_proposed_write)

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
        root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(
            cwd_raw, args.repo, args.scope, _hook_project_dir(args, args.mode), _hook_host(args.mode)
        )
    except LcbError as exc:
        if exc.code in ("project_not_a_repo", "invalid_project_root"):
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
        return EXIT_OK

    enrolled = _enforce_required_policy_stop(args, root)
    if enrolled is not None:
        json_emit(enrolled, pretty=pretty)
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


def _handle_hook_gemini_stop(args: argparse.Namespace) -> int:
    """Gemini CLI AfterAgent: exit 0 + `{}` to accept the response, exit 2 + stderr reason to retry.

    The deny/retry reason goes to stderr (Gemini CLI uses it as the retry prompt) with `Next:` hints;
    a repeated stop (`stop_hook_active`) still blocks, so a turn that keeps failing ends in a visible
    failure instead of a loop. Other harness contracts come from the other hook modes.
    """
    pretty = bool(getattr(args, "pretty", False))
    payload, stdin_err = _read_hook_stdin()
    if stdin_err is not None:
        json_emit({"decision": "deny", "reason": _stop_error_reason(stdin_err, _NEXT_PAYLOAD)}, pretty=pretty)
        return EXIT_OK
    if payload.get("stop_hook_active") is True:
        json_emit({"decision": "deny", "reason": _stop_error_reason("the working tree still breaks the scope after retry")}, pretty=pretty)
        return EXIT_OK

    cwd_raw = payload.get("cwd") if isinstance(payload.get("cwd"), str) else None
    try:
        root, scope_file, _base_cwd = _resolve_hook_repo_and_scope(cwd_raw, args.repo, args.scope)
    except LcbError as exc:
        json_emit({"decision": "deny", "reason": _stop_error_reason(exc.message)}, pretty=pretty)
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
            mode="hook-opencode-stop",
            no_require_verify=bool(args.no_require_verify),
        )
    except LcbError as exc:
        json_emit({"decision": "deny", "reason": _stop_error_reason(exc.message)}, pretty=pretty)
        return EXIT_OK

    if code == EXIT_OK:
        json_emit({}, pretty=pretty)
        return EXIT_OK

    json_emit({"decision": "deny", "reason": _stop_reason(report["violations"])}, pretty=pretty)
    return EXIT_OK


_HOOK_HANDLERS = {
    "hook-pretool": _handle_hook_pretool,
    "hook-stop": _handle_hook_stop,
    # Claude Code and ZCode share the hook payload and the decisions; the Claude modes print Claude Code output.
    "hook-claude-pretool": _handle_hook_zcode_pretool,
    "hook-claude-stop": _handle_hook_zcode_stop,
    "hook-zcode-pretool": _handle_hook_zcode_pretool,
    "hook-zcode-stop": _handle_hook_zcode_stop,
    "hook-opencode-pretool": _handle_hook_opencode_pretool,
    "hook-opencode-stop": _handle_hook_opencode_stop,
    "hook-gemini-stop": _handle_hook_gemini_stop,
    # Codex CLI shares the zcode payload; only the printed decisions differ.
    "hook-codex-pretool": _handle_hook_zcode_pretool,
    "hook-codex-stop": _handle_hook_zcode_stop,
}


def _hook_config_dir(raw: str, fallback_repo: str, mode: str, project_dir: str | None = None) -> str:
    """The directory whose repository the hook will run git in (as `_resolve_hook_repo_and_scope`)."""
    project = _claude_project_dir(mode) if project_dir is None else project_dir
    if project:
        return project
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        payload = {}
    cwd = payload.get("cwd") if isinstance(payload, dict) else None
    base = Path(cwd) if isinstance(cwd, str) and cwd else Path(fallback_repo)
    # As `_resolve_hook_repo_and_scope`: a file's directory; a missing `cwd` falls back to `--repo`.
    if not base.exists():
        base = Path(fallback_repo)
    return str(base.parent if base.is_file() else base)


def _hook_failure(mode: str, exc: Exception) -> dict[str, Any]:
    """Fail-closed hook output for an unexpected error: harnesses treat a crashed hook as "allow"."""
    message = exc.message if isinstance(exc, LcbError) else f"{type(exc).__name__}: {exc}"
    if isinstance(exc, LcbError) and "reason" in exc.details and "next" in exc.details:  # a refusal for a human
        reason = _with_next(str(exc.details["reason"]), str(exc.details["next"]))
    else:
        reason = _with_next(
            f"LCB guard failed: {message}",
            "retry the tool call; if it fails again, run `lcb.py guard` and report the error to a human.",
        )
    if mode == "hook-claude-pretool":
        return _claude_pretool_deny(reason)
    if mode == "hook-codex-pretool":
        return _codex_pretool_deny(reason)
    if mode == "hook-zcode-pretool":
        return _zcode_pretool_deny(reason)
    if mode.endswith("-pretool"):
        return _plain_deny(reason)
    return {"decision": "continue" if mode == "hook-stop" else "block", "reason": name_lcb_commands(reason)}


def _handle_guard(args: argparse.Namespace) -> int:
    # Every git call the guard makes inherits this: a replace ref must not change what a commit contains.
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    hook = _HOOK_HANDLERS.get(args.mode)
    if hook is not None:
        try:
            raw = sys.stdin.read()
            sys.stdin = io.StringIO(raw)  # the handler reads the same payload
            bound_root = _hook_project_dir(args, args.mode)
            require_project_at_lcb_root(bound_root, _hook_host(args.mode))  # file system only, before any git
            require_safe_git_config(_hook_config_dir(raw, args.repo, args.mode, bound_root))  # before any git call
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



def _shell_quote(value: str) -> str:
    """POSIX shell quoting (stdlib `shlex.quote`)."""
    return shlex.quote(value)


def _codex_install_hooks_document() -> dict[str, Any]:
    """The exact `$CODEX_HOME/hooks.json` shape Codex CLI 0.176.0-alpha.10 dispatches:
    wrapper object with `description` + per-event arrays; handler `type` is the lowercase
    string `command`; `command` is a single shell string; the matcher is a regex string.
    This shape was verified as true native callbacks (PreToolUse allow/deny, Stop
    deny/accept) in the codex-hook-qualification F3 run."""
    return {
        "PreToolUse": [
            {
                "matcher": "*",
                "hooks": [
                    {
                        "type": "command",
                        "command": (
                            "python3 "
                            + _shell_quote("${LCB_INSTALL_ROOT}/scripts/lcb.py")
                            + " guard --mode hook-codex-pretool --no-require-verify"
                        ),
                    }
                ],
            }
        ],
        "Stop": [
            {
                "matcher": "*",
                "hooks": [
                    {
                        "type": "command",
                        "command": (
                            "python3 "
                            + _shell_quote("${LCB_INSTALL_ROOT}/scripts/lcb.py")
                            + " guard --mode hook-codex-stop --no-require-verify"
                        ),
                    }
                ],
            }
        ],
    }


def _codex_install_render(install_root: Path) -> dict[str, Any]:
    """Render the hooks document for an explicit, already-trusted install root.

    The guard never writes to or reads the user's live `$CODEX_HOME`; the maintainer chooses
    both the root (must contain `scripts/lcb.py`) and the output file. `$LCB_INSTALL_ROOT`
    placeholders are substituted with the shell-quoted absolute path, so relocatable
    bundles stay deterministic (identical bytes for identical root and version) and paths
    with spaces quote correctly. The command stays a single string: that is the only
    `command` form Codex CLI 0.176.0-alpha.10 parses (an argv array does not load).
    """
    lcb_entry = install_root / "scripts" / "lcb.py"
    if not lcb_entry.is_file():
        raise LcbError(
            f"install root does not contain scripts/lcb.py: {install_root}",
            EXIT_CLI_ERROR,
            code="codex_install_root",
            details={"install_root": str(install_root), "expected_entry": "scripts/lcb.py"},
        )
    doc = _codex_install_hooks_document()
    for groups in doc.values():
        for group in groups:
            for handler in group["hooks"]:
                if handler.get("type") == "command" and isinstance(handler.get("command"), str):
                    handler["command"] = handler["command"].replace(
                        _shell_quote("${LCB_INSTALL_ROOT}/scripts/lcb.py"),
                        _shell_quote(str(lcb_entry)),
                    )
    # Codex CLI 0.176.0-alpha.10 only parses the wrapper shape: unknown top-level fields
    # (a bare per-event document) are a config parse error and disable hooks entirely.
    return {"description": "LCB guard hooks", "hooks": doc}


def _codex_install_merge(existing: dict[str, Any], new_doc: dict[str, Any]) -> dict[str, Any]:
    """Safe merge: existing events/matcher groups/handlers are preserved; only the LCB
    handler is appended (an identical command is not duplicated). Nothing is removed or
    overwritten, so unrelated user hooks keep working."""
    merged = dict(existing)
    merged.setdefault("hooks", {})
    # `new_doc` is either the raw per-event document or a full `{"hooks": ...}` wrapper.
    incoming = new_doc.get("hooks", new_doc) if isinstance(new_doc, dict) else new_doc
    for event, groups in incoming.items():
        existing_groups = merged["hooks"].setdefault(event, [])
        if not isinstance(existing_groups, list):
            raise LcbError(
                f"existing hooks.json event {event!r} is not a list; merge refused",
                EXIT_CLI_ERROR,
                code="codex_install_merge_conflict",
                details={"event": event},
            )
        for group in groups:
            match = next(
                (g for g in existing_groups if g.get("matcher") == group["matcher"] and isinstance(g, dict)),
                None,
            )
            if match is None:
                existing_groups.append(json.loads(json.dumps(group)))
                continue
            hooks_list = match.setdefault("hooks", [])
            if not isinstance(hooks_list, list):
                raise LcbError(
                    f"existing hooks.json matcher group for {event!r} has a non-list hooks entry; merge refused",
                    EXIT_CLI_ERROR,
                    code="codex_install_merge_conflict",
                    details={"event": event},
                )
            for handler in group["hooks"]:
                if handler not in hooks_list:
                    hooks_list.append(handler)
    return merged


def _handle_hook_codex_install(args: argparse.Namespace) -> int:
    """Handle `lcb.py hook codex-install`.

    Renders (and optionally writes) the `$CODEX_HOME/hooks.json` document for the explicit
    trusted install root. Without `--output`/`--apply` it only prints the JSON envelope,
    so a dry run never touches any file; `--output` must not already exist (the CLI never
    overwrites); `--apply` merges into an existing file, preserving every existing event,
    matcher group and handler.
    """
    install_root = Path(args.install_root).expanduser().resolve()
    new_doc = _codex_install_render(install_root)
    output = getattr(args, "output", None)
    apply_path = getattr(args, "apply", None)
    if output is not None and apply_path is not None:
        raise LcbError(
            "--output and --apply are mutually exclusive",
            EXIT_CLI_ERROR,
            code="invalid_argument",
        )
    written_path: str | None = None
    merged_existing: dict[str, Any] | None = None
    if output is not None:
        out_path = Path(output)
        if out_path.exists() or out_path.is_symlink():
            raise LcbError(
                f"Refusing to overwrite existing output destination: {out_path}",
                EXIT_POLICY_FAIL,
                code="output_exists",
                details={"output": str(out_path)},
            )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(new_doc, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        written_path = str(out_path)
    elif apply_path is not None:
        apply = Path(apply_path)
        existing: dict[str, Any] = {}
        if apply.exists() or apply.is_symlink():
            try:
                loaded = json.loads(apply.read_text(encoding="utf-8"))
            except ValueError as exc:
                raise LcbError(
                    f"existing hooks file is not valid JSON: {apply}",
                    EXIT_CLI_ERROR,
                    code="codex_install_merge_conflict",
                    details={"path": str(apply)},
                ) from exc
            if not isinstance(loaded, dict):
                raise LcbError(
                    f"existing hooks file is not a JSON object: {apply}",
                    EXIT_CLI_ERROR,
                    code="codex_install_merge_conflict",
                    details={"path": str(apply)},
                )
            existing = loaded
        merged = _codex_install_merge(existing, new_doc)
        payload_bytes = json.dumps(merged, indent=2, sort_keys=True) + "\n"
        if apply.exists():
            backup = apply.with_name(apply.name + ".lcb-backup")
            if not backup.exists():
                backup.write_bytes(apply.read_bytes())
        apply.parent.mkdir(parents=True, exist_ok=True)
        apply.write_text(payload_bytes, encoding="utf-8")
        written_path = str(apply)
        merged_existing = existing if existing else None
    json_emit(
        {
            "ok": True,
            "install_root": str(install_root),
            "hooks": new_doc,
            "output": written_path,
            "merged_into_existing": merged_existing,
        },
        pretty=bool(getattr(args, "pretty", False)),
    )
    return EXIT_OK


def register_subparsers(subparsers: Any) -> None:
    """Register `scope`, `verify`, and `guard` subcommand parsers."""
    hook_parser = subparsers.add_parser(
        "hook",
        help="Host hook registration helpers",
    )
    hook_sub = hook_parser.add_subparsers(dest="hook_command", metavar="<subcommand>")

    codex_install = hook_sub.add_parser(
        "codex-install",
        help="Render the Codex CLI $CODEX_HOME/hooks.json from an explicit trusted install root",
    )
    codex_install.add_argument("install_root", metavar="INSTALL_ROOT", help="Trusted install root containing scripts/lcb.py")
    codex_install.add_argument(
        "--output",
        default=None,
        help="New file to write (refuses to overwrite an existing file); omit for a dry-run print",
    )
    codex_install.add_argument(
        "--apply",
        default=None,
        metavar="FILE",
        help="Merge into an existing hooks.json (preserves all existing events, matchers and handlers)",
    )
    codex_install.set_defaults(func=_handle_hook_codex_install)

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
    verify_parser.add_argument("--reply-stdin", action="store_true", help="Pass model reply on stdin and bind its digest to the receipt")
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
            "hook-claude-pretool",
            "hook-claude-stop",
            "hook-zcode-pretool",
            "hook-zcode-stop",
            "hook-opencode-pretool",
            "hook-opencode-stop",
            "hook-gemini-stop",
            "hook-codex-pretool",
            "hook-codex-stop",
        ],
        default="cli",
        help="Enforcement surface mode (default: cli)",
    )
    guard_parser.add_argument(
        "--project-root",
        default=None,
        metavar="DIR",
        help=(
            "Hook modes only: the absolute project-root directory the host invocation trusts; its repository "
            "is guarded wherever the payload's cwd is (Claude Code modes use $CLAUDE_PROJECT_DIR instead)"
        ),
    )
    guard_parser.add_argument(
        "--require-policy",
        action="store_true",
        help=(
            "Hook modes only: enroll this repository's bound project-root invocation in mandatory committed "
            "policy; without a valid `.lcb-policy.json` at HEAD every pretool call denies and stop blocks "
            "(no fallback to an uncommitted policy)"
        ),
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
