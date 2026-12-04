"""Durable sequential runs. Each worktree has its own compare-and-swap journal and integration tip."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import uuid
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

from . import opencode
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    compute_tree_hash,
    crash_point,
    head_sha,
    json_emit,
    read_regular_file,
    repo_root,
    run_git,
)
from .guard import _evaluate_guard
from .policy import read_policy_at, require_verify_command
from .triage import read_active_scope

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
VERSION = "1.0"


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def _error(code: str, message: str) -> LcbError:
    return LcbError(message, EXIT_POLICY_FAIL, code=code)


def _plan(path: Path) -> dict:
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as exc:
        raise LcbError(f"Cannot read run plan: {exc}", EXIT_CLI_ERROR, code="invalid_run_plan") from exc

    return _validate_plan(plan)


def _validate_plan(plan):
    def invalid(message: str):
        return LcbError(message, EXIT_CLI_ERROR, code="invalid_run_plan")

    if not isinstance(plan, dict) or plan.keys() - {"goal", "mode", "tasks", "budget", "opencode"}:
        raise invalid("Expected an object with goal, mode, tasks and optional budget.")
    if plan.get("mode") not in ("build", "review") or not isinstance(plan.get("goal"), str) or not plan["goal"].strip():
        raise invalid("Supply a goal and mode build or review.")
    if "opencode" in plan:
        host = plan["opencode"]
        if (
            not isinstance(host, dict)
            or host.keys() - {"packet_only", "packet_variant"} != {"server", "max_attempts"}
            or ("packet_only" in host and (plan["mode"] != "review" or type(host["packet_only"]) is not bool))
            or (
                "packet_variant" in host
                and (
                    host.get("packet_only") is not True
                    or not isinstance(host["packet_variant"], str)
                    or not 1 <= len(host["packet_variant"].strip()) <= 64
                )
            )
            or not opencode.valid_server(host["server"])
            or type(host["max_attempts"]) is not int
            or not 1 <= host["max_attempts"] <= 20
        ):
            raise invalid("OpenCode runs require a loopback HTTP server and max_attempts from 1 to 20 per task.")
    tasks = plan.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise invalid("Supply at least one task.")
    fields = {"id", "depends_on", "verify"}
    if "opencode" in plan:
        fields.add("prompt")
    dependencies = {}
    for task in tasks:
        if not isinstance(task, dict) or task.keys() - fields:
            raise invalid(f"Each task accepts {sorted(fields)}.")
        name = task.get("id")
        if not isinstance(name, str) or not ID.fullmatch(name) or name in dependencies:
            raise invalid("Task IDs must be unique identifiers of at most 64 characters.")
        if "opencode" in plan and (not isinstance(task.get("prompt"), str) or not task["prompt"].strip()):
            raise invalid(f"Supply an OpenCode prompt for {name}.")
        deps = task.setdefault("depends_on", [])
        if not isinstance(deps, list) or not all(isinstance(dep, str) for dep in deps) or len(set(deps)) != len(deps):
            raise invalid(f"Invalid dependencies for {name}.")
        cmd = task.get("verify")
        if (
            not isinstance(cmd, list)
            or not cmd
            or not all(isinstance(arg, str) and "\0" not in arg for arg in cmd)
            or not cmd[0]
        ):
            raise invalid(f"Supply nonempty verification argv for {name}.")
        dependencies[name] = deps
    if any(dep not in dependencies for deps in dependencies.values() for dep in deps):
        raise invalid("Task depends on an unknown ID.")
    try:
        TopologicalSorter(dependencies).prepare()
    except CycleError as exc:
        raise invalid("Task dependencies contain a cycle.") from exc
    budget = plan.setdefault("budget", len(tasks))
    if type(budget) is not int or budget < 0:
        raise invalid("Budget must be a nonnegative number of task claims.")
    return plan


def _ref(root: Path, name: str) -> str | None:
    result = run_git(root, ["rev-parse", "--verify", "--quiet", name])
    if result.returncode == 1:
        return None
    if result.returncode:
        raise _error("run_ref_error", f"Cannot read {name}: {result.stderr.strip()}")
    return result.stdout.strip()


def _branch(root: Path) -> str | None:
    result = run_git(root, ["symbolic-ref", "--quiet", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


def _save(root, ref, old, state, branch, observed_head):
    # One published ref. Its commit contains the journal and keeps the integrated
    # source commit reachable as its first parent. A killed writer can leave loose
    # objects, but cannot publish either half of the transition independently.
    blob = run_git(root, ["hash-object", "-w", "--stdin"], stdin=_encoded(state), check=True).stdout.strip()
    tree = run_git(root, ["mktree"], stdin=f"100644 blob {blob}\tstate.json\n", check=True).stdout.strip()
    parents = []
    candidate = (state["claim"] or {}).get("candidate", {}).get("revision")
    for sha in (state["integrated_sha"], old, candidate):
        if sha is not None:
            parents.extend(["-p", sha])
    identity = {
        "GIT_AUTHOR_NAME": "LCB",
        "GIT_AUTHOR_EMAIL": "lcb@localhost",
        "GIT_COMMITTER_NAME": "LCB",
        "GIT_COMMITTER_EMAIL": "lcb@localhost",
    }
    journal = run_git(
        root, ["commit-tree", "--no-gpg-sign", tree, *parents, "-m", "LCB run checkpoint"], env=identity, check=True
    ).stdout.strip()
    zero = "0" * len(journal)
    commands = f"verify {branch or 'HEAD'} {observed_head or zero}\nupdate {ref} {journal} {old or zero}\n"
    crash_point("run-before-publish")
    result = run_git(root, ["update-ref", "--stdin"], stdin=commands)
    if result.returncode:
        raise _error("run_changed", f"Run or Git ref changed. Read status and retry. {result.stderr.strip()}")
    crash_point("run-after-publish")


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


def _next(root, state, head, branch, tree):
    """Describe one permissible transition, without changing the journal or the working tree."""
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
    if not hosted_build and claim and plan["mode"] == "build" and head == tip:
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
    if "opencode" in plan:
        last = attempts[-1] if attempts else {}
        if last.get("status") in ("rejected", "needs_input", "blocked"):
            return {"action": "stop", "reason": last["reason"], "task": task["id"]}
        if not last or last["status"] == "failed":
            if len(attempts) >= plan["opencode"]["max_attempts"]:
                return {"action": "stop", "reason": "host_budget_exhausted", "task": task["id"]}
            return {"action": "prepare", "task": task["id"]}
        if last["status"] == "pending":
            return {"action": "dispatch", "task": task["id"]}
        if hosted_build:
            return {"action": "land" if claim.get("candidate") else "check_candidate", "task": task["id"]}
    receipt, digest = _receipt(root)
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


def _status(step: dict, state: dict) -> str:
    """The roadmap's run status, derived from the next step and the state each time; never stored."""
    if step["action"] == "done":
        return "accepted"
    if step["action"] != "stop":
        return "running"
    if step["reason"] not in ("budget_exhausted", "host_budget_exhausted", "reply_rejected"):
        return "waiting_for_input"
    return "partial" if state["completed"] else "failed"


