"""`sandbox-profile`: Claude Code sandbox settings that turn the policy into OS-level write denials.

The commands named in `excludedCommands` run outside the sandbox, so they must be this exact, non-editable
`lcb.py`. Every hint that tells the agent to run an lcb command names it with the same prefix
(`name_lcb_commands`), so the agent never guesses among installed copies.
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any

from .git_ops import EXIT_OK, EXIT_POLICY_FAIL, LcbError, git_state_dir, json_emit, repo_root
from .policy import POLICY_PATH, read_policy_at
from .triage import SCOPE_REL, _normalize_rel

# Subcommands that write the state the profile denies; they run outside the sandbox.
EXCLUDED_SUBCOMMANDS = ("triage", "scope")
# Characters an lcb path may contain: anything else would need shell quoting (and then never match the
# excluded prefix) or is a wildcard in the `excludedCommands` pattern itself.
_SAFE_PATH_RE = re.compile(r"^/[A-Za-z0-9_./@+,:=%-]+$")
_SUBCOMMANDS = "triage|scope|verify|guard|goldfish|ground|worktree|pack|validate|sandbox-profile"
# A backticked lcb command: `lcb.py ...`, `<python> <path>/lcb.py ...`, or a bare `<subcommand> ...`.
_LCB_CMD_RE = re.compile(
    rf"`(?:(?:python3?\s+)?(?:\S*/)?lcb\.py(?=[\s`])\s*|(?=(?:{_SUBCOMMANDS})[\s`]))"
)


def lcb_script() -> Path:
    """Absolute physical path of the `lcb.py` this process runs."""
    return (Path(__file__).resolve().parents[1] / "lcb.py").resolve()


def lcb_prefix() -> str:
    """The prefix every hint and every `excludedCommands` entry uses: `python3 <abs lcb.py>`."""
    return f"python3 {lcb_script()}"


def name_lcb_commands(text: str) -> str:
    """Rewrite every backticked lcb command in `text` to start with `lcb_prefix()` (idempotent)."""
    prefix = lcb_prefix()
    return _LCB_CMD_RE.sub(lambda _m: f"`{prefix} ", text).replace(f"`{prefix} `", f"`{prefix}`")


def _refuse(message: str, code: str, **details: Any) -> LcbError:
    return LcbError(message, EXIT_POLICY_FAIL, code=code, details=details)


def _edit_tree_rule(root: Path, path: Path) -> str:
    """`Edit(./<rel>/**)` inside the repo, `Edit(//<abs>/**)` outside it (e.g. a linked worktree's git dir)."""
    if path.is_relative_to(root):
        return f"Edit(./{path.relative_to(root).as_posix()}/**)"
    return f"Edit(/{path.as_posix()}/**)"


def _policy_rules(pattern: str) -> list[str]:
    """Claude Code `Edit` rules matching what lcb's `_matches_glob(pattern)` matches (anchored at the repo)."""
    trailing = pattern.replace("\\", "/").endswith("/")
    norm = _normalize_rel(pattern).lstrip("/")
    if not norm:
        return ["Edit(./**)"]
    if trailing:
        return [f"Edit(./{norm}/**)"]
    if any(ch in norm for ch in "*?["):
        return [f"Edit(./{norm})"]
    return [f"Edit(./{norm})", f"Edit(./{norm}/**)"]  # a literal path also covers everything below it


def build_profile(root: Path) -> dict[str, Any]:
    """The `settings` object for `.claude/settings.json`. Every deny path comes from the policy at HEAD."""
    script = lcb_script()
    if script.is_relative_to(root):
        raise _refuse(
            f"The running lcb.py ({script}) is inside the repository {root}. Commands excluded from the sandbox "
            "would run a script the agent can edit. Next: install lcb outside the repository (for example the "
            "Claude Code plugin) and run sandbox-profile with that copy.",
            "lcb_inside_repo",
            lcb=str(script),
            repo_root=str(root),
        )
    if not _SAFE_PATH_RE.match(str(script)) or ".." in script.parts:
        raise _refuse(
            f"The path of the running lcb.py ({script}) has characters that need shell quoting or act as "
            "wildcards in excludedCommands. Next: install lcb under a path of letters, digits and `._-/`.",
            "unsafe_lcb_path",
            lcb=str(script),
        )
    policy = read_policy_at(root, "HEAD")
    if policy is None:
        raise _refuse(
            f"No {POLICY_PATH} is committed at HEAD, so there is nothing to deny. Next: a human commits a "
            f"{POLICY_PATH} in a reviewed commit, then run sandbox-profile again.",
            "missing_policy",
        )
    deny: list[str] = []
    for pattern in [*policy["protected_paths"], *policy["locked_tests"]]:
        deny.extend(_policy_rules(pattern))
    deny.extend([f"Edit(./{POLICY_PATH})", f"Edit(./{SCOPE_REL})", _edit_tree_rule(root, git_state_dir(root))])
    # lcb's own code: the excluded commands run it outside the sandbox, so the agent must not edit it.
    deny.append(_edit_tree_rule(root, script.parent))
    prefix = lcb_prefix()
    return {
        "sandbox": {
            "enabled": True,
            "allowUnsandboxedCommands": False,
            "failIfUnavailable": True,
            "excludedCommands": [f"{prefix} {sub} *" for sub in EXCLUDED_SUBCOMMANDS],
        },
        "permissions": {"deny": list(dict.fromkeys(deny))},
    }


def _handle_sandbox_profile(args: argparse.Namespace) -> int:
    root = repo_root(args.repo)
    json_emit({"ok": True, "settings": build_profile(root)}, pretty=bool(getattr(args, "pretty", False)))
    return EXIT_OK


def register_subparsers(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "sandbox-profile",
        help="Print Claude Code sandbox settings that deny writes to the policy's protected and locked paths",
    )
    parser.add_argument("--harness", choices=["claude"], required=True, help="Harness to emit settings for")
    parser.set_defaults(func=_handle_sandbox_profile)
