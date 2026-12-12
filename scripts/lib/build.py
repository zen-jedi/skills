"""Two verified OpenCode waves for the records CLI profile."""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import secrets
import shlex
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from . import findings, opencode, project, release, run, verify_budget
from .git_ops import EXIT_CLI_ERROR, LcbError, compute_tree_hash, crash_point, git_dirs, head_sha, run_git
from .sandbox import require_safe_git_config, set_hint_root

PERSIST = ("persist_sorted", "fresh_store", "independent_stores")
FILES = {"persist": ("records.py", "storage.py"), "validate": ("storage.py",)}
TASKS = {
    "persist": "Implement persistent import and sorted listing for valid records, fresh and independent stores. "
    "Put persistence in storage.py. Give records.py a stable import/list interface with storage.py and handle "
    "ValueError from import by exiting nonzero with a diagnostic on stderr. Leave validation and duplicate handling "
    "to the next wave. Supply both files.",
    "validate": "Read the accepted records.py and storage.py. Keep their interface. Implement first-ID-wins within "
    "and across batches, transactional rejection of malformed JSON and invalid records, and retain all accepted "
    "behavior. Supply the complete storage.py only.",
}


def plan(contract, server, attempts):
    return {
        "mode": "build",
        "goal": contract["goal"],
        "opencode": {"server": server, "max_attempts": attempts},
        "budget": 2,
        "tasks": [
            {
                "id": name,
                "prompt": TASKS[name],
                "verify": project.PUBLIC_TEST,
                "depends_on": [] if name == "persist" else ["persist"],
            }
            for name in TASKS
        ],
    }


def contract_at(root, sha):
    if not sha or run._ref(root, project.BASE_REF) != sha:
        raise run._error("missing_project_baseline", "Start from a records-cli-v1 project baseline.")
    raw = run_git(root, ["show", sha + ":project/contract.json"], check=True).stdout
    stored = json.loads(raw)
    contract = project.make_contract(stored["goal"], stored.get("storage_format"))
    if raw != project._json(contract):
        raise run._error("project_contract_changed", "Baseline differs from the installed profile.")
    return contract


def public_test(root, sha):
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp)
        reason = findings._copy_snapshot(root, sha, source)
        if reason:
            raise run._error("invalid_snapshot", reason)
        return findings._isolated(
            source,
            ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py"],
            45,
            reviewer=project.RESOURCES / "public_runner.py",
        )


def baseline(root, sha, spec):
    contract = contract_at(root, sha)
    host = spec["opencode"]
    if spec != plan(contract, host["server"], host["max_attempts"]):
        raise run._error("invalid_build_plan", "Use the two records CLI profile waves.")
    report, _ = project._check(root, sha, contract, "baseline", criteria={"persist_sorted"})
    public = public_test(root, sha).get("output", {})
    if (
        report["status"] != "red"
        or report.get("first_failure") != "persist_sorted"
        or public.get("tests") != 1
        or public.get("failures") != 1
        or public.get("errors") != 0
        or "successful import must persist" not in public.get("diagnostic", "")
    ):
        raise run._error("invalid_red_baseline", "The first test must fail on missing persistence.")
    return {"sha": sha, "public": public, "first_failure": report["first_failure"], "reason": report["reason"]}


# Used only for the first (valid-input persistence) wave. The validation wave
# replaces it in the accepted blob, keeping load/save and their imports intact.
BASIC_MERGE = """def merge(rows, text):
    import json
    batch = [json.loads(line) for line in text.splitlines()]
    return list(rows) + [{key: row[key] for key in ("id", "value")} for row in batch]
"""


def _fragment(text, names):
    code = text.strip()
    fences = list(re.finditer(r"(?m)^[ \t]*`{3}([^\r\n]*)\r?$", code))
    if fences:
        if len(fences) != 2 or fences[0][1].strip().lower() not in ("python", "py", "") or fences[1][1].strip():
            raise ValueError("Expected exactly one Python block")
        code = code[fences[0].end() : fences[1].start()].strip("\r\n")
    if len(code.encode()) > 131072 or "\0" in code:
        raise ValueError("Invalid module size or encoding")
    try:
        module = ast.parse(code)
    except SyntaxError as exc:
        raise ValueError("Expected Python source") from exc
    defined = {node.name for node in module.body if isinstance(node, ast.FunctionDef)}
    if not names <= defined or defined & ({"load", "save", "merge"} - names):
        raise ValueError("Expected source defining " + ", ".join(sorted(names)))
    return code.rstrip() + "\n"


def _compact_files(root, state, task, text):
    if task == "persist":
        storage = _fragment(text, {"load", "save"})
        return {
            "records.py": (project.RESOURCES / "dispatch.py.in").read_text(),
            "storage.py": storage + "\n" + BASIC_MERGE,
        }
    base = run_git(root, ["show", state["integrated_sha"] + ":storage.py"], check=True).stdout
    if not base.endswith(BASIC_MERGE):
        raise ValueError("Expected a complete storage.py for this existing implementation")
    # Execute any imports in the submitted fragment after the accepted functions.
    return {"storage.py": base.removesuffix(BASIC_MERGE) + _fragment(text, {"merge"})}


