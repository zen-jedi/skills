"""Drive the existing run state machine through OpenCode, with one durable outbox per claim."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

from . import build, opencode, run
from .git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_STOP_FOR_HUMAN, LcbError, crash_point, git_dirs, json_emit, repo_root


def _verify_reply(root, run_id, task, attempt, lock_fd):
    """Its receipt when the reply passes, else None with the attempt updated. The normal verifier enforces the
    pinned policy and binds stdin to its receipt; the drive integrates on this receipt, never on the file."""
    check = subprocess.run(
        [
            sys.executable,
            str(Path(__file__).resolve().parents[1] / "lcb.py"),
            "--repo",
            str(root),
            "verify",
            "--reply-stdin",
            "--",
            *task["verify"],
        ],
        input=attempt["text"].encode("utf-8"),
        capture_output=True,
        cwd=root,
        pass_fds=(lock_fd,),  # Keep other drivers out if this coordinator dies before the receipt is written.
    )
    if check.returncode < 0:
        raise LcbError(
            f"Verifier interrupted. Repeat `run drive --id {run_id}` to recover its receipt or recheck the saved "
            "reply.",
            EXIT_STOP_FOR_HUMAN,
            code="verifier_interrupted",
        )
    try:
        verification = json.loads(check.stdout.decode("utf-8"))
    except (ValueError, RecursionError):
        verification = None
    if not isinstance(verification, dict):
        attempt.update(status="blocked", reason="verification_blocked")
        return None
    if check.returncode == 0 and verification.get("passed") is True:
        return {key: value for key, value in verification.items() if key not in ("ok", "receipt_path")}
    if verification.get("passed") is False and verification.get("tree_mutated") is False:
        attempt.update(status="rejected", reason="reply_rejected", verification=verification)
    else:
        attempt.update(
            status="blocked", reason=verification.get("code", "verification_blocked"), verification=verification
        )
    return None


def _receive(server, root, attempt, deadline):
    host = opencode.OpenCode(server, deadline)
    last_error = "wait_timeout"
    ensured = False
    submitted = False
    while time.monotonic() < deadline:
        try:
            if not ensured:
                host.ensure(root, attempt)
                ensured = True
            observed, data = host.observe(attempt)
            if observed == "unsent" and not submitted:
                host.submit(attempt)
                submitted = True
                crash_point("opencode-after-submit")
            if observed == "answered":
                crash_point("opencode-before-record-reply")
                try:
                    response = json.loads(data["text"])
                except ValueError:
                    response = None
                if isinstance(response, dict) and response.get("status") == "needs_input" and response.get("question"):
                    return "needs_input", {**data, "reason": "owner_input_required"}
            if observed not in ("unsent", "running"):
                return observed, data
            last_error = "wait_timeout"
        except opencode.HostError as exc:
            if not exc.transient:
                raise
            last_error = str(exc)
        time.sleep(min(0.5, max(0, deadline - time.monotonic())))
    return "pending", {"reason": last_error}


def _drive(args, root, lock_fd):
    status_args = argparse.Namespace(repo=root, id=args.id, operation="status")
    resume_args = argparse.Namespace(repo=root, id=args.id, operation="resume", worker=opencode.WORKER, token=None)
    deadline = time.monotonic() + args.wait_seconds
    while True:
        # All writes below use the ref observed BEFORE the status read for compare-and-swap.
        ref = f"refs/worktree/lcb-runs/{args.id}"
        old = run._ref(root, ref)
        result = run.transition(status_args)
        state = result["run"]
        plan = state["plan"]
        if "opencode" not in plan:
            raise LcbError("The run plan has no OpenCode host.", EXIT_CLI_ERROR, code="no_opencode_host")
        step = result["next"]
        action = step["action"]
        result["remaining_tasks"] = [t["id"] for t in plan["tasks"] if t["id"] not in state["completed"]]
        if action in ("done", "stop"):
            return result
        # The budget bounds only the wait for OpenCode: local steps always run, so an expired call
        # still advances the run and stops at the next dispatch without contacting the host.
        if action == "dispatch" and time.monotonic() >= deadline:
            result.update(ok=False, reason="wait_timeout")
            state["claim"]["attempts"][-1]["last_wait"] = result["reason"]
            run._save(root, ref, old, state, state["branch"], state["integrated_sha"])
            return result
        if action == "claim":
            resume_args.token = None
            run.transition(resume_args)
            continue
        task = next(t for t in plan["tasks"] if t["id"] == step["task"])
        attempts = state["claim"].setdefault("attempts", [])
        if action == "prepare":
            message = (
                build.prompt(root, state, task, attempts)
                if plan["mode"] == "build"
                else f"Goal: {plan['goal']}\nReview SHA: {state['base_sha']}\nTask: {task['prompt']}"
            )
            attempts.append(
                {
                    "status": "pending",
                    "session": "ses_" + uuid.uuid4().hex,
                    "message": "msg_" + uuid.uuid4().hex,
                    "prompt": (
                        'If owner input is required, reply with {"status":"needs_input","question":"..."}.\n' + message
                    ),
                }
            )
        elif action == "dispatch":
            attempt = attempts[-1]
            try:
                host = plan["opencode"]
                dispatch = {
                    **attempt,
                    "packet_only": host.get("packet_only"),
                    "packet_variant": host.get("packet_variant"),
                }
                outcome, data = _receive(plan["opencode"]["server"], root, dispatch, deadline)
            except opencode.HostError as exc:
                outcome, data = "blocked", {"reason": str(exc)}
                if exc.error is not None:
                    data["error"] = exc.error
            if outcome == "pending":
                attempt["last_wait"] = data["reason"]
                result.update(ok=False, reason=data["reason"])
                run._save(root, ref, old, state, state["branch"], state["integrated_sha"])
                return result
            attempt.update(status=outcome, **data)
        elif action == "check_candidate":
            build.check_candidate(root, state, task["id"])
        elif action == "land":
            build.land(root, state)
            run._save(root, ref, old, state, state["branch"], state["integrated_sha"])
            crash_point("opencode-after-integration")
            continue
        elif action in ("verify", "integrate"):
            # `integrate` here means only that the receipt file says pass: verify again, then integrate on that.
            receipt = _verify_reply(root, args.id, task, attempts[-1], lock_fd)
            if receipt is not None:
                resume_args.token = state["claim"]["token"]
                if run.transition(resume_args, host_receipt=receipt)["next"]["action"] == "verify":
                    raise run._host_verification_failed(task["id"], receipt)  # HEAD or tree moved meanwhile
                crash_point("opencode-after-integration")
                continue
        else:
            raise run._error("unexpected_host_step", f"Cannot drive {action}.")
        last = attempts[-1]
        if last["status"] in ("rejected", "needs_input", "blocked"):
            state["stop_reason"] = last["reason"]
        elif last["status"] == "failed" and len(attempts) >= plan["opencode"]["max_attempts"]:
            state["stop_reason"] = "host_budget_exhausted"
        run._save(root, ref, old, state, state["branch"], state["integrated_sha"])


def drive(args):
    import fcntl

    if not run.ID.fullmatch(args.id) or not 1 <= args.wait_seconds <= 86400:
        raise LcbError("Invalid run id or wait budget (1..86400 seconds).", EXIT_CLI_ERROR, code="invalid_drive")
    root = repo_root(args.repo)
    # A worktree has one verification receipt. Serialize local drivers across run
    # IDs, including verification. A killed process automatically releases the lock.
    dirs = git_dirs(root)
    fd = os.open(dirs[1], os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise LcbError("Another coordinator is active.", EXIT_STOP_FOR_HUMAN, code="coordinator_busy") from exc
        try:
            result = _drive(args, root, fd)
        except run.JournalDenied as exc:  # a sandboxed drive: its journal writes belong to a host shell
            raise run.JournalDenied(exc.reason, run.drive_command(root, args.id), host_shell=True) from None
    finally:
        os.close(fd)
    json_emit(result, pretty=args.pretty)
    return EXIT_OK if result["ok"] else EXIT_STOP_FOR_HUMAN
