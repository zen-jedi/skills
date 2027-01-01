"""Observe the worktree and compute the next journal step without committing a transition."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from .git_ops import EXIT_POLICY_FAIL, LcbError, run_git, trusted_ref
from .policy import read_policy_at
from .triage import read_active_scope


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def _error(code: str, message: str) -> LcbError:
    return LcbError(message, EXIT_POLICY_FAIL, code=code)


def _ref(root: Path, name: str) -> str | None:
    return trusted_ref(root, name)


def _branch(root: Path) -> str | None:
    result = run_git(root, ["symbolic-ref", "--quiet", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


def _commit_matches(root: Path, head: str, parent: str | None, token: str) -> bool:
    fmt = "%P%n%(trailers:key=LCB-Wave,valueonly,unfold)"
    message = run_git(root, ["show", "-s", f"--format={fmt}", head], check=True).stdout
    return message.rstrip("\n").split("\n") == [parent or "", token]


def _next(root, state, head, branch, tree):
    """Describe one permissible transition, without changing the journal or the working tree."""
    tip = state["integrated_sha"]
    if branch != state["branch"]:
        return {"action": "stop", "reason": "branch_changed"}
    if head is None:
        return {"action": "stop", "reason": "head_diverged"}
    policy = read_policy_at(root, head)
    if (_digest(policy) if policy is not None else None) != state["policy_version"]:
        return {"action": "stop", "reason": "policy_changed"}
    scope = read_active_scope(root)
    if scope is None and os.environ.get("LCB_REQUIRE_SCOPE") == "1":
        return {"action": "stop", "reason": "missing_scope"}
    if scope is not None:
        stopped = not scope or scope.get("lane") == "stop_for_human"
        return {"action": "stop", "reason": "stop_for_human" if stopped else "destination_scoped"}

    claim = state["claim"]
    plan = state["plan"]
    if head != tip:
        if head != (claim or {}).get("candidate", {}).get("revision"):
            return {"action": "stop", "reason": "unapproved_delivery"}
        if not _commit_matches(root, head, tip, claim["token"]):
            return {"action": "stop", "reason": "head_diverged"}

    # A working overlay is no proof of a committed result.
    committed_tree = run_git(root, ["rev-parse", f"{head}^{{tree}}"], check=True).stdout.strip()
    paths = ["--", ".", ":(top,literal,exclude).lcb"]
    if tree != committed_tree and run_git(root, ["diff", "--quiet", committed_tree, tree, *paths]).returncode:
        return {"action": "stop", "reason": "working_tree_changed"}
    staged = run_git(root, ["diff", "--cached", "--quiet", committed_tree, *paths])
    if staged.returncode != 0:
        return {"action": "stop", "reason": "index_changed" if staged.returncode == 1 else "index_unreadable"}
    if claim is None:
        completed = state["completed"]
        if len(completed) == len(plan["tasks"]):
            return {"action": "done"}
        if state["remaining_budget"] == 0:
            return {"action": "stop", "reason": "budget_exhausted"}
        task = next(
            task
            for task in plan["tasks"]
            if task["id"] not in completed and all(dep in completed for dep in task["depends_on"])
        )
        return {"action": "claim", "task": task["id"]}

    task = claim["task"]
    attempts = claim.get("attempts", [])
    last = attempts[-1] if attempts else {}
    if last.get("status") in ("needs_input", "blocked"):
        return {"action": "stop", "reason": last["reason"], "task": task}
    if not last or last["status"] == "failed":
        if len(attempts) >= plan["opencode"]["max_attempts"]:
            return {"action": "stop", "reason": "host_budget_exhausted", "task": task}
        return {"action": "prepare", "task": task}
    if last["status"] == "pending":
        return {"action": "dispatch", "task": task}
    return {"action": "land" if claim.get("candidate") else "check_candidate", "task": task}