def prompt(root, state, task, attempts):
    contract = contract_at(root, state["base_sha"])
    base = state["integrated_sha"]
    sources = []
    for path in ("records.py", "storage.py"):
        read = run_git(root, ["show", f"{base}:{path}"])
        if read.returncode == 0:
            sources.append(f"Current {path}:\n{read.stdout}")
    formats = {
        "json": "a UTF-8 JSON array of records",
        "jsonl": "one UTF-8 JSON object per line",
        "sqlite": "SQLite with table records, TEXT columns id and value",
    }
    fmt = formats.get(project.storage_format(contract), "a UTF-8 JSON array of records")
    parts = [
        contract["goal"],
        "Implementation delivery. The coordinator owns the CLI, writes files and runs tests. "
        "All inputs for this step are below. Reply directly with Python source, without a plan or tool calls.",
    ]
    if task["id"] == "persist":
        parts.append(
            f"Write only storage functions load(path) and save(path, rows) using {fmt}. "
            "path is a pathlib.Path. load returns a list of dicts or [] for a missing store. "
            "save replaces that store with rows (dicts containing string id and value). "
            "Use Python standard library imports as needed. Parsing, sorting and validation are separate."
        )
    elif sources and sources[-1].endswith(BASIC_MERGE):
        parts.append(
            "Write only def merge(rows, text). rows is the list of existing {id,value} records. "
            "Parse UTF-8 JSON Lines from the string text. Return a new list of id/value dicts. "
            "First occurrence of each id wins, including existing rows. Validate even duplicate rows. "
            "A malformed line, internal blank line, non-object or missing/empty/non-string id/value "
            "raises ValueError before any save. A trailing newline is fine. No file I/O. Import json as needed."
        )
    else:
        # An existing or full-file first wave can have any private interface.
        parts = [
            contract["specification"],
            contract["goal"],
            f"Storage format: {fmt}.",
            *sources,
            task["prompt"],
            "An internal blank line rejects the batch. A trailing newline is valid.",
            'Return {"files":{"storage.py":"complete UTF-8 file contents"}}.',
        ]
    if attempts and attempts[-1].get("verification"):
        parts.append("Previous candidate failed. Fix this observation: " + json.dumps(attempts[-1]["verification"]))
    return "\n\n".join(parts)


def _revision(root, state, task, text):
    try:
        if text.lstrip().startswith(("{", "```json")):
            obj = findings.decode_review_json(text)
        else:
            try:
                obj = findings.decode_review_json(text)
            except ValueError:
                obj = {"files": _compact_files(root, state, task, text)}
        files = obj["files"]
        if (
            set(obj) != {"files"}
            or not isinstance(files, dict)
            or files.keys() != set(FILES[task])
            or not all(
                isinstance(v, str) and v.strip() and "\0" not in v and len(v.encode("utf-8")) <= 131072
                for v in files.values()
            )
        ):
            raise ValueError("Expected complete source for exactly " + ", ".join(FILES[task]))
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError("Invalid file delivery: " + str(exc)) from exc
    base = state["integrated_sha"]
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        run_git(root, ["read-tree", base], env=env, check=True)
        for path, contents in files.items():
            blob = run_git(root, ["hash-object", "-w", "--stdin"], stdin=contents, check=True).stdout.strip()
            run_git(root, ["update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"], env=env, check=True)
        tree = run_git(root, ["write-tree"], env=env, check=True).stdout.strip()
    token = state["claim"]["token"]
    identity = {
        f"GIT_{role}_{key}": value
        for role in ("AUTHOR", "COMMITTER")
        for key, value in (("NAME", "LCB"), ("EMAIL", "lcb@localhost"))
    }
    return run_git(
        root,
        ["commit-tree", "--no-gpg-sign", tree, "-p", base, "-m", f"{task}\n\nLCB-Wave: {token}"],
        env=identity,
        check=True,
    ).stdout.strip()


def check_candidate(root, state, task):
    claim = state["claim"]
    attempt = claim["attempts"][-1]
    try:
        revision = _revision(root, state, task, attempt["text"])
    except ValueError as exc:
        attempt.update(status="failed", reason="invalid_source_reply", verification={"error": str(exc)})
        return
    contract = contract_at(root, state["base_sha"])
    public = public_test(root, revision)
    if public.get("error"):
        raise run._error("public_runner_failed", str(public))
    result = public["output"]
    if result["tests"] != 1 or result["errors"] or result["failures"]:
        attempt.update(status="failed", reason="public_test_failed", verification=result)
        return
    if task == "validate":
        observation, code = release.project_verdict(root, revision, contract, secrets.token_hex(6))
        behavioral = observation["observation"]
    else:
        observation, code = project._check(root, revision, contract, "persist", criteria=PERSIST)
        behavioral = observation
    if code:
        if behavioral["status"] == "infrastructure_error":
            raise run._error("project_checker_unavailable", behavioral["reason"])
        failed = [check["id"] for check in behavioral["checks"] if not check["passed"]]
        attempt.update(
            status="failed",
            reason="contract_failed",
            verification={
                "criteria": failed,
                "reason": behavioral["reason"],
                "problems": observation.get("problems", []),
            },
        )
        return
    claim["candidate"] = {"revision": revision, "public": result, "observation": observation}


