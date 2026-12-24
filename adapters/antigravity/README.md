# Antigravity Adapter

Status: **probed** (first-class host, owner decision D4). `pack --target antigravity` stages `hooks.json` at the bundle root next to `scripts/lcb.py`.

## How the hooks find lcb

In agy 1.6.0 the hook working directory was the installed plugin directory. The event's `cwd` identified the foreign Git project. Both commands (`guard --mode hook-pretool` on `PreToolUse` and `guard --mode hook-stop` on `Stop`) resolve the guard in this order.

1. When `LCB_ROOT` is set, use `$LCB_ROOT/scripts/lcb.py`. Set it to the absolute path of the installed bundle directory. A relative or missing root prevents trying a different copy.
2. Otherwise use `./scripts/lcb.py` in the hook working directory. Set `LCB_ROOT` explicitly on hosts where that directory can be the project.
3. If neither path works or the guard gives no reply, `PreToolUse` denies and the first `Stop` asks the agent to continue. Both include the cause and a `Next:` step naming `LCB_ROOT`.

A nonempty guard reply always takes precedence. With no reply, a repeated `Stop` returns exactly `{"decision": "allow"}` only when the remaining stdin confirms the top-level JSON boolean `continuationActive` is true. This ends the turn after one warning. If the guard consumed the payload or the fallback cannot confirm the flag, it repeats the warning. A release does not certify the project or enable writes.

The fallback runs without Python. Its `sed -E` program recognizes the host's literal field names. It reserves its own markers, masks escapes and converts complete strings to `K` (the repeat key) or `S` (another string) before removing whitespace. It marks true as `T` and other scalars as `V`, folds nested arrays and objects to `V`, then requires one `K:T` member in the outer object. Escaped field names, duplicate repeat fields, missing tools and unrecognized input keep the warning. Payload text is never executed.

The commands do not use `$PLUGIN_ROOT`, because `agy plugin validate --strict` warns on it.

## Trusted project root

Antigravity passes no verified variable that names the workspace's repository, so the hook commands use the default: the repository comes from the payload's `cwd`. A host that can supply a trusted absolute project root should add `--project-root <absolute repository root>` to the `guard` invocation in both commands of `hooks.json` (after `--mode hook-pretool` / `--mode hook-stop`). The guard then takes the repository from that directory wherever the payload's `cwd` sits — a `cwd` outside every repository no longer silently guards nothing — and a misconfigured root (not a directory, or in no repository while `cwd` is in an lcb work tree) fails with the hook's typed denial (`invalid_project_root` / `project_not_a_repo`) instead of falling back. Never point `--project-root` at a directory the agent can create or rewrite; it is trusted exactly like Claude Code's `$CLAUDE_PROJECT_DIR`.

## Mandatory committed policy (`--require-policy`)

By default a repository without `.lcb/scope.json` and without a committed `.lcb-policy.json` stays pass-through (the frozen default). A host that wants to enroll its workspace in mandatory committed policy adds `--require-policy` to the `guard` invocation in both commands of `hooks.json` (alongside `--project-root`, which is how the guard knows which repository to read the policy from). The flag comes only from the trusted host invocation: no hook payload or environment variable the agent controls can select or cancel it. With the flag set and no valid `.lcb-policy.json` committed at `HEAD`, every `PreToolUse` call is denied and `Stop` blocks (`missing_policy`; a malformed committed policy is `invalid_policy`) — the working-tree `.lcb-policy.json` is never read, so an uncommitted policy file does not satisfy enrollment. Install lcb normally and leave the flag off to keep the default.

## Limits

- Whether Antigravity runs hook commands through a POSIX shell was last checked with `agy` 1.5.18; the resolution chain needs one.
- A deny with no resolvable lcb also blocks edits in workspaces that lcb does not manage. Install the plugin only where `LCB_ROOT` is set.
- A hook that Antigravity kills at its `timeout` prints nothing; the hook cannot answer for that case.

## Generated files

The [scope][output:.lcb/scope.json] schema describes this worktree output.

[output:.lcb/scope.json]: ../../schemas/scope.schema.json
