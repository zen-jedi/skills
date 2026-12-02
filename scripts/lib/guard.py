"""LCB scope, verify, and guard subsystems (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import ast
import io
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .approval import apply_ci_approval, approved_targets, request_for_id, scope_request_id, verify_approval
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    compute_tree_hash,
    git_can_store,
    git_state_dir,
    head_sha,
    is_test_path,
    is_tool_cache_file,
    json_emit,
    read_regular_file,
    realpath_in_repo,
    repo_root,
    run_git,
    write_state_file,
)
from .junit import (
    PROBE_ENV,
    PYTEST_COLLECT_DEFAULTS,
    JUnitReportError,
    Probe,
    PytestConfigError,
    base_pytest_patterns,
    case_is_test,
    ci_report_args,
    executed_cases,
    executed_tests,
    fresh_report_path,
    is_pytest_command,
    node_id_for,
    node_id_is,
    pytest_file_matches,
    pytest_name_matches,
    pytest_runner,
    read_probe,
    report_args,
    split_node_id,
    with_pytest_flags,
    write_probe,
)
from .policy import (
    POLICY_PATH,
    is_policy_path,
    policy_ref,
    protected_write_reason,
    read_policy_at,
    require_verify_command,
)
from .sandbox import (
    inside_an_lcb_worktree,
    name_lcb_commands,
    project_not_a_repo,
    require_project_at_lcb_root,
    require_safe_git_config,
    set_hint_root,
)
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
    paths: set[str] = set()
    for raw in res.stdout.split("\0") if res.returncode == 0 else []:
        # Classify git's own `/`-separated path: normalizing first would turn `x\.mypy_cache/` into a cache dir.
        # Untracked lists also skip what git cannot store (a sandbox placeholder, `git_can_store`).
        if skip_tool_caches and (is_tool_cache_file(raw) or not git_can_store(root, raw)):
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


# Environment that changes what pytest runs without showing in argv; set empty under a policy. Empty,
# not removed: `uv run` fills unset variables from `--env-file`/`UV_ENV_FILE` (`.env` in the tree) but
# keeps set ones, and pytest ignores both when empty.
_PYTEST_ENV_OVERRIDES = ("PYTEST_ADDOPTS", "PYTEST_PLUGINS")


@contextmanager
def _fresh_pycache(root: Path, env: dict[str, str]) -> Iterator[str]:
    """Point `PYTHONPYCACHEPREFIX` in `env` at a new empty directory outside `root`; yield it.

    Python then reads and writes bytecode only there, so a stale `.pyc` in the tree can never
    stand in for its source, and the run leaves no bytecode in the tree. `-E`/`-I` ignore the
    variable, so `_pycache_argv` also passes the directory as `-X pycache_prefix`.
    """
    tmp = Path(tempfile.mkdtemp(prefix="lcb-pycache-")).resolve()
    try:
        if tmp == root.resolve() or root.resolve() in tmp.parents:
            raise LcbError(
                f"Temporary directory {tmp} is inside the repository; bytecode must be written outside it. "
                "Next: set TMPDIR to a directory outside the repository and rerun.",
                EXIT_CLI_ERROR,
                code="invalid_tmpdir",
                details={"tmpdir": str(tmp)},
            )
        env["PYTHONPYCACHEPREFIX"] = str(tmp)
        yield str(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _pycache_argv(argv: list[str], prefix: str) -> list[str]:
    """`<python> ...` (also under `uv run`) gets `-X pycache_prefix=<prefix>` right after the executable;
    `-X` options hold under `-E`/`-I`."""
    python = pytest_runner(argv)[0]
    if python is None:
        return argv
    return [*argv[: python + 1], "-X", f"pycache_prefix={prefix}", *argv[python + 1 :]]


def _sourceless_bytecode(root: Path) -> list[str]:
    """`.pyc` files outside `__pycache__`: Python imports them without any source (`pkg/__init__.pyc`
    shadows `pkg.py`), whatever the cache prefix. `.git` and virtualenvs (`pyvenv.cfg`) are skipped."""
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git" and not (Path(dirpath, d, "pyvenv.cfg")).is_file()]
        if Path(dirpath).name != "__pycache__":
            found += [Path(dirpath, f).relative_to(root).as_posix() for f in filenames if f.lower().endswith(".pyc")]
    return sorted(found)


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
    pre_tree_hash = compute_tree_hash(root, exclude_lcb=True)
    current_head = head_sha(root)
    started_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    t0 = time.monotonic()

    # pytest: count executed tests from a JUnit report lcb owns, never from stdout (test code controls it).
    is_pytest = is_pytest_command(cmd_list)
    tests_executed: int | None = None
    report_error: str | None = None
    # Every runner gets a fresh bytecode directory outside the tree; only pytest also gets a report directory.
    with _fresh_pycache(root, run_env) as pycache, fresh_report_path(root) if is_pytest else nullcontext() as report:
        run_argv = _pycache_argv(
            with_pytest_flags(cmd_list, report_args(report)) if report is not None else cmd_list, pycache
        )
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
    finished_at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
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
    changed = _ci_uncommitted_paths(root)
    cur = head_sha(root)
    if base_sha and cur and base_sha != cur:
        changed.update(
            _git_z_list(root, ["diff-tree", "-r", "-z", "--no-renames", "--name-only", base_sha, cur], "changed paths")
        )
    return sorted(changed)


def _ci_uncommitted_paths(root: Path) -> set[str]:
    """Tracked paths whose index or working-tree copy differs from HEAD."""
    changed: set[str] = set()
    if head_sha(root) is None:
        return changed
    for args in (["diff-index", "--cached", "--name-only", "-z", "HEAD"], ["diff-files", "--name-only", "-z"]):
        changed.update(_git_z_list(root, args, "uncommitted changes"))
    return changed


def _ci_policy_violations(changed: list[str], policy: dict[str, Any], ref_label: str) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    for rel in changed:
        if rel == POLICY_PATH:
            violations.append(
                {
                    "code": "policy_modified",
                    "message": f"'{POLICY_PATH}' changed since {ref_label}; CI keeps enforcing the base policy. "
                    "Next: keep the policy change out of this change and let a human make it.",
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


def _static_tests(
    source: str,
    classes: tuple[str, ...] = PYTEST_COLLECT_DEFAULTS["python_classes"],
    functions: tuple[str, ...] = PYTEST_COLLECT_DEFAULTS["python_functions"],
) -> set[tuple[tuple[str, ...], str]]:
    """`(classes, function)` of the tests pytest collects from a module, read without running it.

    Top-level functions matching `functions` (`python_functions`, default `test`) and such methods defined
    in classes matching `classes` (`python_classes`, default `Test`; nested too) that have no
    `__init__`/`__new__`; fixtures and `__test__ = False` are skipped. Tests pytest finds another way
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

    def walk(body: list[ast.stmt], outer: tuple[str, ...]) -> None:
        for stmt in body:
            if isinstance(stmt, funcs) and pytest_name_matches(stmt.name, functions) and not _is_fixture_def(stmt):
                found.add((outer, stmt.name))
            elif isinstance(stmt, ast.ClassDef) and pytest_name_matches(stmt.name, classes):
                if _sets_test_false(stmt.body) or any(
                    isinstance(m, funcs) and m.name in ("__init__", "__new__") for m in stmt.body
                ):
                    continue
                walk(stmt.body, (*outer, stmt.name))

    walk(tree.body, ())
    return found


