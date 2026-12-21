"""Bootstrap the versioned records CLI pilot and run its owner-side behavioral checks."""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .findings import _copy_snapshot, _isolated, _namespace_works
from .git_ops import (
    EXIT_CLI_ERROR,
    EXIT_MISSING_BINARY,
    EXIT_POLICY_FAIL,
    EXIT_STOP_FOR_HUMAN,
    LcbError,
    crash_point,
    git_dirs,
    json_emit,
    parse_argument_json,
    read_argument_file,
    repo_root,
    require_files_ref_storage,
    run_git,
    trusted_ref,
)
from .policy import POLICY_PATH
from .sandbox import require_own_git_dir, require_safe_git_config

PROFILE = "records-cli-v1"
RESOURCES = Path(__file__).resolve().parents[2] / "profiles" / PROFILE
# Per worktree, so git never packs it and the profile can deny its directory (`sandbox.DENIED_REF_DIRS`).
BASE_REF = "refs/worktree/lcb-project/base"
PUBLIC_TEST = ["python3", "-B", "-m", "unittest", "discover", "-s", "tests"]
REQUIREMENTS = {
    "persist_sorted": "Persist imported records and list only id and value in ascending id order.",
    "fresh_store": "A new store lists as an empty JSON array.",
    "duplicate_id": "Keep the first value within and across batches.",
    "independent_stores": "Each store path owns its records.",
    "invalid_json": "Reject a malformed batch atomically with nonzero exit and a diagnostic.",
    "invalid_record": "Reject a whole batch if any row lacks nonempty string id and value.",
}
GOAL = "Import reading-list records from UTF-8 JSON Lines using records.py."
POLICY = {
    "schema_version": "1.0",
    "verify_commands": [PUBLIC_TEST],
    "ci_commands": [PUBLIC_TEST],
    "locked_tests": ["tests/test_records.py"],
    "protected_paths": ["project/contract.json"],
    "approvers": [],
}


def _json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"


STORAGE_FORMATS = {"json", "jsonl", "sqlite"}


def storage_format(contract):
    explicit = contract.get("storage_format")
    # Existing briefs predate the structured field. Only infer a format in a storage clause.
    goal = contract["goal"].lower()
    formats = set()
    for clause in re.split(r"[.;\n]", goal):
        if not re.search(r"\b(store|storage|on.disk|persist\w*|save|serializ\w*|database|sqlite3?)\b", clause):
            continue
        if re.search(r"\bsqlite(?:3)?\b", clause):
            formats.add("sqlite")
        if re.search(r"\b(jsonl|ndjson|json lines)\b", clause):
            formats.add("jsonl")
        if re.search(r"\bjson array\b", clause):
            formats.add("json")
    if explicit:
        if formats and explicit not in formats:
            raise LcbError(
                "The goal and storage_format disagree", EXIT_STOP_FOR_HUMAN, code="conflicting_storage_format"
            )
        return explicit
    if len(formats) > 1:
        raise LcbError(
            "Specify storage_format for this ambiguous goal", EXIT_STOP_FOR_HUMAN, code="ambiguous_storage_format"
        )
    return next(iter(formats), None)


def _requirements(brief):
    template = (RESOURCES / "brief.md").read_text(encoding="utf-8").strip()
    # `project build` runs from a host shell: the brief is read as an argument file, and no error echoes it.
    text = read_argument_file(brief, what="project brief", code="invalid_project_brief").strip() if brief else template
    try:
        storage = None
        goal = GOAL
        if text != template:
            data = parse_argument_json(text, brief, what="project brief", code="invalid_project_brief")
            if (
                not isinstance(data, dict)
                or data.keys() - {"profile", "goal", "mandatory", "storage_format"}
                or data.get("profile") != PROFILE
            ):
                raise ValueError(f"expected profile {PROFILE}")
            if "storage_format" in data:
                storage = data["storage_format"]
                if not isinstance(storage, str) or storage not in STORAGE_FORMATS:
                    raise ValueError("storage_format must be json, jsonl or sqlite")
            goal = data.get("goal", GOAL)
            must = data.get("mandatory", [])
            if not isinstance(goal, str) or not goal.strip() or not isinstance(must, list):
                raise ValueError("invalid goal or mandatory requirements")
            for entry in must:
                if (
                    not isinstance(entry, dict)
                    or set(entry) != {"id", "value"}
                    or not all(isinstance(v, str) and v.strip() for v in entry.values())
                ):
                    raise ValueError("mandatory entries require id and value")
                key, value = entry["id"], entry["value"]
                if REQUIREMENTS.get(key) != value:
                    expected = REQUIREMENTS.get(key, "outside the supported profile")
                    raise LcbError(
                        f"Which requirement should govern {key}: '{expected}' or '{value}'?",
                        EXIT_STOP_FOR_HUMAN,
                        code="conflicting_requirement",
                        details={"criterion": key, "profile_value": expected, "requested": value},
                    )
    except ValueError as exc:
        raise LcbError(
            f"Use the supplied records CLI brief or a structured {PROFILE} brief: {exc}",
            EXIT_CLI_ERROR,
            code="invalid_project_brief",
        ) from exc
    return make_contract(goal, storage)


