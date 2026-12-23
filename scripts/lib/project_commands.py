"""Compose the project commands without coupling the records profile to its callers."""

from __future__ import annotations

import argparse
import os
import secrets
import shlex
from pathlib import Path

from . import build, opencode, project, run, verify_budget
from .git_ops import EXIT_CLI_ERROR, LcbError, git_dirs, json_emit, repo_root, run_git
from .sandbox import set_hint_root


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
    spec = build.plan(contract, args.server, args.max_attempts)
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
            if status["run"]["plan"] != spec or build.contract_at(root, status["run"]["base_sha"]) != contract:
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
    contract = project._requirements(args.brief)
    if args.operation == "init":
        root = Path(args.repo).resolve()
        with project.locked_target(root):
            sha = project._bootstrap(root, contract)
        report, code = project._check(root, sha, contract, "baseline")
        report["initialized"] = True
    else:
        root = repo_root(args.repo)
        ref = run_git(root, ["rev-parse", "--verify", "--end-of-options", args.ref + "^{commit}"])
        if ref.returncode:
            raise LcbError("Cannot resolve project commit", EXIT_CLI_ERROR, code="invalid_project_ref")
        report, code = project._check(root, ref.stdout.strip(), contract, args.seed or secrets.token_hex(6))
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
    register_build(actions)
    for command in (init, check, observe):
        command.set_defaults(func=_handle)
