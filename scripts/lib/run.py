"""The durable journal of `project build`. Each worktree has its own compare-and-swap ref and integration tip."""

from __future__ import annotations

import argparse
import json
import re
import uuid
from pathlib import Path

from . import opencode, schema_check
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_POLICY_FAIL,
    LcbError,
    compute_tree_hash,
    crash_point,
    head_sha,
    ref_write_denied,
    repo_root,
    run_git,
)
from .policy import read_policy_at, require_verify_command
from .run_steps import _branch, _digest, _encoded, _error, _next, _ref
from .sandbox import _SAFE_PATH_RE, lcb_prefix, lcb_script

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
VERSION = "1.0"


class JournalDenied(LcbError):
    """Writing the journal failed with EROFS or EACCES: the sandbox's deny (or a host directory lcb cannot write),
    not a lost compare-and-swap. `command` is the command to repeat outside the sandbox, when it is known."""

    def __init__(self, reason: str, command: str | None = None) -> None:
        where = "from a host shell, outside the sandbox"
        then = f"Run `{command}` {where}." if command else f"Run lcb's journal commands {where}."
        super().__init__(f"Cannot write the run journal here ({reason}). {then}", EXIT_POLICY_FAIL,
                         code="journal_denied")
        self.reason = reason


def command_prefix(root: Path) -> str | None:
    """`lcb_prefix(root)` when lcb's path and the repository's are safe to paste unquoted, else None.

    Only such paths can get a sandbox profile (`unsafe_lcb_path`, `unsafe_repo_path`), so a command built from any
    other prefix could never match `excludedCommands`, and copied into a shell it could split or run more."""
    for path in (Path(lcb_script()), Path(root)):
        if not _SAFE_PATH_RE.match(str(path)) or ".." in path.parts:
            return None
    return lcb_prefix(root)


class _Unreadable(ValueError):
    def __init__(self, problem: str, pointer: str = "", keyword: str | None = None,
                 code: str = "invalid_run_state") -> None:
        super().__init__(problem)
        self.code = code
        self.pointer = pointer
        self.keyword = keyword

    def write_details(self) -> dict:
        return {"reader_code": self.code, "pointer": self.pointer, "keyword": self.keyword}


def _run_schema() -> dict:
    path = Path(__file__).resolve().parents[2] / "schemas" / "run.schema.json"
    try:
        return schema_check.read_schema(path)
    except schema_check.SchemaError as exc:
        raise LcbError(f"lcb cannot use {path} to check run checkpoints: {exc}. Next: reinstall lcb.",
                       code="run_schema_unsupported") from exc


def _read(data: bytes, run_id: str, schema: dict) -> dict:
    try:
        state = schema_check.load_json(data)
    except ValueError as exc:
        raise _Unreadable(f"state.json {exc}") from exc
    if isinstance(state, dict) and state.get("schema_version") != VERSION:
        raise _Unreadable(f"`/schema_version` is not {VERSION}", "/schema_version", code="unsupported_run_version")
    failure = schema_check.first_failure(state, schema)
    if failure:
        pointer, keyword, message = failure
        subject = f"`{pointer}`" if pointer else "the checkpoint"
        raise _Unreadable(f"{subject} {message} ({keyword})", pointer, keyword)
    if state["run_id"] != run_id:
        actual = json.dumps(state["run_id"])
        raise _Unreadable(f"`/run_id` names run {actual}, not {json.dumps(run_id)}", "/run_id")
    return state


def _load(root: Path, run_id: str, ref: str, commit: str) -> dict:
    schema = _run_schema()
    blob = run_git(root, ["cat-file", "blob", f"{commit}^{{commit}}:state.json"], binary_output=True)
    try:
        if blob.returncode:
            raise _Unreadable("the commit has no state.json")
        return _read(blob.stdout, run_id, schema)
    except _Unreadable as exc:
        if exc.code == "unsupported_run_version":
            raise _error(exc.code, "Unsupported run state version.") from exc
        reason = f"run {run_id}'s checkpoint {commit} does not match schemas/run.schema.json: {exc}"
        hint = (f"stop and ask a human to check how {ref} changed (`git show {commit}:state.json` shows it); "
                f"restore a checkpoint lcb wrote with `git update-ref {ref} <commit> {commit}`, "
                "then run the lcb command again")
        raise LcbError(f"{reason}. lcb wrote nothing. Next: {hint}.", EXIT_POLICY_FAIL, code=exc.code,
                       details={"run_id": run_id, "journal_ref": ref, "journal_commit": commit,
                                "pointer": exc.pointer, "keyword": exc.keyword, "reason": reason, "next": hint}) from exc


