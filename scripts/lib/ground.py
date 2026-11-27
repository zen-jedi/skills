"""LCB ground subsystem (stub; implemented in Stage 2)."""

from __future__ import annotations

import argparse
from typing import Any

from .git_ops import EXIT_INTERNAL, LcbError


def _handle_ground(args: argparse.Namespace) -> int:
    raise LcbError(
        "ground subcommand is not yet implemented",
        EXIT_INTERNAL,
        code="not_implemented",
        details={"subcommand": "ground", "repo": getattr(args, "repo", ".")},
    )


def register_subparsers(subparsers: Any) -> None:
    """Register the `ground` subcommand parser."""
    parser = subparsers.add_parser(
        "ground",
        help="Verify file/symbol citations, diff-scoped doc/contract drift, relative links, and optional tsc checks",
    )
    parser.add_argument(
        "--citations",
        "--targets",
        nargs="*",
        default=[],
        dest="citations",
        help="File, symbol, or line citations to verify (e.g. path.py:Symbol or path.ts:L1-L20)",
    )
    parser.add_argument(
        "--diff",
        nargs="?",
        const="HEAD",
        default=None,
        help="Check doc and contract drift for diff against ref or range (default: HEAD)",
    )
    parser.add_argument("--docs", nargs="*", default=None, help="Explicit doc paths or globs to check")
    parser.add_argument("--check-links", action="store_true", help="Verify relative Markdown links and heading anchors")

    tsc_group = parser.add_mutually_exclusive_group()
    tsc_group.add_argument("--tsc", dest="tsc", action="store_true", default=None, help="Enable native tsc --noEmit check")
    tsc_group.add_argument("--no-tsc", dest="tsc", action="store_false", help="Disable native tsc --noEmit check")

    parser.add_argument("--require-tsc", action="store_true", help="Fail with exit 5 if tsc is unavailable")
    parser.add_argument("--tsc-project", default=None, help="Explicit tsconfig.json path")
    parser.set_defaults(func=_handle_ground)