def make_contract(goal, storage):
    template = (RESOURCES / "brief.md").read_text(encoding="utf-8").strip()
    contract = {
        "profile": PROFILE,
        "goal": goal,
        "specification": template,
        "assumptions": ["Python 3.11+ standard library", "Each CLI invocation starts a new process"],
        "implementation_decisions": ["Store format and internal module layout"],
        "criteria": REQUIREMENTS,
        "acceptance": {
            "baseline_seed": "baseline",
            "examples_sha256": hashlib.sha256(_json(_examples("baseline")).encode()).hexdigest(),
            "observer_sha256": hashlib.sha256((RESOURCES / "observer.py").read_bytes()).hexdigest(),
        },
        "build_argv": ["python3", "-m", "py_compile", "records.py"],
        "public_test_argv": PUBLIC_TEST,
    }
    if storage is not None:
        contract["storage_format"] = storage
        contract["implementation_decisions"] = ["Internal module layout"]
    storage_format(contract)
    contract["requirements_version"] = hashlib.sha256(_json(contract).encode()).hexdigest()
    return contract


def _files(contract):
    return {
        "records.py": (RESOURCES / "records.py").read_text(encoding="utf-8"),
        "tests/test_records.py": (RESOURCES / "test_records.py.in").read_text(encoding="utf-8"),
        "project/contract.json": _json(contract),
        POLICY_PATH: _json(POLICY),
        ".gitignore": "__pycache__/\n*.pyc\n",
    }


def _busy(message):
    return LcbError(message, EXIT_POLICY_FAIL, code="project_not_empty")


def project_base(root):
    base = trusted_ref(root, BASE_REF)
    legacy = "refs/lcb/project-base"
    if base is None and run_git(root, ["show-ref", "--verify", "--quiet", legacy]).returncode == 0:
        # Shown to a human, never adopted: packed or loose, the value only fills in the command they check and run.
        sha = run_git(root, ["rev-parse", "--verify", "--quiet", legacy]).stdout.strip() or "<sha>"
        raise LcbError(f"{legacy} holds {sha}. Ask a human to check that value on the host, then run "
                       f'git update-ref {BASE_REF} {sha} "" and git update-ref -d {legacy}.',
                       EXIT_POLICY_FAIL, code="legacy_project_base", details={"legacy_sha": sha})
    return base


def _require_standalone(root, path):
    """Exit 3 `nested_project` when the repository around `path` has a work tree other than `root`."""
    dirs = git_dirs(path)
    if dirs and dirs[0] != root:
        raise LcbError("Use a dedicated project directory outside another Git repository", EXIT_POLICY_FAIL,
                       code="nested_project")


@contextmanager
def locked_target(root):
    """Hold the lock of the project directory `root`, created if missing, once its repository is eligible.

    The entry point skipped its repository checks when `root/.git` was absent, so they run here under the lock.
    """
    import fcntl

    if root.exists() and not root.is_dir():
        raise _busy("Project target is not a directory")
    existing = root
    while not os.path.lexists(existing):
        existing = existing.parent
    _require_standalone(root, existing)  # before mkdir can leave a directory inside another repository
    if not existing.is_dir():
        raise _busy("Project target parent is not a directory")
    root.mkdir(parents=True, exist_ok=True)
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        _require_standalone(root, root)  # an ancestor may have become a repository meanwhile
        if os.path.lexists(root / ".git"):
            require_safe_git_config(root)
            require_own_git_dir(root)
            require_files_ref_storage(root)
        yield
    finally:
        os.close(fd)


