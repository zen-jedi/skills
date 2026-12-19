"""Host hook payload decoding and adapter decision encoding (Python 3 stdlib only).

This module owns the pure host-protocol responsibilities the guard's hook modes
share: reading the hook payload from stdin, extracting tool names/inputs and
patch or multiedit target paths in each adapter's payload shape, and encoding
each host's allow/deny/block decision JSON. It holds no policy and touches no
repository state; `guard.py` keeps every decision (`_check_proposed_write`,
`_check_run_command`, `_evaluate_guard`) and imports only these helpers, so the
enforcement surface is unchanged.
"""

from __future__ import annotations

import json
import re
import shlex
import sys
from collections.abc import Callable
from os import environ
from typing import Any

from .git_ops import EXIT_CLI_ERROR, EXIT_OK
from .sandbox import name_lcb_commands
from .shell_guard import _with_next

# Write-tool payload path argument keys, in the order each adapter's payload is probed.
_PATH_ARG_KEYS = ("Path", "path", "file_path", "filePath", "notebook_path", "TargetFile", "target_file")
# ApplyPatch payload keys that can carry the patch text.
_APPLY_PATCH_TEXT_KEYS = ("patchText", "patch", "input", "diff", "patch_text", "raw_patch")
_APPLY_PATCH_HEADER_RE = re.compile(r"^\*\*\*\s+(?:(?:Update|Add|Delete)\s+File|Move\s+to):\s*(.+?)\s*$")
_UNIFIED_DIFF_HEADER_RE = re.compile(r"^(?:\+\+\+|---)\s+(.+?)\s*$")

# "Next:" hints every hook deny reason ends with (the state hints live in guard.py where they are used).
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


def _read_hook_stdin() -> tuple[dict[str, Any], str | None]:
    """(parsed payload, error). An empty or non-object payload is a typed error, never a crash."""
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
    project = environ.get("CLAUDE_PROJECT_DIR") if mode.startswith("hook-claude-") else None
    return project or None


def _hook_host(mode: str) -> str:
    """The host the hook payload came from, for messages naming whose project directory/root it is."""
    if mode == "hook-gemini-pretool":
        return "Gemini CLI"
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


def _payload_cwd(payload: dict[str, Any]) -> str | None:
    """The payload's `cwd` when it is a string, else None."""
    cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) else None


def _deny_reason(reason: str) -> str:
    """Final form of every pretool deny reason: it always says what to do next, naming lcb exactly."""
    return name_lcb_commands(_with_next(reason, _NEXT_GENERIC))


def _stdin_error_reason(err: str) -> str:
    return _with_next(err, _NEXT_PAYLOAD)


def _state_error_reason(message: str | Exception) -> str:
    """A broken scope/policy state as a Next-hinted reason (`LcbError.message` unwrapped, as callers pass it)."""
    if isinstance(message, Exception):
        message = getattr(message, "message", str(message))
    return _with_next(message, _NEXT_BROKEN_STATE)  # appended even when the message has its own hint


def _missing_tool_reason(scope: dict[str, Any] | None) -> str:
    active = "LCB scope lock" if scope is not None else "LCB policy"
    return _with_next(f"Missing hook tool payload while {active} is active", _NEXT_PAYLOAD)


def _missing_tool_name_reason(scope: dict[str, Any] | None) -> str:
    """Reason when a payload carries a tool call without a usable name."""
    active = "LCB scope lock" if scope is not None else "LCB policy"
    return _with_next(f"Missing hook tool name while {active} is active", _NEXT_PAYLOAD)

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


def _tool_name_from_payload(payload: dict[str, Any], *keys: str, default_from_tool_call: bool = True) -> str | None:
    """The tool name an adapter's payload carries, or None when no usable name is present.

    `keys` are the adapter-specific top-level keys in probe order (e.g. `tool`,
    `tool_name`, `toolName`); the shared `toolCall.name` is the last resort.
    """
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    for key in keys:
        raw = payload.get(key)
        if isinstance(raw, str) and raw.strip():
            return raw.strip().lower()
    if default_from_tool_call:
        raw = tool_call.get("name")
        if isinstance(raw, str) and raw.strip():
            return raw.strip().lower()
    return None


