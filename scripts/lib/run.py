"""Durable sequential runs. Each worktree has its own compare-and-swap journal and integration tip."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import uuid
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
from typing import Any

from . import driver_adapters, opencode, schema_check, verify_budget
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_OK,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    compute_tree_hash,
    crash_point,
    git_dirs,
    head_sha,
    json_emit,
    parse_argument_json,
    read_argument_file,
    read_regular_file,
    ref_write_denied,
    repo_root,
    run_git,
    trusted_ref,
)
from .guard import _evaluate_guard, run_verification
from .policy import read_policy_at, require_verify_command
from .sandbox import _SAFE_PATH_RE, lcb_prefix, lcb_script
from .triage import read_active_scope

ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
VERSION = "1.0"


def _encoded(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_encoded(value).encode()).hexdigest()


def receipt_digest(receipt: dict) -> str:
    """The digest of the receipt file `verify` writes for `receipt` (`json.dumps(receipt, indent=2)` and a newline)."""
    return hashlib.sha256((json.dumps(receipt, indent=2) + "\n").encode()).hexdigest()


def _error(code: str, message: str) -> LcbError:
    return LcbError(message, EXIT_POLICY_FAIL, code=code)


class JournalDenied(LcbError):
    """Writing the journal failed with EROFS or EACCES: the sandbox's deny (or a host directory lcb cannot write),
    not a lost compare-and-swap. `command` is the command to repeat outside the sandbox, when it is known."""

    def __init__(self, reason: str, command: str | None = None, *, host_shell: bool = False) -> None:
        where = "from a host shell, outside the sandbox" if host_shell else "outside the sandbox"
        then = f"Run `{command}` {where}." if command else f"Run lcb's journal commands {where}."
        super().__init__(f"Cannot write the run journal here ({reason}). {then}", EXIT_POLICY_FAIL,
                         code="journal_denied")
        self.reason = reason


# Every actionable step of hosted work: `run drive` performs it, from a host shell.
HOSTED_ACTIONS = ("claim", "prepare", "dispatch", "verify", "integrate", "check_candidate", "land")


def command_prefix(root: Path) -> str | None:
    """`lcb_prefix(root)` when lcb's path and the repository's are safe to paste unquoted, else None.

    Only such paths can get a sandbox profile (`unsafe_lcb_path`, `unsafe_repo_path`), so a command built from any
    other prefix could never match `excludedCommands`, and copied into a shell it could split or run more."""
    for path in (Path(lcb_script()), Path(root)):
        if not _SAFE_PATH_RE.match(str(path)) or ".." in path.parts:
            return None
    return lcb_prefix(root)


def drive_command(root: Path, run_id: str) -> str | None:
    prefix = command_prefix(root)
    return f"{prefix} run drive --id {shlex.quote(run_id)}" if prefix else None


def next_command(root: Path, run_id: str, state: dict, step: dict, worker: str | None = None) -> str | None:
    """The shell command for `step`, when every input is known; never stored and never inside `next`."""
    prefix = command_prefix(root)
    if prefix is None:
        return None
    action = step["action"]
    if "opencode" in state["plan"] or "driver" in state["plan"]:
        # Wins over the manual rules: a hosted verification needs the saved reply on stdin.
        return drive_command(root, run_id) if action in HOSTED_ACTIONS else None
    if action == "claim" and worker:
        return f"{prefix} run resume --id {shlex.quote(run_id)} --worker {shlex.quote(worker)}"
    if action == "integrate" and state["claim"]:
        return f"{prefix} run resume --id {shlex.quote(run_id)} --token {shlex.quote(state['claim']['token'])}"
    if action == "verify":
        return f"{prefix} verify -- {shlex.join(step['argv'])}"
    return None


def _plan(path: Path) -> dict:
    # `run start` runs outside the sandbox: the plan is read as an argument file, and no error echoes it.
    text = read_argument_file(path, what="run plan", code="invalid_run_plan")
    return _validate_plan(parse_argument_json(text, path, what="run plan", code="invalid_run_plan"))


def _validate_plan(plan):
    def invalid(message: str):
        return LcbError(message, EXIT_CLI_ERROR, code="invalid_run_plan")

    optional = {"budget", "opencode", "driver", "no_progress_rounds", "max_open_waves"}
    if not isinstance(plan, dict) or plan.keys() - {"goal", "mode", "tasks", *optional}:
        raise invalid("Expected an object with goal, mode, tasks and optional budget.")
    for limit in ("no_progress_rounds", "max_open_waves"):
        if limit in plan and (type(plan[limit]) is not int or plan[limit] < 1):
            raise invalid(f"{limit} must be a positive integer.")
    if "driver" in plan and (
        "opencode" in plan or plan.get("mode") != "build" or not driver_adapters.valid_driver(plan["driver"])
    ):
        raise invalid("A driver plan builds with one driver: kind claude-cli or antigravity-cli, a nonempty "
                      "command argv and max_attempts from 1 to 20.")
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
                    or not host["packet_variant"].strip()
                    or len(host["packet_variant"]) > 64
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
    fields = {"id", "depends_on", "verify", "readonly_paths"}
    hosted = "opencode" in plan or "driver" in plan
    if hosted:
        fields.add("prompt")
    dependencies = {}
    for task in tasks:
        if not isinstance(task, dict) or task.keys() - fields:
            raise invalid(f"Each task accepts {sorted(fields)}.")
        name = task.get("id")
        if not isinstance(name, str) or not ID.fullmatch(name) or name in dependencies:
            raise invalid("Task IDs must be unique identifiers of at most 64 characters.")
        if hosted and (not isinstance(task.get("prompt"), str) or not task["prompt"].strip()):
            raise invalid(f"Supply a prompt for {name}.")
        readonly = task.get("readonly_paths", [])
        if not isinstance(readonly, list) or not all(driver_adapters.valid_readonly_glob(g) for g in readonly):
            raise invalid(f"readonly_paths of {name} must be a list of nonempty relative globs.")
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
    return trusted_ref(root, name)


def _branch(root: Path) -> str | None:
    result = run_git(root, ["symbolic-ref", "--quiet", "HEAD"])
    return result.stdout.strip() if result.returncode == 0 else None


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
        name = ref.rsplit("/", 1)[-1]
        raise _error("run_changed", f"Run or Git ref changed. Read `run status --id {name}` and retry. "
                                    f"{result.stderr.strip()}")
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


def require_readonly_untouched(root: Path, state: dict, head: str) -> None:
    """Refuse a wave commit that changes its task's `readonly_paths`, before anything verifies or integrates it."""
    task = next(t for t in state["plan"]["tasks"] if t["id"] == state["claim"]["task"])
    readonly = driver_adapters.readonly_violations(root, state["integrated_sha"], head, task.get("readonly_paths", []))
    if readonly:
        raise driver_adapters.readonly_error(task["id"], readonly)