def _bootstrap(root, contract, *, prepared=None, before_publish=None):
    # Hash the trusted files directly, so clean filters and workstation identity
    # cannot affect the baseline. The private ref also identifies our own interrupted init.
    files = _files(contract) if prepared is None else prepared
    dotgit = root / ".git"
    if dotgit.is_symlink() or (dotgit.exists() and not dotgit.is_dir()):
        raise _busy("Project initialization needs its own empty directory or unborn repository")
    _require_standalone(root, root)
    names = {p.name for p in root.iterdir()} - {".git"}
    if not dotgit.exists():
        if names:
            raise _busy("Directory already contains files")
        run_git(
            root,
            ["init", "--initial-branch=main", "--template=", "--object-format=sha1"],
            env={"GIT_DIR": str(dotgit), "GIT_WORK_TREE": str(root), "GIT_DEFAULT_REF_FORMAT": "files"},
            check=True,
        )
        require_files_ref_storage(root)
    if git_dirs(root) != (root, dotgit, dotgit):
        raise _busy("Unrecognized project Git directory")

    previous = project_base(root)
    head = run_git(root, ["rev-parse", "--verify", "--quiet", "HEAD"]).stdout.strip()
    branch = run_git(root, ["symbolic-ref", "-q", "HEAD"]).stdout.strip()
    if not branch.startswith("refs/heads/") or (head and head != previous) or (not previous and names):
        raise _busy("Target must be empty or the original project baseline")
    index = {"GIT_INDEX_FILE": str(dotgit / "index")}
    staged = run_git(root, ["ls-files", "--stage", "-z"], env=index, check=True).stdout
    if not previous and staged:
        raise _busy("Target index already contains files")
    with tempfile.TemporaryDirectory(dir=dotgit) as tmp:
        private = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
        lines = []
        for path, content in sorted(files.items()):
            oid = run_git(root, ["hash-object", "-w", "--stdin"], stdin=content, check=True).stdout.strip()
            lines.append(f"100644 {oid} 0\t{path}\0")
        run_git(root, ["update-index", "-z", "--index-info"], env=private, stdin="".join(lines), check=True)
        tree = run_git(root, ["write-tree"], env=private, check=True).stdout.strip()
        author = {
            f"GIT_{role}_{k}": v
            for role in ("AUTHOR", "COMMITTER")
            for k, v in {"DATE": "2000-01-01T00:00:00Z", "NAME": "LCB", "EMAIL": "lcb@localhost"}.items()
        }
        sha = run_git(
            root,
            [
                "-c",
                "i18n.commitEncoding=UTF-8",
                "commit-tree",
                "--no-gpg-sign",
                tree,
                "-m",
                "Initialize records CLI profile v1" if prepared is None else "Initialize approved CLI profile v1",
            ],
            env=author,
            check=True,
        ).stdout.strip()
        if previous and previous != sha:
            raise _busy("Existing project has a different baseline or brief")
        if before_publish is not None:
            before_publish(sha)
        if head == sha:
            return sha
        if staged and staged != "".join(lines):
            raise _busy("Interrupted initialization found unrelated staged changes")
        if not previous:
            if prepared is not None:
                crash_point("project_before_base")
            run_git(root, ["update-ref", BASE_REF, sha, "0" * len(sha)], check=True)
            if prepared is not None:
                crash_point("project_after_base")
        for name, content in files.items():
            path = root / name
            if path.parent.is_symlink():
                raise _busy(f"Unexpected directory link: {path.parent.name}")
            path.parent.mkdir(exist_ok=True)
            src = Path(tmp) / "next-file"
            src.write_bytes(content.encode())
            src.chmod(0o644)
            try:
                os.link(src, path)
            except FileExistsError:
                if path.is_symlink() or not path.is_file() or path.read_bytes() != content.encode():
                    raise _busy(f"Existing file differs from the prepared baseline: {name}") from None
            src.unlink()
        run_git(root, ["read-tree", sha], env=index, check=True)
        run_git(root, ["update-ref", branch, sha, "0" * len(sha)], check=True)
        return sha


