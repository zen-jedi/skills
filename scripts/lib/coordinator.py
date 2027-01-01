"""Drive a `project build` through OpenCode, with one durable outbox per claim."""

from __future__ import annotations

import argparse
import os
import time
import uuid

from . import build, opencode, run
from .git_ops import EXIT_OK, EXIT_STOP_FOR_HUMAN, LcbError, crash_point, git_dirs, json_emit, repo_root


def _receive(server, root, attempt, deadline):
    return opencode.receive(server, root, attempt, deadline, clock=time, crash_point=crash_point)


def _drive(args, root):
    plan = args.plan
    status_args = argparse.Namespace(repo=root, id=args.id, operation="status")
    claim_args = argparse.Namespace(repo=root, id=args.id, operation="claim")
    deadline = time.monotonic() + args.wait_seconds
    while True:
        # All writes below use the ref observed BEFORE the status read for compare-and-swap.
        ref = f"refs/worktree/lcb-runs/{args.id}"
        old = run._ref(root, ref)
        result = run.transition(status_args, plan)
        state = result["run"]
        step = result["next"]
        action = step["action"]
        result["remaining_tasks"] = [t["id"] for t in plan["tasks"] if t["id"] not in state["completed"]]
        if action in ("done", "stop"):
            return result
        observed = state["integrated_sha"]
        # The budget bounds only the wait for OpenCode: local steps always run, so an expired call
        # still advances the run and stops at the next dispatch without contacting the host.
        if action == "dispatch" and time.monotonic() >= deadline:
            result.update(ok=False, reason="wait_timeout")
            state["claim"]["attempts"][-1]["last_wait"] = result["reason"]
            run._save(root, ref, old, state, state["branch"], observed)
            return result
        if action == "claim":
            run.transition(claim_args, plan)
            continue
        task = next(t for t in plan["tasks"] if t["id"] == step["task"])
        attempts = state["claim"].setdefault("attempts", [])
        if action == "prepare":
            attempts.append(
                {
                    "status": "pending",
                    "session": "ses_" + uuid.uuid4().hex,
                    "message": "msg_" + uuid.uuid4().hex,
                    "prompt": (
                        'If owner input is required, reply with {"status":"needs_input","question":"..."}.\n'
                        + build.prompt(root, state, task, attempts)
                    ),
                }
            )
        elif action == "dispatch":
            attempt = attempts[-1]
            try:
                outcome, data = _receive(plan["opencode"]["server"], root, attempt, deadline)
            except opencode.HostError as exc:
                outcome, data = "blocked", {"reason": str(exc)}
                if exc.error is not None:
                    data["error"] = exc.error
            if outcome == "pending":
                attempt["last_wait"] = data["reason"]
                result.update(ok=False, reason=data["reason"])
                run._save(root, ref, old, state, state["branch"], observed)
                return result
            attempt.update(status=outcome, **data)
        elif action == "check_candidate":
            build.check_candidate(root, state, task["id"])
        elif action == "land":
            build.land(root, state)
            run._save(root, ref, old, state, state["branch"], state["integrated_sha"])
            crash_point("opencode-after-integration")
            continue
        else:
            raise run._error("unexpected_host_step", f"Cannot drive {action}.")
        last = attempts[-1]
        if last["status"] in ("needs_input", "blocked"):
            state["stop_reason"] = last["reason"]
        elif last["status"] == "failed" and len(attempts) >= plan["opencode"]["max_attempts"]:
            state["stop_reason"] = "host_budget_exhausted"
        run._save(root, ref, old, state, state["branch"], observed)


def drive(args):
    import fcntl

    root = repo_root(args.repo)
    # Serialize local coordinators across run IDs: they share this worktree. A killed process automatically
    # releases the lock.
    fd = os.open(git_dirs(root)[1], os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LcbError("Another coordinator is active.", EXIT_STOP_FOR_HUMAN, code="coordinator_busy") from exc
        result = _drive(args, root)
    finally:
        os.close(fd)
    json_emit(result, pretty=args.pretty)
    return EXIT_OK if result["ok"] else EXIT_STOP_FOR_HUMAN