def _tool_input_from_payload(payload: dict[str, Any], *keys: str) -> dict[str, Any]:
    """The tool input dict an adapter's payload carries: the first dict among `keys`, then `toolCall.args`."""
    tool_call = payload.get("toolCall") if isinstance(payload.get("toolCall"), dict) else {}
    for key in keys:
        raw = payload.get(key)
        if isinstance(raw, dict):
            return raw
    raw = tool_call.get("args")
    return raw if isinstance(raw, dict) else {}


def _write_tool_target(tool_input: dict[str, Any]) -> str | None:
    """The first non-empty path argument a write tool's payload carries, else None."""
    for key in _PATH_ARG_KEYS:
        val = tool_input.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    return None


def _shell_command_from_input(
    tool_input: dict[str, Any], *, argv_lists: bool = False, keys: tuple[str, ...] = ("command", "CommandLine", "cmd")
) -> str:
    """The command line a shell tool's payload carries, else "".

    With `argv_lists`, serialize a list as individual shell words, preserving a
    shell's entire -c script and empty positional arguments. `keys` overrides the probe
    order (the legacy `hook-pretool` payload probes `CommandLine` first).
    """
    for key in keys:
        val = tool_input.get(key)
        if argv_lists and isinstance(val, list):
            val = shlex.join(str(part) for part in val)
        if isinstance(val, str) and val.strip():
            # A literal NUL cannot cross an exec boundary. Keep invalid payloads
            # on the hook failure path. Shell escape sequences are still source.
            if "\x00" in val:
                raise ValueError("embedded null byte in shell command")
            return val
    return ""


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


def _apply_patch_delete_targets(tool_input: dict[str, Any]) -> set[str]:
    """Paths a ZCode ApplyPatch payload removes (`*** Delete File: <path>`), with no other mention.

    Removing a name never changes the inode a hard link shares, so the caller marks these targets as
    non-content writes. A path counts as a removal only when it appears as nothing but a Delete target:
    any update source — an `*** Update File`/`*** Add File` header, a unified-diff `--- a/<path>` /
    `+++ b/<path>` header (after stripping the `a/`/`b/` prefixes), or a `path`/`file_path`/`Path`/
    `TargetFile`/`target_file` entry in the input or its `operation`/`operations` — makes it a content
    write again, because the payload rewrites that file's content in place. A multiedit payload's edited
    paths count too (`filePath`/`notebook_path` and every `edits[]` entry's path keys, the same keys
    `_extract_multiedit_targets` reads), so a multiedit payload that also deletes an edited path is a
    content write, not a removal.
    """
    deleted: set[str] = set()
    touched: set[str] = set()

    def _clean(raw: Any, *, strip_ab: bool = False) -> str:
        if not isinstance(raw, str):
            return ""
        val = raw.strip()
        if not val:
            return ""
        if strip_ab:
            val = val.split("\t", 1)[0].strip().strip("\"'")
            if val.startswith(("a/", "b/")):
                val = val[2:]
        else:
            val = val.strip("\"'")
        return "" if val == "/dev/null" else val

    for key in _APPLY_PATCH_TEXT_KEYS:
        text = tool_input.get(key)
        if not isinstance(text, str) or not text:
            continue
        for line in text.splitlines():
            m = _APPLY_PATCH_HEADER_RE.match(line)
            if m is not None:
                val = _clean(m.group(1))
                if val:
                    (deleted if line.lstrip("*").strip().startswith("Delete") else touched).add(val)
                continue
            um = _UNIFIED_DIFF_HEADER_RE.match(line)
            if um is not None:
                val = _clean(um.group(1), strip_ab=True)
                if val:
                    touched.add(val)

    # Every group that can name an updated path: the input itself, a structured `operation`, and the
    # `edits[]`/`operations[]` entries (multiedit payloads name their path inside each edit).
    groups: list[Any] = [tool_input, tool_input.get("operation")]
    for list_key in ("edits", "operations"):
        items = tool_input.get(list_key)
        if isinstance(items, list):
            groups.extend(item for item in items if isinstance(item, dict))
    for group in groups:
        if not isinstance(group, dict):
            continue
        for key in _PATH_ARG_KEYS:
            val = _clean(group.get(key))
            if val:
                touched.add(val)
    return deleted - touched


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