def _examples(seed, *, recovery=False):
    def row(prefix, value):
        return {"id": f"{prefix}-{seed}", "value": value}

    a, z, m = row("a", "Алма"), row("z", "Atlas"), row("m", "second")

    def put(rows, store="store", *, suffix="", ok=True):
        data = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows) + suffix
        return ({"op": "import", "store": store, "input": data}, ok)

    def listing(expected, store="store"):
        return ({"op": "list", "store": store}, expected)

    duplicate = {**z, "value": "changed"}
    cases = {
        "persist_sorted": [put([dict(z, extra=42), a]), listing([a, z])],
        "fresh_store": [listing([])],
        "duplicate_id": [put([z, duplicate]), listing([z]), put([duplicate, m]), listing([m, z])],
        "independent_stores": [put([a]), listing([], "other"), put([m], "other"), listing([m], "other"), listing([a])],
        "invalid_json": [put([a]), put([m], suffix="{\n", ok=False), listing([a])],
        "invalid_record": [put([a])],
    }
    for invalid in (
        [1],
        {"id": "", "value": "x"},
        {"id": "x", "value": ""},
        {"id": 7, "value": "x"},
        {"id": "x", "value": 7},
        {"id": "x"},
        {"value": "x"},
    ):
        cases["invalid_record"].extend([put([m, invalid], ok=False), listing([a])])
    if recovery:
        # An internal whitespace-only line is not a JSON object. Its valid neighbours
        # must not be committed; the terminating newline in a valid input is ordinary.
        cases["invalid_json"].extend([put([m], suffix="  \n" + json.dumps(z) + "\n", ok=False), listing([a])])
        # A new process must be able to import a valid batch after a rejected one.
        for key in ("invalid_json", "invalid_record"):
            cases[key].extend([put([m]), listing([a, m])])
    return cases


def _judge(step, expected, observation):
    if observation.get("timeout"):
        return {"reason": "application_timeout"}
    if observation.get("truncated"):
        return {"reason": "output_limit_exceeded"}
    rc = observation["exit"]
    if step["op"] == "import":
        if rc == 0 if expected else rc > 0 and observation["stderr"].strip():
            return None
        return {"reason": "import_exit_or_diagnostic", "expected_success": expected, **observation}
    if rc:
        return {"reason": "list_failed", **observation}
    try:
        actual = json.loads(observation["stdout"])
    except ValueError:
        return {"reason": "list_output_not_json", **observation}
    if actual != expected:
        return {"reason": "behavior_mismatch", "expected": expected, "actual": actual, "exit": rc}
    return None


def _valid_observations(data, cases):
    groups = data.get("observations")
    if data.get("build") != {"passed": True} or not isinstance(groups, list) or len(groups) != len(cases):
        return False
    for group, steps in zip(groups, cases.values(), strict=True):
        if not isinstance(group, list) or len(group) != len(steps):
            return False
        for observation in group:
            if not isinstance(observation, dict):
                return False
            if observation in ({"timeout": True}, {"truncated": True}):
                continue
            if type(observation.get("exit")) is not int or not all(
                isinstance(observation.get(k), str) for k in ("stdout", "stderr")
            ):
                return False
    return True


def _check(root, sha, contract, seed, *, criteria=None, cases=None):
    result = {
        "sha": sha,
        "profile": PROFILE,
        "requirements_version": contract["requirements_version"],
        "seed": seed,
        "checks": [],
    }

    def outcome(status, reason, rc):
        return {**result, "status": status, "reason": reason}, rc

    with tempfile.TemporaryDirectory(prefix="lcb-project-check-") as tmp:
        source = Path(tmp)
        reason = _copy_snapshot(root, sha, source)
        if reason:
            return outcome("invalid_artifact", reason, EXIT_POLICY_FAIL)
        for path, content in _files(contract).items():
            if path in ("records.py", ".gitignore"):
                continue
            target = source / path
            if target.is_symlink() or not target.is_file() or target.read_bytes() != content.encode():
                return outcome("contract_changed", path, EXIT_POLICY_FAIL)
        entry = source / "records.py"
        if not entry.is_file():
            return outcome("invalid_artifact", "missing_entrypoint", EXIT_POLICY_FAIL)
        cases = _examples(seed) if cases is None else cases
        if criteria is not None:
            cases = {key: steps for key, steps in cases.items() if key in criteria}
        requests = [[step for step, _ in steps] for steps in cases.values()]
        if not _namespace_works(source, 5):
            result["runner"] = {"error": "isolation_unavailable"}
            return outcome("infrastructure_error", "isolation_unavailable", EXIT_MISSING_BINARY)
        run = _isolated(
            source,
            ["/usr/bin/python3", "-I", "-S", "-B", "/reviewer.py"],
            90,
            reviewer=RESOURCES / "observer.py",
            request=requests,
        )
        data = run.get("output")
        if isinstance(data, dict) and isinstance(data.get("build"), dict):
            result["build"] = data["build"]
            if data["build"].get("passed") is False:
                return outcome("invalid_artifact", "build_failed", EXIT_POLICY_FAIL)
        if not isinstance(data, dict) or not _valid_observations(data, cases):
            result["runner"] = run
            return outcome("infrastructure_error", run.get("error") or "unavailable_runner", EXIT_MISSING_BINARY)
        for (criterion, steps), observed in zip(cases.items(), data["observations"], strict=True):
            evidence = []
            failure = None
            for (step, expected), obs in zip(steps, observed, strict=True):
                evidence.append({"command": step["op"], "store": step["store"], **obs})
                failure = _judge(step, expected, obs)
                if failure:
                    break
            result["checks"].append({"id": criterion, "passed": not failure, "evidence": evidence, "failure": failure})
        first = next((c for c in result["checks"] if not c["passed"]), None)
        if first:
            result["first_failure"] = first["id"]
            return outcome("red", first["failure"]["reason"], EXIT_POLICY_FAIL)
        return outcome("green", "profile_checks_passed", 0)