def transition(args: argparse.Namespace, *, plan_data=None):
    root = repo_root(args.repo)
    if not ID.fullmatch(args.id):
        raise LcbError("Invalid run ID.", EXIT_CLI_ERROR, code="invalid_run_id")
    if args.operation == "resume" and args.worker is not None and not args.worker.strip():
        raise LcbError("Worker name is empty.", EXIT_CLI_ERROR, code="invalid_worker")
    ref = f"refs/worktree/lcb-runs/{args.id}"
    old = _ref(root, ref)
    branch = _branch(root)
    head = head_sha(root)
    event = "unchanged"
    if args.operation == "start":
        if old:
            raise _error("run_exists", "This run already exists. Resume it or use a new --id.")
        if not branch or not branch.startswith("refs/heads/"):
            raise _error("run_requires_branch", "Start a run on a local branch.")
        plan = _plan(args.plan) if plan_data is None else _validate_plan(plan_data)
        if head is None and plan["mode"] == "review":
            raise _error("missing_snapshot", "Review needs a committed snapshot.")
        policy = read_policy_at(root, head or "HEAD")
        for task in plan["tasks"]:
            require_verify_command(task["verify"], policy, head or "HEAD")
        state = {
            "schema_version": VERSION,
            "run_id": args.id,
            "branch": branch,
            "base_sha": head,
            "integrated_sha": head,
            "plan": plan,
            "plan_version": _digest(plan),
            "policy_version": _digest(policy) if policy is not None else None,
            "remaining_budget": plan["budget"],
            "claim": None,
            "completed": {},
            "stop_reason": None,
        }
        if plan["mode"] == "build" and "opencode" in plan:
            from .build import baseline

            state["baseline_evidence"] = baseline(root, head, plan)
        event = "started"
    else:
        if old is None:
            raise LcbError("No run with this ID in this worktree.", EXIT_CLI_ERROR, code="run_not_found")
        state = json.loads(run_git(root, ["show", f"{old}:state.json"], check=True).stdout)
        if state.get("schema_version") != VERSION:
            raise _error("unsupported_run_version", "Unsupported run state version.")
    tree = compute_tree_hash(root)
    step = _next(root, state, head, branch, tree)
    if args.operation == "resume":
        claim = state["claim"]
        token = args.token
        if token and any(wave["token"] == token for wave in state["completed"].values()):
            event = "already_integrated"
        elif token and (not claim or claim["token"] != token):
            raise _error("unknown_claim", "The token does not identify the active or a completed wave.")
        elif step["action"] == "claim" and args.worker:
            if "opencode" in state["plan"] and args.worker != opencode.WORKER:
                raise _error("wrong_worker", "Use run drive for an OpenCode review.")
            state["claim"] = {
                "task": step["task"],
                "worker": args.worker,
                "token": uuid.uuid4().hex,
                "prior_receipt": _receipt(root)[1],
            }
            state["remaining_budget"] -= 1
            event = "claimed"
        elif step["action"] == "integrate":
            state["completed"][step["task"]] = {
                "commit": head,
                "tree_hash": step["tree_hash"],
                "receipt_sha256": step["receipt_sha256"],
                "verification": step["verification"],
                "worker": claim["worker"],
                "token": claim["token"],
            }
            if "attempts" in claim:
                state["completed"][step["task"]]["attempts"] = claim["attempts"]
            state["integrated_sha"] = head
            state["claim"] = None
            event = "integrated"
        elif claim and args.worker and args.worker != claim["worker"] and step["action"] in ("commit", "verify"):
            step = {"action": "wait", "worker": claim["worker"], "task": claim["task"]}
        if event in ("claimed", "integrated"):
            step = _next(root, state, head, branch, tree)

    reason = step.get("reason")
    if args.operation != "status" and (event in ("started", "claimed", "integrated") or state["stop_reason"] != reason):
        state["stop_reason"] = reason
        _save(root, ref, old, state, branch, head)
    return {
        "ok": step["action"] != "stop",
        "status": _status(step, state),
        "reason": reason,
        "event": event,
        "next": step,
        "run": state,
        "stale_evidence": [
            name for name, proof in state["completed"].items() if proof["commit"] != head or proof["tree_hash"] != tree
        ],
        "journal_ref": ref,
        "integration_revision": ref + "^1" if state["integrated_sha"] else None,
    }


def _handle(args: argparse.Namespace) -> int:
    result = transition(args)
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
    driver.set_defaults(func=drive)
    for parser in (start, status, resume):
        parser.add_argument("--id", default="default", help="Run identifier within this worktree")
        parser.set_defaults(func=_handle)