def _zcode_pretool_allow() -> dict[str, Any]:
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "allow",
        }
    }


def _plain_deny(reason: str) -> dict[str, Any]:
    """Shared denial payload. Gemini forwards its reason on stderr."""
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


def _emit_hook_response(
    mode: str, answer: dict[str, Any], emit: Callable[..., None], *, pretty: bool,
) -> int:
    """Keep the caller's JSON writer for both the held answer and a late Git refusal."""
    if mode == "hook-gemini-pretool":
        if answer:
            print(answer["reason"], file=sys.stderr)
            return EXIT_CLI_ERROR
        emit({})
    else:
        emit(answer, pretty=pretty)
    return EXIT_OK


def _pretool_output(mode: str) -> tuple[Callable[[], dict[str, Any]], Callable[[str], dict[str, Any]]]:
    """(allow, deny) builders. Claude Code: no objection prints `{}`, since `"allow"` skips its permission prompt."""
    if mode == "hook-gemini-pretool":
        return dict, _plain_deny
    if mode == "hook-claude-pretool":
        return dict, _claude_pretool_deny
    if mode == "hook-codex-pretool":
        return dict, _codex_pretool_deny
    return _zcode_pretool_allow, _zcode_pretool_deny

# What resolves each stop-hook violation, by code.
_STOP_NEXT = {
    "stop_for_human": "ask a human to review the stop (`lcb.py scope show` shows the approval_request)",
    "out_of_scope": "revert files outside allowed_paths, or run `lcb.py scope release` and `triage --allowed-paths ...` "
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


def _hook_failure_release(mode: str, raw: str) -> dict[str, Any] | None:
    """The answer `mode`'s own stop handler gives a repeated stop, or None to keep the failure answer.

    A refusal raised before a stop handler runs (`_handle_guard`'s `require_project_at_lcb_root` /
    `require_safe_git_config`) must not trap a session whose harness already retried the stop, so the
    failure path releases it exactly the way the matching handler would. Each mode honours exactly the
    flags its own handler reads today, and answers exactly what that handler answers for a repeated
    stop: `{"decision": "allow"}` for `hook-stop` and `hook-opencode-stop`, `{}` for the ZCode/Codex
    modes (their handler answers an empty object, which those harnesses read as "proceed").
    `hook-claude-stop` and `hook-gemini-stop` never release: their handlers keep blocking a repeated
    stop (Claude releases only for a missing repository, an unchanged tree or a human-only violation,
    none of which a pre-handler refusal is). A payload that does not parse as a JSON object keeps the
    failure answer. Pretool modes are not stop modes.
    """
    flags = {
        "hook-stop": ("continuationActive",),
        "hook-zcode-stop": ("stop_hook_active", "stopHookActive"),
        "hook-codex-stop": ("stop_hook_active", "stopHookActive"),
        "hook-opencode-stop": ("continuationActive", "stop_hook_active", "stopHookActive"),
    }.get(mode)
    if flags is None:
        return None
    try:
        payload = json.loads(raw) if raw.strip() else {}
    except ValueError:
        return None
    if not isinstance(payload, dict) or not any(payload.get(flag) is True for flag in flags):
        return None
    return {"decision": "allow"} if mode in ("hook-stop", "hook-opencode-stop") else {}
