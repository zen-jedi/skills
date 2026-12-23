"""Register manual run commands and the coordinator at the CLI boundary."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any

from . import run, verify_budget
from .git_ops import EXIT_OK, EXIT_STOP_FOR_HUMAN, json_emit, repo_root


def _handle(args: argparse.Namespace) -> int:
    result = run.transition(args)
    if args.operation in ("status", "resume"):
        command = run.next_command(repo_root(args.repo), args.id, result["run"], result["next"],
                               getattr(args, "worker", None))
        if command:
            result["next_command"] = command
    json_emit(result, pretty=args.pretty)
    return EXIT_OK if result["ok"] else EXIT_STOP_FOR_HUMAN


def register_subparsers(subparsers: Any) -> None:
    commands = subparsers.add_parser("run", help="Track and resume verified waves in this worktree")
    actions = commands.add_subparsers(dest="operation", required=True)
    start = actions.add_parser("start", help="Create a durable run from a JSON task plan")
    start.add_argument("--plan", type=Path, required=True)
    status = actions.add_parser("status", help="Inspect live next step without claiming it")
    resume = actions.add_parser("resume", help="Reconcile committed work and verified evidence")
    resume.add_argument("--worker", help="Stable worker name; claims the next ready task if idle")
    resume.add_argument("--token", help="Idempotent delivery of a previously issued claim")
    from .coordinator import drive

    driver = actions.add_parser("drive", help="Run or recover journaled OpenCode review or build tasks")
    driver.add_argument("--id", default="default")
    driver.add_argument("--wait-seconds", type=int, default=120, help="Host wait budget per invocation")
    driver.add_argument("--verify-seconds", type=float, default=verify_budget.DEFAULT_VERIFY_SECONDS,
                        help="Positive finite budget in seconds for each verification this coordinator runs "
                             "itself; a verifier over it is stopped and the attempt blocks as "
                             f"verification_timeout (default {verify_budget.DEFAULT_VERIFY_SECONDS})")
    driver.set_defaults(func=drive)
    for parser in (start, status, resume):
        parser.add_argument("--id", default="default", help="Run identifier within this worktree")
        parser.set_defaults(func=_handle)