def land(root, state):
    require_safe_git_config(root)
    claim = state["claim"]
    candidate = claim["candidate"]
    revision = candidate["revision"]
    base = state["integrated_sha"]
    head = head_sha(root)
    if run._branch(root) != state["branch"] or head not in (base, revision):
        raise run._error("destination_changed", "The destination branch or commit changed.")
    if head == base:
        run_git(
            root, ["merge", "--ff-only", "--no-autostash", "--no-overwrite-ignore", "--no-edit", revision], check=True
        )
    crash_point("build-after-fast-forward")
    if run._next(root, state, head_sha(root), run._branch(root), compute_tree_hash(root))["action"] != "land":
        raise run._error("landing_changed", "The worktree or its policy changed during landing.")
    task = claim["task"]
    proof = {
        "commit": revision,
        "tree_hash": run_git(root, ["rev-parse", revision + "^{tree}"], check=True).stdout.strip(),
        "token": claim["token"],
        "worker": claim["worker"],
        "attempts": claim["attempts"],
        "receipt_sha256": run._digest(candidate),
        "build_receipt": candidate,
        "verification": {
            "cmd": project.PUBLIC_TEST,
            "passed": True,
            "tests_executed": candidate["public"]["tests"],
            "finished_at": datetime.now(UTC).isoformat(),
        },
    }
    state["completed"][task] = proof
    state.update(integrated_sha=revision, claim=None, stop_reason=None)


def _command(root, args):
    """The `project build` command that repeats this one (from a host shell)."""
    argv = ["project", "build", "--id", args.id, "--server", args.server, "--max-attempts", str(args.max_attempts)]
    if args.brief:
        argv += ["--brief", os.path.abspath(args.brief)]
    prefix = run.command_prefix(root)
    return f"{prefix} {shlex.join(argv)}" if prefix else None


def _build(args):
    try:
        return _build_or_resume(args)
    except run.JournalDenied as exc:  # a sandboxed build: its journal writes belong to a host shell
        root = Path(args.repo).resolve()
        set_hint_root(root)  # a new project had no root when lcb started; its hint names this one
        raise run.JournalDenied(exc.reason, _command(root, args), host_shell=True) from None


def _build_or_resume(args):
    from .coordinator import drive

    if (
        not run.ID.fullmatch(args.id)
        or not opencode.valid_server(args.server)
        or not 1 <= args.max_attempts <= 20
        or not 1 <= args.wait_seconds <= 86400
        or not verify_budget.valid_budget(getattr(args, "verify_seconds", None))
    ):
        raise LcbError(
            "Invalid build ID, local OpenCode server or attempt limit.", EXIT_CLI_ERROR, code="invalid_build"
        )
    contract = project._requirements(args.brief)
    spec = plan(contract, args.server, args.max_attempts)
    root = Path(args.repo).resolve()
    with project.locked_target(root):
        dirs = git_dirs(root)
        if dirs and dirs[0] != root:  # an ancestor became a repository after the check under the lock
            raise run._error("nested_project", "Use a dedicated project directory outside another Git repository.")
        ref = f"refs/worktree/lcb-runs/{args.id}"
        if not dirs or not run._ref(root, ref):
            project._bootstrap(root, contract)
            run.transition(argparse.Namespace(repo=root, id=args.id, operation="start"), plan_data=spec)
        else:
            project.project_base(root)  # A resumed build skips bootstrap but still requires a migrated base.
            status = run.transition(argparse.Namespace(repo=root, id=args.id, operation="status"))
            if status["run"]["plan"] != spec or contract_at(root, status["run"]["base_sha"]) != contract:
                raise run._error("build_inputs_changed", "Resume with the original brief and host options.")
    return drive(args)


def register_build(actions):
    command = actions.add_parser("build", help="Create or resume a records CLI project through OpenCode")
    command.add_argument("--server", required=True, help="Loopback OpenCode 2.4 API URL")
    command.add_argument("--max-attempts", default=3, type=int)
    command.add_argument("--wait-seconds", type=int, default=300)
    command.add_argument("--verify-seconds", type=float, default=verify_budget.DEFAULT_VERIFY_SECONDS,
                         help="Positive finite budget in seconds for each verification this coordinator runs "
                              "itself")
    command.add_argument("--brief", type=Path)
    command.add_argument("--id", default="default")
    command.set_defaults(func=_build)
