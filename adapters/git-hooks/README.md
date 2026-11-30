# adapters/git-hooks

## Overview

`adapters/git-hooks` provides POSIX `sh` Git hook entrypoints (`pre-commit` and `pre-push`) that delegate local commit and push checks to `scripts/lcb.py guard`.

## Interface

- `[adapters/git-hooks/pre-commit:L1-L25]`: POSIX `#!/usr/bin/env sh` `pre-commit` hook delegating `--repo "$REPO_ROOT"` to `guard --mode pre-commit`.
- `[adapters/git-hooks/pre-push:L1-L25]`: POSIX `#!/usr/bin/env sh` `pre-push` hook delegating `--repo "$REPO_ROOT"` to `guard --mode pre-push`.
- Environment overrides (`LCB_ROOT`, `LCB_BIN`) and `PATH` fallback `lcb`: resolve the `lcb` CLI executable (`[adapters/git-hooks/pre-commit:L8-L21]`, `[adapters/git-hooks/pre-push:L8-L21]`).

## Invariants

- **Strict POSIX shell execution:** Both hooks enable `set -eu` and guard optional variables with `${LCB_ROOT:-}` and `${LCB_BIN:-}` (`[adapters/git-hooks/pre-commit:L2-L18]`, `[adapters/git-hooks/pre-push:L2-L18]`).
- **Ordered CLI resolution:** `LCB_PY` is checked as a regular file (`-f`) strictly in order: (1) `$LCB_ROOT/scripts/lcb.py` when `LCB_ROOT` is non-empty, (2) `$SCRIPT_DIR/../../scripts/lcb.py`, (3) `$REPO_ROOT/scripts/lcb.py` (where `REPO_ROOT` falls back from `git rev-parse --show-toplevel` to `pwd`) (`[adapters/git-hooks/pre-commit:L4-L14]`, `[adapters/git-hooks/pre-push:L4-L14]`).
- **Ordered execution & fail-closed error:** Dispatch checks `python3 "$LCB_PY"`, then `"$LCB_BIN"`, then `lcb` via `command -v`; if none resolve, both hooks print a diagnostic to stderr and exit `1` (`[adapters/git-hooks/pre-commit:L16-L25]`, `[adapters/git-hooks/pre-push:L16-L25]`).

## Side Effects

- **Subprocess probes & `exec`:** Both scripts invoke `git rev-parse --show-toplevel`, resolve `SCRIPT_DIR` via subshell `cd`, probe `command -v`, and replace the shell process via `exec` with `lcb guard --mode pre-commit` or `--mode pre-push` (or write to stderr on exit `1`) (`[adapters/git-hooks/pre-commit:L4-L25]`, `[adapters/git-hooks/pre-push:L4-L25]`). Neither script directly writes repository files.

## Verification

- Run: `HOME=$(mktemp -d) pytest -v tests/unit/test_verify_guard.py -k "real_git_hook or adapters_present"`
- Syntax check: `sh -n adapters/git-hooks/pre-commit adapters/git-hooks/pre-push`
