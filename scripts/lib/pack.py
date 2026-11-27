"""LCB validate and pack subsystems (stub; implemented in Stage 2)."""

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
    """Register `validate` and `pack` subcommand parsers."""
    validate_p = subparsers.add_parser(
        "validate",
        help="Validate plugin manifest, skills, relative links, stdlib-only imports, and adapter parity",
    )
    validate_p.add_argument("--strict", action="store_true", help="Enable strict validation checks")
    validate_p.set_defaults(func=_make_not_implemented("validate"))

    pack_p = subparsers.add_parser(
        "pack",
        help="Build deterministic Tier 0/1/2 distribution bundle and verify skill hashes",
    )
    pack_p.add_argument(
        "--target",
        choices=["bare", "antigravity", "gemini", "opencode", "claude", "codex", "all"],
        default="bare",
        help="Target host packaging profile (default: bare)",
    )
    pack_p.add_argument("--output", required=True, help="New output directory or archive path")
    pack_p.add_argument(
        "--format",
        choices=["dir", "zip", "tar.gz"],
        default="dir",
        help="Bundle output format (default: dir)",
    )
    pack_p.add_argument(
        "--allow-unverified",
        action="store_true",
        help="Allow packaging unverified host targets (marks manifest unverified)",
    )
    pack_p.set_defaults(func=_make_not_implemented("pack"))
