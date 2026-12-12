# Antigravity Adapter

Status: **probed** (first-class host, owner decision D4). `pack --target antigravity` stages `hooks.json` at the bundle root next to `scripts/lcb.py`.

## How the hooks find lcb

Antigravity runs each hook command in the workspace, which is usually a foreign repository without its own `scripts/lcb.py`. Both commands (`guard --mode hook-pretool` on `PreToolUse`, `guard --mode hook-stop` on `Stop`) resolve the guard in this order:

1. `$LCB_ROOT/scripts/lcb.py` when `LCB_ROOT` is set. Set it to the absolute path of the installed bundle directory. A set `LCB_ROOT` that is relative or holds no `scripts/lcb.py` is a misconfiguration and fails closed; the workspace copy is not tried.
2. `./scripts/lcb.py` in the workspace, for a repository that carries lcb itself. Set `LCB_ROOT` so that a foreign repository cannot substitute its own guard.
3. Otherwise the hook fails closed without running Python: `PreToolUse` prints `{"decision": "deny", ...}` and `Stop` prints `{"decision": "continue", ...}`, each naming `LCB_ROOT` with a `Next:` step.

The guard's output is passed through unchanged. If it prints nothing (`python3` is not on `PATH`, or `lcb.py` fails before it can answer), the hook prints the same fail-closed decision instead of an empty reply.

The commands do not use `$PLUGIN_ROOT`, because `agy plugin validate --strict` warns on it.

## Trusted project root

Antigravity passes no verified variable that names the workspace's repository, so the hook commands use the default: the repository comes from the payload's `cwd`. A host that can supply a trusted absolute project root should add `--project-root <absolute repository root>` to the `guard` invocation in both commands of `hooks.json` (after `--mode hook-pretool` / `--mode hook-stop`). The guard then takes the repository from that directory wherever the payload's `cwd` sits — a `cwd` outside every repository no longer silently guards nothing — and a misconfigured root (not a directory, or in no repository while `cwd` is in an lcb work tree) fails with the hook's typed denial (`invalid_project_root` / `project_not_a_repo`) instead of falling back. Never point `--project-root` at a directory the agent can create or rewrite; it is trusted exactly like Claude Code's `$CLAUDE_PROJECT_DIR`.

## Mandatory committed policy (`--require-policy`)

By default a repository without `.lcb/scope.json` and without a committed `.lcb-policy.json` stays pass-through (the frozen default). A host that wants to enroll its workspace in mandatory committed policy adds `--require-policy` to the `guard` invocation in both commands of `hooks.json` (alongside `--project-root`, which is how the guard knows which repository to read the policy from). The flag comes only from the trusted host invocation: no hook payload or environment variable the agent controls can select or cancel it. With the flag set and no valid `.lcb-policy.json` committed at `HEAD`, every `PreToolUse` call is denied and `Stop` blocks (`missing_policy`; a malformed committed policy is `invalid_policy`) — the working-tree `.lcb-policy.json` is never read, so an uncommitted policy file does not satisfy enrollment. Install lcb normally and leave the flag off to keep the default.

## Limits

- Whether Antigravity runs hook commands through a POSIX shell was last checked with `agy` 1.5.18; the resolution chain needs one.
- A deny with no resolvable lcb also blocks edits in workspaces that lcb does not manage. Install the plugin only where `LCB_ROOT` is set.
- A hook that Antigravity kills at its `timeout` prints nothing; the hook cannot answer for that case.