def _expected_locked_tests(
    root: Path, base_sha: str, policy: dict[str, Any], patterns: dict[str, tuple[str, ...]]
) -> dict[str, set[tuple[tuple[str, ...], str]]]:
    """Every locked test file at the base commit mapped to the tests `ast` lists there.

    `patterns` are the base commit's `python_files`/`python_classes`/`python_functions`
    (`base_pytest_patterns`): they decide which locked files are test files and which tests they hold.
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
        # pytest only collects `.py` files by `python_files` (a pattern such as `test_*` names data files too).
        if not rel.endswith(".py") or not pytest_file_matches(root.resolve() / rel, patterns["python_files"]):
            continue
        blob = run_git(root, ["cat-file", "blob", f"{base_sha}:{rel}"])
        if blob.returncode == 0 and _module_disables_collection(blob.stdout):
            continue
        listed = _static_tests(blob.stdout, patterns["python_classes"], patterns["python_functions"])
        expected[rel] = listed if blob.returncode == 0 else set()
    return expected


def _python_ignores_pythonpath(argv: list[str]) -> bool:
    """True for `<python> -I/-E ... -m pytest` (also under `uv run`): lcb's probe on PYTHONPATH cannot load there."""
    python = pytest_runner(argv)[0]
    if python is None:
        return False
    i = python + 1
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
    violations: list[dict[str, Any]] = []
    patterns = dict(PYTEST_COLLECT_DEFAULTS)
    if policy["locked_tests"]:
        try:
            patterns = base_pytest_patterns(root, base_sha)
        except PytestConfigError as exc:
            violations.append(
                {
                    "code": "locked_tests_not_run",
                    "message": f"Cannot read the base commit's pytest configuration ({exc}), so lcb cannot tell "
                    "which locked files are test files (python_files/python_classes/python_functions); "
                    "pytest's defaults were checked instead. Next: a human fixes the configuration in a "
                    "reviewed commit.",
                    "path": None,
                }
            )
    expected = _expected_locked_tests(root, base_sha, policy, patterns)
    base_env = os.environ.copy()
    for key in (PROBE_ENV, "GIT_NO_REPLACE_OBJECTS"):
        base_env.pop(key, None)
    base_env.update(dict.fromkeys(_PYTEST_ENV_OVERRIDES, ""))  # empty, so `uv run --env-file` cannot set them
    results: list[dict[str, Any]] = []
    cases: set[tuple[str, str, str]] = set()
    reported: set[str] = set()
    executed: set[str] = set()
    probe_errors: list[str] = []
    ran_pytest = False
    for rel in _sourceless_bytecode(root):
        violations.append({"code": "sourceless_bytecode", "path": rel, "message": f"'{rel}' is bytecode outside "
                           "__pycache__; Python runs it instead of any source. Next: delete it with `git rm`."})
    for argv in policy["ci_commands"]:
        is_pytest = is_pytest_command(argv)
        ran_pytest = ran_pytest or is_pytest
        tests_executed: int | None = None
        report_error: str | None = None
        env = dict(base_env)
        with _fresh_pycache(root, env) as pycache, fresh_report_path(root) if is_pytest else nullcontext() as report:
            run_argv = list(argv)
            probe: Probe | None = None
            if report is not None:
                probe = write_probe(report.parent)
                run_argv = with_pytest_flags(argv, ci_report_args(report, root, probe.module))
                env[PROBE_ENV] = str(probe.out)
                env["PYTHONPATH"] = os.pathsep.join(p for p in (str(report.parent), env.get("PYTHONPATH")) if p)
            try:
                proc = subprocess.run(
                    _pycache_argv(run_argv, pycache),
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
    path_violations = _ci_policy_violations(_ci_changed_paths(root, base_sha), policy, base_ref_override or "HEAD~1")
    # Tags are read here, before the first ci_commands entry runs the change's code.
    violations.extend(apply_ci_approval(root, base_sha, policy, path_violations, out, _ci_uncommitted_paths))
    if run_verify:
        results, verify_violations = _run_ci_commands(root, policy, base_sha)
        out["ci_commands"] = results
        out["tests_executed"] = sum(r["tests_executed"] or 0 for r in results)
        violations.extend(verify_violations)
    return out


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


def _resolve_hook_repo_and_scope(
    cwd_raw: str | None,
    fallback_repo: str,
    scope_arg: str,
    project_dir: str | None = None,
) -> tuple[Path | None, Path | None, Path]:
    """(root, scope file, directory relative paths resolve from).

    With `project_dir` the root is that directory's repository and the payload's `cwd` only resolves relative
    paths: git never runs in a repository the agent may have made (a nested one under `cwd`).
    """
    base_dir = Path(cwd_raw) if cwd_raw else Path(project_dir or fallback_repo)
    if not base_dir.exists():  # a deleted or misspelled cwd is judged against the hook's repo, not allowed
        base_dir = Path(project_dir or fallback_repo)
    try:
        root = repo_root(project_dir if project_dir else base_dir)
    except LcbError:
        if project_dir and inside_an_lcb_worktree(base_dir):
            raise project_not_a_repo(project_dir, base_dir) from None
        return None, None, base_dir
    set_hint_root(root)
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
    """Final form of every pretool deny reason: it always says what to do next, naming lcb exactly."""
    return name_lcb_commands(_with_next(reason, _NEXT_GENERIC))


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
    "stop_for_human": "ask a human to review the stop (`lcb.py scope show` shows the approval_request)",
    "out_of_scope": "revert files outside allowed_paths, or run `scope release` and `triage --allowed-paths ...` "
    "with them listed",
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
    return name_lcb_commands(f"LCB guard blocked stop: {summary}. Next: {'; '.join(hints)}.")


def _stop_error_reason(message: str, hint: str = _NEXT_BROKEN_STATE) -> str:
    return name_lcb_commands(_with_next(f"LCB guard check failed: {message}", hint))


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


def _claude_pretool_deny(reason: str) -> dict[str, Any]:
    """Claude Code deny: `continue: false` would end the turn, and a top-level `reason` is ignored."""
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": _deny_reason(reason),
        }
    }


