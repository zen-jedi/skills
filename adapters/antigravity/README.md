# Antigravity Adapter

Status: **probed** (first-class host, owner decision D4). `pack --target antigravity` stages `hooks.json` at the bundle root next to `scripts/lcb.py`.

## How the hooks find lcb

Antigravity runs each hook command in the workspace, which is usually a foreign repository without its own `scripts/lcb.py`. Both commands (`guard --mode hook-pretool` on `PreToolUse`, `guard --mode hook-stop` on `Stop`) resolve the guard in this order:

1. `$LCB_ROOT/scripts/lcb.py` when `LCB_ROOT` is set. Set it to the absolute path of the installed bundle directory. A set `LCB_ROOT` that is relative or holds no `scripts/lcb.py` is a misconfiguration and fails closed; the workspace copy is not tried.
2. `./scripts/lcb.py` in the workspace, for a repository that carries lcb itself. Set `LCB_ROOT` so that a foreign repository cannot substitute its own guard.
3. Otherwise the hook fails closed without running Python: `PreToolUse` prints `{"decision": "deny", ...}` and `Stop` prints `{"decision": "continue", ...}`, each naming `LCB_ROOT` with a `Next:` step.

The guard's output is passed through unchanged. If it prints nothing (`python3` is not on `PATH`, or `lcb.py` fails before it can answer), the hook prints the same fail-closed decision instead of an empty reply.

The commands do not use `$PLUGIN_ROOT`, because `agy plugin validate --strict` warns on it.

## Limits

- Whether Antigravity runs hook commands through a POSIX shell was last checked with `agy` 1.5.18; the resolution chain needs one.
- A deny with no resolvable lcb also blocks edits in workspaces that lcb does not manage. Install the plugin only where `LCB_ROOT` is set.
- A hook that Antigravity kills at its `timeout` prints nothing; the hook cannot answer for that case.
