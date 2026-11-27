"""LCB triage subsystem (stub; implemented in Stage 2)."""

from __future__ import annotations

import argparse
from typing import Any

from .git_ops import EXIT_INTERNAL, LcbError


def _handle_triage(args: argparse.Namespace) -> int:
    raise LcbError(
        "triage subcommand is not yet implemented",
        EXIT_INTERNAL,
        code="not_implemented",
        details={"subcommand": "triage", "repo": getattr(args, "repo", ".")},
    )


def register_subparsers(subparsers: Any) -> None:
    """Register the `triage` subcommand parser."""
    parser = subparsers.add_parser(
        "triage",
        help="Assess git churn, temporal coupling, package boundaries, stop-criteria, and write .lcb/scope.json",
    )
    parser.add_argument("--targets", nargs="+", required=True, help="Target file or directory paths")
    parser.add_argument("--base-ref", default="HEAD", help="Git base ref (default: HEAD)")
    parser.add_argument("--since-commits", type=int, default=500, help="Commit window for churn/coupling")
    parser.add_argument("--coupling-min-cochanges", type=int, default=3, help="Minimum co-change count")
    parser.add_argument("--coupling-min-ratio", type=float, default=0.35, help="Minimum co-change ratio")
    parser.add_argument("--max-nontest-files", type=int, default=10, help="Maximum non-test files per wave")
    parser.add_argument("--verification-cmd", default=None, help="Verification command oracle")
    parser.add_argument("--allowed-paths", nargs="*", default=None, help="Explicit allowed path globs")
    parser.add_argument("--locked-tests", nargs="*", default=None, help="Characterization/repro test globs to lock")
    parser.add_argument("--states-count", type=int, default=None, help="Explicit coupled state/branch variable count")
    parser.add_argument("--intent", choices=["fix", "tidy", "mixed"], default=None, help="Change intent")
    parser.add_argument("--allow-public-api", action="store_true", help="Permit public API / migration seam changes")
    parser.add_argument("--pre-pmf", action="store_true", help="Trigger pre-PMF hard stop")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate triage without writing .lcb/scope.json")
    parser.set_defaults(func=_handle_triage)
