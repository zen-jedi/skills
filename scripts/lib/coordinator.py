"""Drive the existing run state machine through OpenCode, with one durable outbox per claim."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

from . import build, driver_adapters, opencode, run, verify_budget
from .git_ops import EXIT_CLI_ERROR, EXIT_OK, EXIT_STOP_FOR_HUMAN, LcbError, crash_point, git_dirs, json_emit, repo_root


def _verify_reply(root, run_id, task, attempt, lock_fd, verify_timeout):
    """Its receipt when the reply passes, else None with the attempt updated. The normal verifier enforces the
    pinned policy and binds stdin to its receipt; the drive integrates on this receipt, never on the file. The
    verifier runs under `verify_timeout` (TD-28): this coordinator holds the lock, so the verifier gets its own
    positive finite budget and its process group is stopped and reaped at the deadline; a timeout blocks the
    attempt as `verification_timeout` instead of an ordinary bad reply."""
    code, out, _err, hit = verify_budget.run_bounded(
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
        verify_timeout,
        cwd=root,
        input_bytes=attempt["text"].encode("utf-8"),
        pass_fds=(lock_fd,),  # Keep other drivers out if this coordinator dies before the receipt is written.
    )
    if hit:
        attempt.update(status="blocked", reason="verification_timeout",
                       verification=verify_budget.timeout_receipt(task["verify"], out, verify_timeout))
        return None
    if code is None or code < 0:
        raise LcbError(
            f"Verifier interrupted. Repeat `run drive --id {run_id}` to recover its receipt or recheck the saved "
            "reply.",
            EXIT_STOP_FOR_HUMAN,
            code="verifier_interrupted",
        )
    try:
        verification = json.loads(out)
    except (ValueError, RecursionError):
        verification = None
    if not isinstance(verification, dict):
        attempt.update(status="blocked", reason="verification_blocked")
        return None
    if code == 0 and verification.get("passed") is True:
        return {key: value for key, value in verification.items() if key not in ("ok", "receipt_path")}
    if verification.get("passed") is False and verification.get("tree_mutated") is False:
        attempt.update(status="rejected", reason="reply_rejected", verification=verification)
    else:
        attempt.update(
            status="blocked", reason=verification.get("code", "verification_blocked"), verification=verification
        )
    return None


def _verify_wave(root, run_id, task, attempt, head, lock_fd, verify_timeout):
    """Its receipt when a driven wave's committed tree passes `verify`, else None with the attempt updated. This
    only decides whether to try: the wave integrates on `run resume`'s own host verification. The failure identity
    binds the reason, exit code, test count, code and the committed tree (P11.U6 stall rule). The verifier runs
    under `verify_timeout` (TD-28): a timeout blocks the attempt as `verification_timeout` with no failure
    identity (the tree was never judged)."""
    code, out, _err, hit = verify_budget.run_bounded(
        [sys.executable, str(Path(__file__).resolve().parents[1] / "lcb.py"), "--repo", str(root), "verify", "--",
         *task["verify"]],
        verify_timeout,
        cwd=root,
        input_bytes=None,
        pass_fds=(lock_fd,),
    )
    if hit:
        attempt.update(status="blocked", reason="verification_timeout",
                       verification=verify_budget.timeout_receipt(task["verify"], out, verify_timeout))
        return None
    if code is None or code < 0:
        raise LcbError(f"Verifier interrupted. Repeat `run drive --id {run_id}` to verify the wave again.",
                       EXIT_STOP_FOR_HUMAN, code="verifier_interrupted")
    try:
        verification = json.loads(out)
    except (ValueError, RecursionError):
        verification = None
    if not isinstance(verification, dict):
        attempt.update(status="blocked", reason="verification_blocked")
        return None
    if code == 0 and verification.get("passed") is True:
        return {key: value for key, value in verification.items() if key not in ("ok", "receipt_path")}
    tree = run.run_git(root, ["rev-parse", f"{head}^{{tree}}"], check=True).stdout.strip()
    summary = {key: verification.get(key) for key in ("exit_code", "tests_executed", "passed", "code")}
    attempt.update(status="failed", reason="verification_failed", verification=summary,
                   error_hash=driver_adapters.verification_hash(tree, summary))
    return None


def _check_candidate(root, state, task_id):
    """`build.check_candidate`, refusing a candidate that changes the task's `readonly_paths` before its public test
    runs, and giving a failed candidate its failure identity (reason, tree or reply, stable outcome)."""
    attempt = state["claim"]["attempts"][-1]
    try:
        # The candidate commit `check_candidate` builds from this reply: the same tree, the same changed paths.
        revision = build._revision(root, state, task_id, attempt["text"])
    except ValueError:
        revision = None  # no source delivery: `check_candidate` records `invalid_source_reply`
    if revision is not None:
        run.require_readonly_untouched(root, state, revision)
    build.check_candidate(root, state, task_id)
    if attempt["status"] == "failed" and not attempt.get("error_hash"):
        tree = run.run_git(root, ["rev-parse", f"{revision}^{{tree}}"], check=True).stdout.strip() if revision else None
        attempt["error_hash"] = driver_adapters.candidate_hash(attempt, tree)


def _driver_prompt(state, task, attempts):
    claim = state["claim"]
    parts = [
        f"Goal: {state['plan']['goal']}",
        f"Task {task['id']}: {task['prompt']}",
        f"Commit your change on the current branch as one commit whose parent is {state['integrated_sha']} "
        f"and whose message ends with the trailer `LCB-Wave: {claim['token']}`; amend it on a retry. "
        f"Verification: {json.dumps(task['verify'])}.",
    ]
    if task.get("readonly_paths"):
        parts.append("Do not change these paths: " + ", ".join(task["readonly_paths"]))
    last = attempts[-1] if attempts else {}
    if last.get("reason") == "empty_diff":
        parts.append("The previous attempt made no commit.")
    elif last.get("verification"):
        parts.append("The previous attempt failed: " + json.dumps(last["verification"]))
    return "\n\n".join(parts)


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
    verify_timeout = args.verify_seconds
    status_args = argparse.Namespace(repo=root, id=args.id, operation="status")
    # `driven` marks the coordinator's own claim: a driver plan refuses every other claim (`wrong_worker`).
    resume_args = argparse.Namespace(repo=root, id=args.id, operation="resume", worker=opencode.WORKER, token=None,
                                     driven=True, verify_seconds=verify_timeout)
    deadline = time.monotonic() + args.wait_seconds
    while True:
        # All writes below use the ref observed BEFORE the status read for compare-and-swap.
        ref = f"refs/worktree/lcb-runs/{args.id}"
        old = run._ref(root, ref)
        observed = run.head_sha(root)  # a driven worker moves the branch: saves check it did not move again
        result = run.transition(status_args)
        state = result["run"]
        plan = state["plan"]
        if "opencode" not in plan and "driver" not in plan:
            raise LcbError("The run plan has no OpenCode host or driver.", EXIT_CLI_ERROR, code="no_opencode_host")
        driven = "driver" in plan
        resume_args.worker = driver_adapters.worker_name(plan)
        step = result["next"]
        action = step["action"]
        result["remaining_tasks"] = [t["id"] for t in plan["tasks"] if t["id"] not in state["completed"]]
        if action in ("done", "stop"):
            return result
        if not driven:
            observed = state["integrated_sha"]
        elif action in ("claim", "prepare", "dispatch"):
            driver_adapters.resolve_command(plan)  # `driver_unavailable` before a claim, not after it
        # The budget bounds only the wait for OpenCode: local steps always run, so an expired call
        # still advances the run and stops at the next dispatch without contacting the host.
        if action == "dispatch" and time.monotonic() >= deadline:
            result.update(ok=False, reason="wait_timeout")
            state["claim"]["attempts"][-1]["last_wait"] = result["reason"]
            run._save(root, ref, old, state, state["branch"], observed)
            return result
        if action == "claim":
            resume_args.token = None
            run.transition(resume_args)
            continue
        task = next(t for t in plan["tasks"] if t["id"] == step["task"])
        attempts = state["claim"].setdefault("attempts", [])
        if action == "prepare" and driven:
            attempts.append(
                {
                    "status": "pending",
                    "session": "proc_" + uuid.uuid4().hex,
                    "message": "msg_" + uuid.uuid4().hex,
                    "prompt": _driver_prompt(state, task, attempts),
                }
            )
        elif action == "dispatch" and driven:
            attempt = attempts[-1]
            worker = driver_adapters.for_plan(plan)
            try:
                worker.start(root, attempt, {"LCB_RUN_ID": args.id, "LCB_WAVE_TASK": task["id"],
                                             "LCB_WAVE_TOKEN": state["claim"]["token"],
                                             "LCB_WAVE_BASE": state["integrated_sha"] or ""})
                outcome, data = worker.poll(deadline)
            finally:
                worker.cancel()  # no worker process outlives this call, whatever happened
            observed = run.head_sha(root)
            if outcome == "pending":
                attempt["last_wait"] = data["reason"]
                result.update(ok=False, reason=data["reason"])
                run._save(root, ref, old, state, state["branch"], observed)
                return result
            attempt.update(status=outcome, **data)
        elif action == "commit" and driven:
            # The worker answered without committing a wave: an empty diff, one failure identity per base tree.
            tip = state["integrated_sha"]
            tree = run.run_git(root, ["rev-parse", f"{tip}^{{tree}}"], check=True).stdout.strip() if tip else None
            attempts[-1].update(status="failed", reason="empty_diff", error_hash=driver_adapters.empty_diff_hash(tree))
        elif action in ("verify", "integrate") and driven:
            run.require_readonly_untouched(root, state, observed)  # before any verification
            receipt = _verify_wave(root, args.id, task, attempts[-1], observed, lock_fd, verify_timeout)
            if receipt is not None:
                resume_args.token = state["claim"]["token"]
                # Integration only through `run resume --token`: its own host verification and journal write.
                if run.transition(resume_args)["next"]["action"] == "verify":
                    # HEAD or tree moved meanwhile: the mismatch helper says the command passed
                    raise run._host_verification_mismatch(task["id"], receipt, root)
                crash_point("opencode-after-integration")
                continue
        elif action == "prepare":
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
                worker = driver_adapters.for_plan(plan)
                worker.start(root, dispatch)
                outcome, data = worker.poll(deadline)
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
            _check_candidate(root, state, task["id"])
        elif action == "land":
            run.require_readonly_untouched(root, state, state["claim"]["candidate"]["revision"])  # checked again
            build.land(root, state)
            run._save(root, ref, old, state, state["branch"], state["integrated_sha"])
            crash_point("opencode-after-integration")
            continue
        elif action in ("verify", "integrate"):
            # `integrate` here means only that the receipt file says pass: verify again, then integrate on that.
            receipt = _verify_reply(root, args.id, task, attempts[-1], lock_fd, verify_timeout)
            if receipt is not None:
                resume_args.token = state["claim"]["token"]
                if run.transition(resume_args, host_receipt=receipt)["next"]["action"] == "verify":
                    # HEAD or tree moved meanwhile: the mismatch helper says the command passed
                    raise run._host_verification_mismatch(task["id"], receipt, root)
                crash_point("opencode-after-integration")
                continue
        else:
            raise run._error("unexpected_host_step", f"Cannot drive {action}.")
        last = attempts[-1]
        if last["status"] in ("rejected", "needs_input", "blocked"):
            state["stop_reason"] = last["reason"]
        elif driver_adapters.stalled(attempts, plan.get("no_progress_rounds")):
            state["stop_reason"] = "no_progress"
        elif last["status"] == "failed" and len(attempts) >= driver_adapters.max_attempts(plan):
            state["stop_reason"] = "host_budget_exhausted"
        run._save(root, ref, old, state, state["branch"], observed)


def drive(args):
    import fcntl

    if not run.ID.fullmatch(args.id) or not 1 <= args.wait_seconds <= 86400:
        raise LcbError("Invalid run id or wait budget (1..86400 seconds).", EXIT_CLI_ERROR, code="invalid_drive")
    if not verify_budget.valid_budget(args.verify_seconds):
        raise LcbError("Invalid verification budget (a positive finite number of seconds).", EXIT_CLI_ERROR,
                       code="invalid_drive")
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
