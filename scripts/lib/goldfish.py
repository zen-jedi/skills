"""`goldfish pack`: the fresh-context handoff bundle, built only from git and `.lcb/` state (stdlib only).

The bundle names what changed and under which scope. It reads no environment and copies no
conversation, command output or receipt argv (shell-expanded, so it may hold a secret). The only strings
it copies verbatim are the scope's own fields (target paths, globs, `verification_cmd` as given to
triage), each type-checked, so a fresh reviewer starts from the repository.
"""

from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    LcbError,
    compute_tree_hash,
    head_sha,
    json_emit,
    repo_root,
    write_state_file,
)
from .guard import QUIRKS_REL, _collect_diff_changes, _collect_working_changes, _commands_match, _is_quirks_log
from .review_output import add_compact_option, emit_snapshot
from .triage import SCOPE_REL, read_active_scope

BUNDLE_REL = ".lcb/goldfish_bundle.json"
RECEIPT_REL = ".lcb/verify_receipt.json"
BUNDLE_SCHEMA_VERSION = "1.0"
def _is_str(v: Any) -> bool:
    return isinstance(v, str)


def _is_str_list(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _opt(check: Any) -> Any:
    return lambda v: v is None or check(v)


# Structured scope fields copied into the bundle, with the type each must have; anything else is left out.
_SCOPE_FIELDS = {
    "lane": _is_str,
    "base_ref": _is_str,
    "targets": _is_str_list,
    "allowed_paths": _is_str_list,
    "locked_test_paths": _is_str_list,
    "locked_tests_base_ref": _opt(_is_str),
    "max_nontest_files": _is_int,
    "verification_cmd": _opt(_is_str),
    "stop_criteria_triggered": _is_str_list,
    "wave_id": _opt(_is_int),
}
# Receipt fields copied into the bundle; `cmd` (argv), `output_tail` (test output) and `cwd` are left out.
_RECEIPT_FIELDS = {
    "exit_code": _opt(_is_int),
    "passed": lambda v: isinstance(v, bool),
    "tree_hash": _opt(_is_str),
    "head_sha": _opt(_is_str),
    "tests_executed": _opt(_is_int),
    "finished_at": _opt(_is_str),
}


def _typed(data: dict[str, Any], fields: dict[str, Any]) -> dict[str, Any]:
    return {key: data[key] for key, check in fields.items() if key in data and check(data[key])}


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


def _receipt_summary(root: Path, tree_hash: str, scope_cmd: Any) -> dict[str, Any] | None:
    path = root / RECEIPT_REL
    if path.is_symlink() or not path.is_file():
        return None
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(receipt, dict):
        return None
    summary = _typed(receipt, _RECEIPT_FIELDS)
    summary["cmd_matches_scope"] = _commands_match(receipt.get("cmd"), scope_cmd if _is_str(scope_cmd) else None)
    summary["fresh"] = (
        receipt.get("passed") is True and receipt.get("tree_hash") == tree_hash and summary["cmd_matches_scope"]
    )
    return summary


def _write_bundle(root: Path, bundle: dict[str, Any]) -> Path:
    """Write the bundle atomically into a real `.lcb/` directory, refusing symlinks at every component."""
    return write_state_file(root, BUNDLE_REL, json.dumps(bundle, indent=2) + "\n")


def _handle_goldfish_pack(args: argparse.Namespace) -> int:
    no_scope = bool(getattr(args, "no_scope", False))
    spec = getattr(args, "spec", None)
    ref = getattr(args, "ref", None)
    if no_scope and (spec is not None or ref is not None):
        raise LcbError(
            "`goldfish pack --no-scope` cannot be combined with `--ref` or `--spec`.",
            EXIT_CLI_ERROR,
            code="cli_error",
        )
    if getattr(args, "compact", None) is not None and (ref is None or spec is not None):
        raise LcbError("--compact requires --ref without --spec", EXIT_CLI_ERROR, code="cli_error")
    if spec is not None:
        from . import alignment

        json_emit(alignment.build_packet_from_file(spec, repo=args.repo, ref=ref), pretty=bool(getattr(args, "pretty", False)))
        return EXIT_OK
    root = repo_root(args.repo)
    if ref is not None:
        from .review_map import snapshot_map

        emit_snapshot(root, args, snapshot_map(root, ref))
        return EXIT_OK
    head = head_sha(root)
    if no_scope:
        base_ref = head or "HEAD"
        diff_paths = sorted(
            _collect_working_changes(root) | (_collect_diff_changes(root, base_ref) if head is not None else set())
        )
        scope_fields: dict[str, Any] = {}
        scope_cmd: Any = None
    else:
        scope = _active_scope(root)
        base_ref = str(scope["base_ref"]).strip()
        diff_paths = sorted(_collect_working_changes(root) | _collect_diff_changes(root, base_ref))
        scope_fields = _typed(scope, _SCOPE_FIELDS)
        scope_cmd = scope.get("verification_cmd")
    tree_hash = compute_tree_hash(root, exclude_lcb=True)
    bundle: dict[str, Any] = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "created_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "base_ref": base_ref,
        "head_sha": head,
        "tree_hash": tree_hash,
        "diff_paths": diff_paths,
        "scope": scope_fields,
        "verify_receipt": _receipt_summary(root, tree_hash, scope_cmd),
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
        help=f"Write {BUNDLE_REL} from git and `.lcb/` state (no conversation text)",
    )
    add_compact_option(pack)
    pack.add_argument("--ref", help="Emit a fresh-context snapshot map on stdout (or bind a ref into --spec)")
    pack.add_argument(
        "--no-scope",
        action="store_true",
        help="Write a scope-free handoff bundle without requiring .lcb/scope.json",
    )
    pack.add_argument(
        "--spec",
        type=Path,
        help="Emit a deterministic, conversation-free Statement Alignment packet for a project spec",
    )
    pack.set_defaults(func=_handle_goldfish_pack)
