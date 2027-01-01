# scripts

## Overview

`scripts` hosts the top-level CLI entrypoint [`scripts/lcb.py`](lcb.py) for `lcb`, wiring global flags (`--repo`, `--pretty`) and dispatching subcommands to the Python 3 stdlib-only core library in [`./lib/README.md`](lib/README.md).

## Interface

- **Child subsystem contract:** [`./lib/README.md`](./lib/README.md) — Python 3 stdlib core library (`git_ops.py`, `triage.py`, `guard.py`, `ground.py`, `prove_test.py`, `pack.py`).
- **Parser & CLI entrypoint (`lcb.py`):**
  - `[scripts/lcb.py:LcbArgumentParser]` (`[scripts/lcb.py:LcbArgumentParser.error]`): `argparse.ArgumentParser` subclass that converts CLI parse errors into `[scripts/lib/errors.py:LcbError]` with exit code `[scripts/lib/errors.py:EXIT_CLI_ERROR]` (`code="cli_error"`).
  - `[scripts/lcb.py:build_parser]`: constructs root parser (`prog="lcb.py"`) and registers subcommands from `[scripts/lib/triage.py:register_subparsers]`, `[scripts/lib/guard.py:register_subparsers]`, `[scripts/lib/ground.py:register_subparsers]`, `[scripts/lib/prove_test.py:register_subparsers]`, and `[scripts/lib/pack.py:register_subparsers]`.
  - `[scripts/lcb.py:main]`: parses CLI `argv`, executes the selected subcommand handler (`args.func(args)`), and returns an integer exit code.
  - Global options (`--repo` defaulting to `"."`, `--pretty` defaulting to `False` on root and `argparse.SUPPRESS` on child parsers): attached across all parsers by `[scripts/lcb.py:_attach_global_options]`.

## Invariants

- **Self-contained stdlib import path:** At import time, `[scripts/lcb.py:_SCRIPTS_DIR]` inserts `Path(__file__).resolve().parent` at `sys.path[0]` when absent so `from lib import ...` resolves without external installation.
- **Global flag position independence:** `[scripts/lcb.py:_attach_global_options]` binds `--repo` and `--pretty` recursively to all subparsers with `argparse.SUPPRESS` defaults so `--repo` and `--pretty` work both before and after any subcommand without clobbering root values.
- **Structured JSON error contract & `--pretty` scan:** `[scripts/lcb.py:_detect_pretty_flag]` scans `argv` only before the first `"--"` token so parse-time `[scripts/lib/errors.py:LcbError]` responses honor `--pretty`. `[scripts/lib/errors.py:LcbError]` exceptions emit `exc.to_dict()` with `exc.exit_code`; missing subcommands return `[scripts/lib/errors.py:EXIT_CLI_ERROR]` with `code="missing_subcommand"`; unhandled exceptions emit `{"ok": False, ..., "code": "internal_error"}` and return `[scripts/lib/errors.py:EXIT_INTERNAL]`.

## Side Effects

- **Process import state:** `[scripts/lcb.py:_SCRIPTS_DIR]` prepends the `scripts/` directory to `sys.path` if not already present.
- **Process execution & stdio:** `[scripts/lcb.py:main]` delegates filesystem/git/subprocess work to the active subcommand handler in [`./lib/README.md`](./lib/README.md), writes structured error JSON to stdout via `[scripts/lib/git_ops.py:json_emit]`, logs unexpected exceptions to stderr via `[scripts/lib/git_ops.py:diag]`, and exits with the code of its entry function when executed as `__main__`.

## Verification

- Run: `HOME=$(mktemp -d) pytest -v tests`
- Validate CLI stdlib-only invariant and help output: `python3 scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions && python3 scripts/lcb.py --help`
