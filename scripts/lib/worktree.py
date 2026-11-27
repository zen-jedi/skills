"""LCB worktree subsystem (stub; implemented in Stage 2)."""

from __future__ import annotations

import argparse
from typing import Any

from .git_ops import EXIT_INTERNAL, LcbError


def _make_not_implemented(subcommand: str):
    def _handler(args: argparse.Namespace) -> int:
        raise LcbError(
            f"{subcommand} subcommand is not yet implemented",
            EXIT_INTERNAL,
            code="not_implemented",
            details={"subcommand": subcommand, "repo": getattr(args, "repo", ".")},
        )

    return _handler


def register_subparsers(subparsers: Any) -> None:
    """Register the `worktree` subcommand parser and its nested actions."""
    parser = subparsers.add_parser(
        "worktree",
        help="Safely create, inspect, verify landing readiness, and remove git worktrees",
    )
    wt_sub = parser.add_subparsers(dest="worktree_command", metavar="<action>")

    create_p = wt_sub.add_parser("create", help="Create an isolated git worktree on branch lcb/<slug>")
    create_p.add_argument("name", nargs="?", default=None, help="Worktree slug name")
    create_p.add_argument("--name", dest="name_opt", default=None, help="Worktree slug name (flag alias)")
    create_p.add_argument("--base", default="HEAD", help="Base ref for new branch (default: HEAD)")
    create_p.add_argument("--path", default=None, help="Explicit directory path for the worktree")
    create_p.set_defaults(func=_make_not_implemented("worktree create"))

    status_p = wt_sub.add_parser("status", help="Inspect worktree branch, dirty count, and ahead/behind state")
    status_p.add_argument("--path", default=None, help="Worktree path (defaults to all or --repo)")
    status_p.set_defaults(func=_make_not_implemented("worktree status"))

    land_p = wt_sub.add_parser("land-check", help="Check whether a worktree is clean and merged before cleanup")
    land_p.add_argument("--path", required=True, help="Worktree path to verify")
    land_p.add_argument("--into", default="HEAD", help="Target branch/ref worktree commits must be merged into")
    land_p.set_defaults(func=_make_not_implemented("worktree land-check"))

    remove_p = wt_sub.add_parser("remove", help="Remove a worktree only after land-check passes (never --force)")
    remove_p.add_argument("--path", required=True, help="Worktree path to remove")
    remove_p.add_argument("--into", default="HEAD", help="Target branch/ref worktree commits must be merged into")
    remove_p.set_defaults(func=_make_not_implemented("worktree remove"))
