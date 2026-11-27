"""LCB scope, verify, and guard subsystems (stub; implemented in Stage 2)."""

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
    lock_tests.add_argument("--paths", nargs="*", default=None, help="Additional locked test path globs")
    lock_tests.set_defaults(func=_make_not_implemented("scope lock-tests"))

    scope_show = scope_sub.add_parser("show", help="Display current .lcb/scope.json")
    scope_show.add_argument("--scope", default=".lcb/scope.json", help="Path to scope.json")
    scope_show.set_defaults(func=_make_not_implemented("scope show"))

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
    verify_parser.set_defaults(func=_make_not_implemented("verify"))

    guard_parser = subparsers.add_parser(
        "guard",
        help="Enforce scope, locked tests, non-test file cap, and fresh verification receipt",
    )
    guard_parser.add_argument("--scope", default=".lcb/scope.json", help="Path to scope.json")
    guard_parser.add_argument("--receipt", default=".lcb/verify_receipt.json", help="Path to verify_receipt.json")
    guard_parser.add_argument("--base-ref", default=None, help="Override base_ref for diff inspection")
    guard_parser.add_argument(
        "--mode",
        choices=["cli", "pre-commit", "pre-push", "ci", "hook-pretool", "hook-stop"],
        default="cli",
        help="Enforcement surface mode (default: cli)",
    )
    guard_parser.add_argument(
        "--no-require-verify",
        action="store_true",
        help="Skip fresh verification receipt check",
    )
    guard_parser.set_defaults(func=_make_not_implemented("guard"))