def _pretool_output(mode: str) -> tuple[Callable[[], dict[str, Any]], Callable[[str], dict[str, Any]]]:
    """(allow, deny) builders. Claude Code: no objection prints `{}`, since `"allow"` skips its permission prompt."""
    if mode == "hook-claude-pretool":
        return dict, _claude_pretool_deny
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
            cwd_raw, args.repo, args.scope, _claude_project_dir(args.mode)
        )
    except LcbError as exc:
        if exc.code == "project_not_a_repo":
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(deny(_state_error_reason(exc)), pretty=pretty)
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
            cwd_raw, args.repo, args.scope, _claude_project_dir(args.mode)
        )
    except LcbError as exc:
        if exc.code == "project_not_a_repo":
            raise  # `_hook_failure` gives its own one-hint reason
        json_emit(
            {"decision": "block", "reason": _stop_error_reason(exc.message)},
            pretty=pretty,
        )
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
    # Claude Code and ZCode share the hook payload and the decisions; the Claude modes print Claude Code output.
    "hook-claude-pretool": _handle_hook_zcode_pretool,
    "hook-claude-stop": _handle_hook_zcode_stop,
    "hook-zcode-pretool": _handle_hook_zcode_pretool,
    "hook-zcode-stop": _handle_hook_zcode_stop,
    "hook-opencode-pretool": _handle_hook_opencode_pretool,
    "hook-opencode-stop": _handle_hook_opencode_stop,
}


def _hook_config_dir(raw: str, fallback_repo: str, mode: str) -> str:
    """The directory whose repository the hook will run git in (as `_resolve_hook_repo_and_scope`)."""
    project = _claude_project_dir(mode)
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
            require_project_at_lcb_root(_claude_project_dir(args.mode))  # file system only, before any git
            require_safe_git_config(_hook_config_dir(raw, args.repo, args.mode))  # before any other git call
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
            "hook-claude-pretool",
            "hook-claude-stop",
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