def _worktree_git_dirs(root: Path) -> list[tuple[Path, str]]:
    """(git dir, worktree label) of the main worktree and of every linked worktree of this repository, read from
    the common git dir (never from a `.git` file), so a linked worktree lcb did not create, or whose directory is
    gone, still counts."""
    _, here, common = git_dirs(root)
    main = common.parent if common.name == ".git" else common
    found = [(common, str(main))]
    linked = common / "worktrees"
    for gitdir in sorted(linked.iterdir()) if linked.is_dir() else ():
        if not gitdir.is_dir():
            continue
        try:
            label = str(Path((gitdir / "gitdir").read_text(encoding="utf-8").strip()).parent)
        except (OSError, UnicodeDecodeError):
            label = str(gitdir)
        found.append((gitdir, label))
    return found


def _open_waves(root: Path, run_id: str) -> list[str]:
    """Runs, in this worktree and every linked worktree, other than `run_id` here, that hold a claim. A checkpoint
    (or a worktree's run refs) lcb cannot read counts as open (fail closed)."""
    _, here, common = git_dirs(root)
    here = here.resolve()
    schema = _run_schema()
    prefix = "refs/worktree/lcb-runs/"
    found = []
    for gitdir, label in _worktree_git_dirs(root):
        refs = run_git(root, ["for-each-ref", "--format=%(objectname) %(refname)", prefix],
                       env={"GIT_DIR": str(gitdir), "GIT_COMMON_DIR": str(common)})
        if refs.returncode:
            found.append(f"{label}:*")
            continue
        for line in refs.stdout.splitlines():
            commit, _, name = line.partition(" ")
            other = name[len(prefix):]
            if gitdir.resolve() == here and other == run_id:
                continue
            blob = run_git(root, ["cat-file", "blob", f"{commit}^{{commit}}:state.json"], binary_output=True)
            try:
                if blob.returncode:
                    raise _Unreadable("the commit has no state.json")
                open_claim = _read(blob.stdout, other, schema)["claim"] is not None
            except _Unreadable:
                open_claim = True
            if open_claim:
                found.append(f"{label}:{other}")
    return sorted(found)


