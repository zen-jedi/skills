#!/usr/bin/env python3
"""LCB (Large Codebase) Tier 0 CLI entrypoint (Python 3 stdlib only)."""

from __future__ import annotations

import argparse
import contextlib
import io
import os
import sys
from collections.abc import Sequence
from pathlib import Path

# Leave untracked Python caches untouched during compact reporting and scoped execution.
if __name__ == "__main__" and (
    "sandbox-exec" in sys.argv[1:] or any(a.split("=", 1)[0] == "--compact" for a in sys.argv[1:])
):
    sys.dont_write_bytecode = True

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from lib import sandbox, triage  # noqa: E402
from lib.git_ops import (  # noqa: E402
    EXIT_CLI_ERROR,
    EXIT_INTERNAL,
    LcbError,
    allow_shallow,
    diag,
    forget_git_dirs,
    json_emit,
    recheck_git_dirs,
    repo_root,
    require_files_ref_storage,
)


class LcbArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that converts CLI usage errors into structured LcbError (exit 2)."""

    def error(self, message: str) -> None:
        raise LcbError(
            message,
            EXIT_CLI_ERROR,
            code="cli_error",
            details={"prog": self.prog},
        )


def _attach_global_options(parser: argparse.ArgumentParser, *, is_root: bool) -> None:
    """Attach --repo and --pretty to root and every subparser without clobbering."""
    existing = {opt for action in parser._actions for opt in action.option_strings}
    repo_default = "." if is_root else argparse.SUPPRESS
    pretty_default = False if is_root else argparse.SUPPRESS

    if "--repo" not in existing:
        parser.add_argument(
            "--repo",
            default=repo_default,
            help="Target git repository path (default: .)",
        )
    if "--pretty" not in existing:
        parser.add_argument(
            "--pretty",
            action="store_true",
            default=pretty_default,
            help="Pretty-print JSON output",
        )

    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for child in action.choices.values():
                _attach_global_options(child, is_root=False)


def _is_root_command(argv: Sequence[str], name: str) -> bool:
    """Recognize only unambiguous root prefixes. Leave all parsing to argparse."""
    tokens = iter(argv)
    for token in tokens:
        if token == "--pretty" or token.startswith("--repo="):
            continue
        if token == "--repo":
            value = next(tokens, None)
            if value is None or value.startswith("-"):
                return False
            continue
        return token == name
    return False


def _root_parser() -> tuple[LcbArgumentParser, argparse._SubParsersAction]:
    """Create the same root for full registration and for an unambiguous triage invocation."""
    parser = LcbArgumentParser(
        prog="lcb.py",
        description="Autonomous, harness-independent large-codebase CLI sensors.",
    )
    subparsers = parser.add_subparsers(
        dest="command",
        metavar="<command>",
        parser_class=LcbArgumentParser,
    )

    return parser, subparsers


def build_parser() -> LcbArgumentParser:
    """Construct the root CLI parser and register all subsystem subparsers."""
    from lib import ground, guard, pack, prove_test
    from lib import project_commands as project

    parser, subparsers = _root_parser()
    for module in (triage, guard, ground, prove_test, pack, sandbox, project):
        module.register_subparsers(subparsers)

    _attach_global_options(parser, is_root=True)
    return parser


def _triage_parser() -> LcbArgumentParser:
    parser, subparsers = _root_parser()
    triage.register_subparsers(subparsers)
    _attach_global_options(parser, is_root=True)
    return parser


def _detect_pretty_flag(argv: Sequence[str]) -> bool:
    """Inspect argv prior to `--` so CLI parse errors respect `--pretty`."""
    try:
        cutoff = argv.index("--")
    except ValueError:
        cutoff = len(argv)
    return "--pretty" in argv[:cutoff]


def _run_rechecked(args: argparse.Namespace, pretty: bool) -> int:
    """Run the handler, holding its stdout until every git dir it ran git in passes `recheck_git_dirs` again
    after its last git read: a `commondir` planted meanwhile refuses the result (`unexpected_commondir`)."""
    held = io.StringIO()
    try:
        with contextlib.redirect_stdout(held):
            rc = int(args.func(args))
    except BaseException:
        sys.stdout.write(held.getvalue())
        raise
    try:
        recheck_git_dirs()
    except LcbError as exc:
        if args.command == "guard" and str(getattr(args, "mode", "")).startswith("hook-"):
            from lib import guard

            # `_handle_guard` put the payload back on sys.stdin as an io.StringIO(raw); a repeated
            # stop is released exactly as the mode's own handler releases it (an empty or unparsable
            # payload keeps the failure answer), pretool modes always keep the failure answer.
            raw = sys.stdin.getvalue() if isinstance(sys.stdin, io.StringIO) else ""
            answer = guard._hook_failure(args.mode, exc, raw)
            return guard._emit_hook_response(args.mode, answer, json_emit, pretty=pretty)
        raise
    sys.stdout.write(held.getvalue())
    return rc


def main(argv: Sequence[str] | None = None) -> int:
    """Run the LCB CLI and emit JSON results or structured JSON errors."""
    argv_list = list(sys.argv[1:] if argv is None else argv)
    pretty = _detect_pretty_flag(argv_list)
    # Every git call inherits this: a replace ref must not change what a commit (and its policy) contains.
    os.environ["GIT_NO_REPLACE_OBJECTS"] = "1"
    forget_git_dirs()

    try:
        # Only this explicit launcher owns the arguments after its separator.
        options = argv_list
        if _is_root_command(argv_list, "sandbox-exec") and "--" in argv_list:
            options = argv_list[:argv_list.index("--")]
        sandbox.require_single_repo(options)
        parser = _triage_parser() if _is_root_command(argv_list, "triage") else build_parser()
        args = parser.parse_args(argv_list)
        sandbox.require_parsed_repo(options, str(getattr(args, "repo", ".")))
        pretty = bool(getattr(args, "pretty", pretty))

        handler = getattr(args, "func", None)
        if handler is None:
            raise LcbError(
                "Missing subcommand. Run with --help for usage.",
                EXIT_CLI_ERROR,
                code="missing_subcommand",
            )
        # CI checkouts are commonly shallow and the agent cannot plant files in one; elsewhere a `shallow` file
        # is refused before the first git call (`unexpected_shallow`).
        allow_shallow(args.command == "guard" and getattr(args, "mode", None) == "ci")
        # `project init` and `project build` create a new project: with no `.git` yet there is nothing to check.
        new_project = (args.command == "project" and getattr(args, "operation", None) in ("init", "build")
                       and not os.path.lexists(Path(args.repo) / ".git"))
        if args.command in sandbox.SAFE_CONFIG_COMMANDS and not new_project:
            sandbox.require_safe_git_config(args.repo)  # before any other git call
        if args.command in sandbox.OWN_GIT_DIR_COMMANDS and not new_project:
            sandbox.require_own_git_dir(args.repo)
        if args.command == "project" and not new_project:
            require_files_ref_storage(args.repo)
        if not str(getattr(args, "mode", "")).startswith("hook-"):  # hook modes find their repo in guard.py
            try:
                sandbox.set_hint_root(repo_root(args.repo))
            except LcbError:
                pass  # the handler reports the bad path
        return _run_rechecked(args, pretty)
    except LcbError as exc:
        payload = exc.to_dict()
        payload["error"] = sandbox.name_lcb_commands(str(payload["error"]))
        json_emit(payload, pretty=pretty)
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - defensive fallback
        diag(f"lcb internal error: {exc}")
        json_emit(
            {
                "ok": False,
                "error": str(exc),
                "code": "internal_error",
                "exit_code": EXIT_INTERNAL,
            },
            pretty=pretty,
        )
        return EXIT_INTERNAL
    finally:
        forget_git_dirs()  # the recheck covers one invocation; in-process callers run several


if __name__ == "__main__":
    raise SystemExit(main())
