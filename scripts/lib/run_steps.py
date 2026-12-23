"""Observe the worktree and compute the next journal step without committing a transition."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from . import driver_adapters
from .git_ops import EXIT_POLICY_FAIL, LcbError, read_regular_file, run_git, trusted_ref
from .guard import _evaluate_guard
from .policy import read_policy_at
from .triage import read_active_scope


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def receipt_digest(receipt: dict) -> str:
    """The digest of the receipt file `verify` writes for `receipt` (`json.dumps(receipt, indent=2)` and a newline)."""
    return hashlib.sha256((json.dumps(receipt, indent=2) + "\n").encode()).hexdigest()


def _error(code: str, message: str) -> LcbError:
    return LcbError(message, EXIT_POLICY_FAIL, code=code)


def _ref(root: Path, name: str) -> str | None:
    return trusted_ref(root, name)


def _branch(root: Path) -> str | None:
    result = run_git(root, ["symbolic-ref", "--quiet", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


def _receipt(root: Path):
    path = root / ".lcb" / "verify_receipt.json"
    if path.parent.is_symlink():
        return None, None
    try:
        raw = read_regular_file(path)
        receipt = json.loads(raw)
    except (OSError, ValueError):
        return None, None
    if not isinstance(receipt, dict):
        return None, None
    return receipt, hashlib.sha256(raw).hexdigest()


def _commit_matches(root: Path, head: str, parent: str | None, token: str) -> bool:
    fmt = "%P%n%(trailers:key=LCB-Wave,valueonly,unfold)"
    message = run_git(root, ["show", "-s", f"--format={fmt}", head], check=True).stdout
    return message.rstrip("\n").split("\n") == [parent or "", token]


def _next(root, state, head, branch, tree, receipt=None):
    """Describe one permissible transition, without changing the journal or the working tree.

    `receipt` is one lcb produced in this process (P8.U2); without it the worktree's receipt file is read, which
    is only a hint of when to try: it never integrates a wave by itself."""
    tip = state["integrated_sha"]
    if branch != state["branch"]:
        return {"action": "stop", "reason": "branch_changed"}
    if head is None and state["base_sha"] is not None:
        return {"action": "stop", "reason": "head_diverged"}
    policy = read_policy_at(root, head or "HEAD")
    if (_digest(policy) if policy is not None else None) != state["policy_version"]:
        return {"action": "stop", "reason": "policy_changed"}
    scope = read_active_scope(root)
    if scope is None and os.environ.get("LCB_REQUIRE_SCOPE") == "1":
        return {"action": "stop", "reason": "missing_scope"}
    if scope is not None and (not scope or scope.get("lane") == "stop_for_human"):
        return {"action": "stop", "reason": "stop_for_human"}

    claim = state["claim"]
    plan = state["plan"]
    hosted_build = plan["mode"] == "build" and "opencode" in plan
    if hosted_build and scope is not None:
        return {"action": "stop", "reason": "destination_scoped"}
    if head != tip:
        if hosted_build and head != (claim or {}).get("candidate", {}).get("revision"):
            return {"action": "stop", "reason": "unapproved_delivery"}
        if not (claim and head and plan["mode"] == "build" and _commit_matches(root, head, tip, claim["token"])):
            return {"action": "stop", "reason": "head_diverged"}
    driven = "driver" in plan
    if not hosted_build and not driven and claim and plan["mode"] == "build" and head == tip:
        return {"action": "commit", "task": claim["task"], "trailer": f"LCB-Wave: {claim['token']}"}

    # Never accept a receipt for a working overlay as proof of a committed result.
    committed_tree = (
        run_git(root, ["rev-parse", f"{head}^{{tree}}"], check=True).stdout.strip()
        if head
        else run_git(root, ["hash-object", "-t", "tree", "--stdin"], stdin="", check=True).stdout.strip()
    )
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

    task = next(task for task in plan["tasks"] if task["id"] == claim["task"])
    attempts = claim.get("attempts", [])
    if "opencode" in plan or driven:
        last = attempts[-1] if attempts else {}
        if driver_adapters.stalled(attempts, plan.get("no_progress_rounds")):
            return {"action": "stop", "reason": "no_progress", "task": task["id"],
                    "rounds": plan["no_progress_rounds"]}
        if last.get("status") in ("rejected", "needs_input", "blocked"):
            return {"action": "stop", "reason": last["reason"], "task": task["id"]}
        if not last or last["status"] == "failed":
            if len(attempts) >= driver_adapters.max_attempts(plan):
                return {"action": "stop", "reason": "host_budget_exhausted", "task": task["id"]}
            return {"action": "prepare", "task": task["id"]}
        if last["status"] == "pending":
            return {"action": "dispatch", "task": task["id"]}
        if hosted_build:
            return {"action": "land" if claim.get("candidate") else "check_candidate", "task": task["id"]}
        if driven and head == tip:
            return {"action": "commit", "task": claim["task"], "trailer": f"LCB-Wave: {claim['token']}"}
    receipt, digest = (receipt, receipt_digest(receipt)) if receipt is not None else _receipt(root)
    if (
        not receipt
        or (
            "opencode" in plan
            and receipt.get("stdin_sha256") != hashlib.sha256(attempts[-1]["text"].encode()).hexdigest()
        )
        or digest == claim["prior_receipt"]
        or receipt.get("head_sha") != head
        or receipt.get("tree_hash") != tree
        or receipt.get("pre_tree_hash") != tree
        or receipt.get("tree_mutated") is not False
        or receipt.get("cwd") != str(root)
        or receipt.get("passed") is not True
        or receipt.get("exit_code") != 0
        or receipt.get("cmd") != task["verify"]
    ):
        return {"action": "verify", "task": task["id"], "argv": task["verify"]}
    if scope is not None:
        result, code = _evaluate_guard(
            root,
            scope_rel_or_abs=".lcb/scope.json",
            receipt_rel_or_abs=".lcb/verify_receipt.json",
            base_ref_override=None,
            mode="cli",
            no_require_verify=False,
        )
        if code:
            return {"action": "stop", "reason": "guard_blocked", "violations": result["violations"]}
    return {
        "action": "integrate",
        "task": task["id"],
        "commit": head,
        "tree_hash": tree,
        "receipt_sha256": digest,
        "verification": {
            "cmd": task["verify"],
            "passed": True,
            "tests_executed": receipt.get("tests_executed"),
            "finished_at": receipt.get("finished_at"),
        },
    }