def _handle(args):
    if getattr(args, "spec", None):
        from . import project_cli
        if args.operation == "init":
            from . import project_spec
            spec, _, approval = project_spec.read(args.spec, approved=True, repo=args.repo, verify_schema_pin=True)
            # The generator is a checker too: verify every pin, its own included, before importing it or creating
            # the target.
            _, _, problems = project_cli.verify_pins(approval["authority_commit"], seed=True, profile=spec["profile"],
                                     version=spec["version"])
            if problems:
                report, rc = project_cli.failure("infrastructure_error", problems[0])
                raise LcbError("Unable to observe the baseline", rc, code=report["status"], details=report)
            from . import project_seed
            return project_seed.initialize(args, spec, approval)
        if args.operation == "observe-changes":
            return project_cli.observe_changes(args)
        return project_cli.handle_check(args)
    contract = _requirements(args.brief)
    if args.operation == "init":
        root = Path(args.repo).resolve()
        with locked_target(root):
            sha = _bootstrap(root, contract)
        report, code = _check(root, sha, contract, "baseline")
        report["initialized"] = True
    else:
        root = repo_root(args.repo)
        ref = run_git(root, ["rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"])
        if ref.returncode:
            raise LcbError("Cannot resolve project commit", EXIT_CLI_ERROR, code="invalid_project_ref")
        report, code = _check(root, ref.stdout.strip(), contract, args.seed or secrets.token_hex(6))
    json_emit(report, pretty=args.pretty)
    return code


def register_subparsers(subparsers):
    parser = subparsers.add_parser("project", help="Bootstrap and check a records CLI project")
    # `deploy-qualify` is registered here so `scripts/lcb.py` keeps its canonical module loop
    # (AST subcommand discovery reads that literal); the parser declaration lives in
    # deploy_qualify.py's own register_subparsers, which takes the root subparsers action
    # and names the subcommand literally.
    from . import deploy_qualify

    deploy_parser = subparsers.add_parser(
        "deploy-qualify",
        help="Read-only three-zone deployment qualification (F6); never provisions anything",
        description="Report observable identities, permissions and the committed authority "
                    "pins for the controller install, approval authority and workspace, with "
                    "an honest verdict (qualified | unisolated | incomplete). Read-only; no "
                    "account, ownership, mode or service changes; no secrets are read or "
                    "emitted.",
    )
    deploy_qualify.register_subparsers(deploy_parser)
    actions = parser.add_subparsers(dest="operation", required=True)
    from . import alignment, project_spec

    project_spec.register(actions)
    alignment.register(actions)
    init = actions.add_parser("init", help="Initialize an empty directory and capture its first behavioral check")
    inputs = init.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--brief", type=Path)
    inputs.add_argument("--spec", type=Path)
    check = actions.add_parser("check", help="Run the trusted profile against a committed snapshot")
    inputs = check.add_mutually_exclusive_group()
    inputs.add_argument("--spec", type=Path)
    inputs.add_argument("--brief", type=Path, help="Owner brief (defaults to the installed records CLI brief)")
    check.add_argument("--ref", default="HEAD")
    check.add_argument("--seed", help="Repeat a previous check's generated record IDs")
    observe = actions.add_parser("observe-changes", help="Replay affected public examples from an approved spec")
    observe.add_argument("--spec", type=Path, required=True)
    observe.add_argument("--previous-spec", type=Path, help="Earlier spec for impact analysis only")
    observe.add_argument("--base-ref", required=True)
    observe.add_argument("--ref", default="HEAD")
    from .release import register_accept

    register_accept(actions)
    from .build import register_build

    register_build(actions)
    for command in (init, check, observe):
        command.set_defaults(func=_handle)