def _checkpoint(state: dict, run_id: str) -> str:
    schema = _run_schema()
    try:
        text = _encoded(state)
    except RecursionError as exc:
        raise _Unreadable(f"state.json {schema_check.DEPTH_ERROR}") from exc
    except TypeError as exc:
        raise _Unreadable("state.json is not JSON") from exc
    except ValueError as exc:
        raise _Unreadable(f"state.json {exc}") from exc
    _read(text.encode("utf-8", "surrogatepass"), run_id, schema)
    return text


def _save(root, ref, old, state, branch, observed_head):
    # One published ref. Its commit contains the journal and keeps the integrated
    # source commit reachable as its first parent. A killed writer can leave loose
    # objects, but cannot publish either half of the transition independently.
    try:
        text = _checkpoint(state, ref.rsplit("/", 1)[-1])
    except _Unreadable as exc:
        raise LcbError(f"lcb would save a run checkpoint that it would refuse to read ({exc.code}): {exc}; "
                       "it saved nothing. Next: stop and report this as an lcb defect.", EXIT_POLICY_FAIL,
                       code="unsavable_run_state", details=exc.write_details()) from exc
    blob = run_git(root, ["hash-object", "-w", "--stdin"], stdin=text, check=True).stdout.strip()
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
        denied = ref_write_denied(root, ref)
        if denied:
            raise JournalDenied(denied)
        raise _error("run_changed", "Run or Git ref changed. Repeat the same `project build` command. "
                                    f"{result.stderr.strip()}")
    crash_point("run-after-publish")


def _status(step: dict, state: dict) -> str:
    """The roadmap's run status, derived from the next step and the state each time; never stored."""
    if step["action"] == "done":
        return "accepted"
    if step["action"] != "stop":
        return "running"
    if step["reason"] not in ("budget_exhausted", "host_budget_exhausted"):
        return "waiting_for_input"
    return "partial" if state["completed"] else "failed"


def transition(args: argparse.Namespace, plan=None):
    """`start` the journal for `plan`, read its `status`, or `claim` the next task for the coordinator.

    Once the journal exists, a given `plan` must be the one it was started with."""
    root = repo_root(args.repo)
    if not ID.fullmatch(args.id):
        raise LcbError("Invalid run ID.", EXIT_CLI_ERROR, code="invalid_run_id")
    ref = f"refs/worktree/lcb-runs/{args.id}"
    old = _ref(root, ref)
    branch = _branch(root)
    head = head_sha(root)
    event = "unchanged"
    if args.operation == "start":
        if old:
            raise _error("run_exists", "This run already exists. Repeat the same `project build` command or use a "
                                       "new --id.")
        if not branch or not branch.startswith("refs/heads/"):
            raise _error("run_requires_branch", "Start a run on a local branch.")
        policy = read_policy_at(root, head or "HEAD")
        for task in plan["tasks"]:
            require_verify_command(task["verify"], policy, head or "HEAD")
        from .build import baseline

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
            "baseline_evidence": baseline(root, head, plan),
        }
        event = "started"
    else:
        if old is None:
            raise LcbError("No run with this ID in this worktree.", EXIT_CLI_ERROR, code="run_not_found")
        state = _load(root, args.id, ref, old)
        if plan is not None and state["plan"] != plan:
            raise _error("build_inputs_changed", "Resume with the original brief and host options.")
    tree = compute_tree_hash(root)
    step = _next(root, state, head, branch, tree)
    if args.operation == "claim" and step["action"] == "claim":
        state["claim"] = {
            "task": step["task"],
            "worker": opencode.WORKER,
            "token": uuid.uuid4().hex,
            "prior_receipt": None,  # the schema requires it; older journals hold a digest
        }
        state["remaining_budget"] -= 1
        event = "claimed"
        step = _next(root, state, head, branch, tree)

    reason = step.get("reason")
    if args.operation != "status" and (event != "unchanged" or state["stop_reason"] != reason):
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
