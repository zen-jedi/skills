"""`goldfish pack`: the fresh-context handoff bundle, built only from git and `.lcb/` state (stdlib only).

The bundle names what changed and under which scope; it never copies text an agent wrote (no
conversation, no command output, no environment), so a fresh reviewer starts from the repository.
"""

from __future__ import annotations

import argparse
import json
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    LcbError,
    compute_tree_hash,
    head_sha,
    json_emit,
    repo_root,
)
from .guard import QUIRKS_REL, _collect_diff_changes, _collect_working_changes, _is_quirks_log
from .triage import SCOPE_REL, read_active_scope

BUNDLE_REL = ".lcb/goldfish_bundle.json"
RECEIPT_REL = ".lcb/verify_receipt.json"
BUNDLE_SCHEMA_VERSION = "1.0"
# Structured scope fields copied into the bundle; anything else in scope.json is left out.
_SCOPE_FIELDS = (
    "lane",
    "base_ref",
    "targets",
    "allowed_paths",
    "locked_test_paths",
    "locked_tests_base_ref",
    "max_nontest_files",
    "verification_cmd",
    "stop_criteria_triggered",
    "wave_id",
)
# Receipt fields copied into the bundle; `output_tail` (test output) and `cwd` are left out.
_RECEIPT_FIELDS = ("cmd", "exit_code", "passed", "tree_hash", "head_sha", "tests_executed", "finished_at")


def _active_scope(root: Path) -> dict[str, Any]:
    scope = read_active_scope(root)
    if not scope:
        raise LcbError(
            f"No readable active scope at {SCOPE_REL}; `goldfish pack` bundles a scoped change. "
            "Next: run `lcb.py triage --targets <paths> --allowed-paths <globs>` first.",
            EXIT_CLI_ERROR,
            code="missing_scope",
            details={"scope_path": SCOPE_REL},
        )
    base = scope.get("base_ref")
    if not isinstance(base, str) or not base.strip():
        raise LcbError(
            f"{SCOPE_REL} has no base_ref. Next: run `lcb.py scope show` and ask a human to repair the scope.",
            EXIT_CLI_ERROR,
            code="invalid_scope",
            details={"scope_path": SCOPE_REL},
        )
    return scope


def _receipt_summary(root: Path, tree_hash: str) -> dict[str, Any] | None:
    path = root / RECEIPT_REL
    if path.is_symlink() or not path.is_file():
        return None
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(receipt, dict):
        return None
    summary = {key: receipt.get(key) for key in _RECEIPT_FIELDS}
    summary["fresh"] = receipt.get("passed") is True and receipt.get("tree_hash") == tree_hash
    return summary


def _write_bundle(root: Path, bundle: dict[str, Any]) -> Path:
    """Write the bundle atomically into a real `.lcb/` directory, never through a symlink."""
    lcb_dir = root / ".lcb"
    if lcb_dir.is_symlink() or (lcb_dir.exists() and not lcb_dir.is_dir()):
        raise LcbError(
            ".lcb is not a real directory; refusing to write through it. "
            "Next: ask a human to remove the .lcb link and run triage again.",
            EXIT_POLICY_FAIL,
            code="invalid_path",
            details={"path": ".lcb"},
        )
    lcb_dir.mkdir(exist_ok=True)
    target = root / BUNDLE_REL
    try:
        mode = target.lstat().st_mode
    except FileNotFoundError:
        mode = None
    if mode is not None and stat.S_ISDIR(mode):
        raise LcbError(
            f"{BUNDLE_REL} is a directory. Next: remove it, then run `goldfish pack` again.",
            EXIT_POLICY_FAIL,
            code="invalid_path",
            details={"path": BUNDLE_REL},
        )
    fd, tmp = tempfile.mkstemp(prefix=".goldfish-", suffix=".json", dir=lcb_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(bundle, indent=2) + "\n")
        os.replace(tmp, target)  # replaces a symlink at `target` itself, never the file it points to
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return target


def _handle_goldfish_pack(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    scope = _active_scope(root)
    base_ref = str(scope["base_ref"]).strip()
    diff_paths = sorted(_collect_working_changes(root) | _collect_diff_changes(root, base_ref))
    tree_hash = compute_tree_hash(root, exclude_lcb=True)
    bundle: dict[str, Any] = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "created_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_ref": base_ref,
        "head_sha": head_sha(root),
        "tree_hash": tree_hash,
        "diff_paths": diff_paths,
        "scope": {key: scope[key] for key in _SCOPE_FIELDS if key in scope},
        "verify_receipt": _receipt_summary(root, tree_hash),
        "quirks_log": QUIRKS_REL if (root / QUIRKS_REL).is_file() and _is_quirks_log(root, QUIRKS_REL) else None,
    }
    _write_bundle(root, bundle)
    json_emit({"ok": True, "bundle_path": BUNDLE_REL, **bundle}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def register_subparsers(subparsers: Any) -> None:
    """Register the `goldfish` command and its `pack` subcommand."""
    parser = subparsers.add_parser("goldfish", help="Fresh-context handoff bundle")
    sub = parser.add_subparsers(dest="goldfish_command", metavar="<subcommand>")
    pack = sub.add_parser(
        "pack",
        help=f"Write {BUNDLE_REL} from the active scope and git (no conversation text)",
    )
    pack.set_defaults(func=_handle_goldfish_pack)