def _lock_claims(root: Path) -> int | None:
    """Serialise claims across every worktree of the repository, so two racing claims cannot both pass
    `max_open_waves`. The lock is a `flock` on the common `objects` directory (no file is written); a killed
    process releases it."""
    import fcntl

    try:
        fd = os.open(git_dirs(root)[2] / "objects", os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None  # git cannot use this repository either; the journal write refuses on its own
    fcntl.flock(fd, fcntl.LOCK_EX)
    return fd


def _require_wave_slot(root: Path, run_id: str, plan: dict) -> None:
    limit = plan.get("max_open_waves")
    if limit is None:
        return
    open_waves = _open_waves(root, run_id)
    if len(open_waves) >= limit:
        raise LcbError(
            f"{len(open_waves)} wave(s) are already open and this plan allows at most {limit}; lcb claimed nothing "
            "and the journal is unchanged. Next: integrate or stop an open wave, then `run resume` again.",
            EXIT_POLICY_FAIL,
            code="max_open_waves_reached",
            details={"max_open_waves": limit, "open_waves": open_waves},
        )


def _resume_budget(args: argparse.Namespace | None, plan: dict) -> float | None:
    """The effective host-verification budget for a `run resume` (driven-recovery, TD-28 residual).

    A supplied override (the coordinator always passes `verify_seconds`) wins unchanged. A driven plan
    (`driver` or `opencode` in the persisted plan) with no override gets the documented default
    `DEFAULT_VERIFY_SECONDS`, so ordinary recovery after a coordinator interruption starts trusted
    verification under the same positive wall budget run drive uses. A manual plan keeps the unbounded run,
    and a namespace with no `verify_seconds` attribute (a plain `run status`/internal caller) never gains
    one. The plan is read from the journal, not from a change-controlled field the agent can rewrite."""
    supplied = getattr(args, "verify_seconds", None) if args is not None else None
    if supplied is not None:
        return supplied
    if args is not None and ("driver" in plan or "opencode" in plan):
        return verify_budget.DEFAULT_VERIFY_SECONDS
    return None


def _verify_on_host(root: Path, state: dict, step: dict, ref: str, retry: str | None, hosted: bool,
                    args: argparse.Namespace | None = None, verify_timeout: float | None = None) -> dict:
    """Run the task's pinned verification in lcb's own namespace and return its receipt (P8.U2). A journal this
    process cannot write is refused first, so nothing runs for a write that would be denied. `verify_timeout`
    (TD-28) is the driven re-verification budget: this path runs while the coordinator holds its lock, so the
    whole second verification — preparation, the `review check` replay and the command — is supervised as one
    trusted child under that positive finite budget (`host_verify.driven_host_verification`); a verifier cut
    at it raises a typed `verification_timeout` with an attempt diagnostic, never a passing receipt, and the
    stale `.lcb/verify_receipt.json` is never trusted.

    A driven plan's recovery uses the same budget whenever this caller supplies no override: a manual plan
    (`_resume_budget` returns None) keeps the unbounded run, as does any call whose namespace carries no
    `verify_seconds` attribute at all. The budget is chosen at integration time from the persisted plan, so
    an ordinary `run resume` over a driven run recovers under the documented default even without a token
    and without a CLI flag; it is never stored in the checkpoint, so a supplied `--verify-seconds` (the
    coordinator always passes one) still wins and nothing change-controlled gains authority."""
    denied = ref_write_denied(root, ref)
    if denied:
        raise JournalDenied(denied, retry, host_shell=hosted)
    task = next(task for task in state["plan"]["tasks"] if task["id"] == step["task"])
    reply = state["claim"]["attempts"][-1]["text"] if "opencode" in state["plan"] else None
    if verify_timeout is None and (verify_timeout := _resume_budget(args, state["plan"])) is None:
        return run_verification(root, task["verify"], reply=reply, isolated=True)[0]
    from . import host_verify

    return host_verify.driven_host_verification(
        root, task["verify"], reply=reply, allow_tree_mutation=False, budget=verify_timeout,
    )


def _host_verification_failed(task: str, receipt: dict) -> LcbError:
    return LcbError(
        f"lcb ran `{shlex.join(receipt['cmd'])}` itself before integrating {task}, and it did not pass for this "
        "commit (exit code, test count or tree in `details.host_receipt`). The wave is not integrated and the "
        "journal is unchanged. Next: fix and commit, run `verify` again, then `run resume`; if `verify` passes "
        "and this does not, stop and ask a human.",
        EXIT_POLICY_FAIL,
        code="host_verification_failed",
        details={"task": task, "host_receipt": receipt},
    )


def _host_verification_mismatch(task: str, receipt: dict, root: Path) -> LcbError:
    """`host_verification_failed` for a receipt the coordinator just watched pass (CU-06/L176).

    When only HEAD or the working tree moved after that verification, the message says the command passed
    and what moved; any other reason a passing receipt cannot integrate keeps the generic wording. A failed
    command always keeps it (that path is `run resume`'s own `_verify_on_host`)."""
    if receipt.get("passed") is True:
        head, tree = head_sha(root), compute_tree_hash(root)
        moved = []
        if receipt.get("head_sha") != head:
            moved.append(f"HEAD is now {head}, but the receipt verified {receipt.get('head_sha')}")
        if receipt.get("tree_hash") != tree or receipt.get("pre_tree_hash") != tree:
            moved.append("the working tree changed after the verification")
        if moved:
            return LcbError(
                f"lcb ran `{shlex.join(receipt['cmd'])}` itself before integrating {task}, and it passed, but "
                f"{'; '.join(moved)}, so the receipt no longer proves this commit. The wave is not integrated "
                "and the journal is unchanged. Next: run `verify` again on the current commit, then `run "
                "resume`; if `verify` passes and this repeats, stop and ask a human.",
                EXIT_POLICY_FAIL,
                code="host_verification_failed",
                details={"task": task, "host_receipt": receipt, "moved": moved},
            )
    return _host_verification_failed(task, receipt)


def _status(step: dict, state: dict) -> str:
    """The roadmap's run status, derived from the next step and the state each time; never stored."""
    if step["action"] == "done":
        return "accepted"
    if step["action"] != "stop":
        return "running"
    if step["reason"] not in ("budget_exhausted", "host_budget_exhausted", "reply_rejected", "no_progress"):
        return "waiting_for_input"
    return "partial" if state["completed"] else "failed"


def transition(args: argparse.Namespace, *, plan_data=None, host_receipt=None):
    held: list[int] = []  # the claim lock, from the count of open waves until the claim is saved
    try:
        return _transition(args, plan_data, host_receipt, held)
    finally:
        for fd in held:
            os.close(fd)


def _transition(args: argparse.Namespace, plan_data, host_receipt, held: list[int]):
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
            raise _error("run_exists", f"This run already exists. Read `run status --id {args.id}` or use a new --id.")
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
        try:
            _checkpoint(state, args.id)
        except _Unreadable as exc:
            raise LcbError(f"The run plan gives a first checkpoint lcb would refuse to read ({exc.code}): {exc}.",
                           EXIT_CLI_ERROR, code="invalid_run_plan", details=exc.write_details()) from exc
        if plan["mode"] == "build" and "opencode" in plan:
            from .build import baseline

            state["baseline_evidence"] = baseline(root, head, plan)
        event = "started"
    else:
        if old is None:
            raise LcbError("No run with this ID in this worktree.", EXIT_CLI_ERROR, code="run_not_found")
        state = _load(root, args.id, ref, old)
    if "driver" in state["plan"]:
        host_receipt = None  # a driven wave integrates only on the verification `_verify_on_host` runs below
    tree = compute_tree_hash(root)
    step = _next(root, state, head, branch, tree, receipt=host_receipt)
    # The command that repeats this one, computed before the step changes the state: a denied write names it.
    # A manual verification is not one (`verify` stays in the sandbox): then it is `run resume --id` itself.
    retry, hosted = None, "opencode" in state["plan"] or "driver" in state["plan"]
    if args.operation == "resume":
        if step["action"] in ("claim", "integrate") or hosted:
            retry = next_command(root, args.id, state, step, args.worker)
        elif (prefix := command_prefix(root)) is not None:
            retry = f"{prefix} run resume --id {shlex.quote(args.id)}"
        claim = state["claim"]
        token = args.token
        if (
            claim
            and head
            and head != state["integrated_sha"]
            and token in (None, claim["token"])
            and step["action"] in ("verify", "integrate")
        ):
            require_readonly_untouched(root, state, head)  # before any verification, whoever asks to integrate
        if token and any(wave["token"] == token for wave in state["completed"].values()):
            event = "already_integrated"
        elif token and (not claim or claim["token"] != token):
            raise _error("unknown_claim", "The token does not identify the active or a completed wave.")
        elif step["action"] == "claim" and args.worker:
            hosted_worker = driver_adapters.worker_name(state["plan"])
            if hosted_worker is not None and (
                args.worker != hosted_worker or ("driver" in state["plan"] and not getattr(args, "driven", False))
            ):
                raise _error("wrong_worker", f"A driven run is driven by `run drive --id {args.id}`, "
                                             "from a host shell.")
            lock = _lock_claims(root)
            if lock is not None:
                held.append(lock)
            _require_wave_slot(root, args.id, state["plan"])
            state["claim"] = {
                "task": step["task"],
                "worker": args.worker,
                "token": uuid.uuid4().hex,
                "prior_receipt": _receipt(root)[1],
            }
            state["remaining_budget"] -= 1
            event = "claimed"
        elif step["action"] == "integrate":
            if host_receipt is None:
                # The worktree's receipt only said when to try: integrate on a verification this process ran.
                host_receipt = _verify_on_host(root, state, step, ref, retry, hosted, args,
                                                getattr(args, "verify_seconds", None))
                step = _next(root, state, head, branch, tree, receipt=host_receipt)
                if step["action"] == "verify":
                    raise _host_verification_failed(claim["task"], host_receipt)
            if step["action"] == "integrate":  # else a stop the guard gave now (`guard_blocked`): saved as one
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
        try:
            _save(root, ref, old, state, branch, head)
        except JournalDenied as exc:
            raise JournalDenied(exc.reason, retry, host_shell=hosted) from None
    result = {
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
    if event == "integrated":
        result["host_receipt"] = host_receipt  # never stored: `receipt_sha256` is `receipt_digest` of it
    return result


def _handle(args: argparse.Namespace) -> int:
    result = transition(args)
    if args.operation in ("status", "resume"):
        command = next_command(repo_root(args.repo), args.id, result["run"], result["next"],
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
