# OpenCode Adapter (Native Plugin + Single-Source Skills)

Status: **unverified** for the interactive plugin. The headless driver is the verified OpenCode route.

- **Verified (headless):** `scripts/lib/opencode.py` drives OpenCode `2.4.3` over its HTTP API (`/api/session`) for `run drive` and review waves. It ships in every bundle and does not use this plugin.
- **Unverified (interactive plugin):** `index.mjs` was written for OpenCode `1.19.3`. OpenCode `2.4.3` does not load it: as a file path it reports `configured plugin path must be a directory`, and as a directory `Plugin must export a default definition with an id and an effect or setup function`. `tool.execute.before` never registers, so an interactive 2.x session has no lcb guard. `pack --target opencode` therefore needs `--allow-unverified` and records `verification_status: "unverified"`.

## Overview

Thin native OpenCode `1.19.3` plugin adapter referencing canonical `../../skills/` and `../../scripts/lcb.py` with zero copied skills and zero npm dependencies. Registers single-source skills, `external_directory` allow rules, `LCB_ROOT`/`LCB_BIN` shell environment variables, and `PreToolUse` / `session.idle` guard enforcement.

## Interface

- **Plugin factory (`index.mjs`):** `[adapters/opencode/index.mjs:lcbOpenCodePlugin]` (`export default async function lcbOpenCodePlugin(ctx = {}, options = {})`) accepts optional `options.lcbCliPath` (defaulting to `[adapters/opencode/index.mjs:LCB_CLI_PATH]`) and returns the OpenCode hook object containing:
  - `config(cfg)`: registers `[adapters/opencode/index.mjs:SKILLS_DIR]` in `cfg.skills.paths` and configures `cfg.permission.external_directory` rules for `[adapters/opencode/index.mjs:SCRIPTS_DIR]` and `[adapters/opencode/index.mjs:SKILLS_DIR]`.
  - `"shell.env"`: injects `LCB_ROOT` (`[adapters/opencode/index.mjs:PACKAGE_ROOT]`) and `LCB_BIN` (`cliPath`) into `output.env`.
  - `"tool.execute.before"`: enforces `guard --mode hook-opencode-pretool` via `[adapters/opencode/index.mjs:runGuard]` for tools in `[adapters/opencode/index.mjs:GUARDED_TOOLS]`.
  - `event`: listens for `"session.idle"` events, invokes `guard --mode hook-opencode-stop`, and triggers `ctx.client.session.prompt` on `"block"`.
- **Internal helpers (`index.mjs`):** `[adapters/opencode/index.mjs:ADAPTER_DIR]`, `[adapters/opencode/index.mjs:PACKAGE_ROOT]`, `[adapters/opencode/index.mjs:SKILLS_DIR]` (uses `<PACKAGE_ROOT>/skills` if present, else falls back to `<ADAPTER_DIR>/skills`), `[adapters/opencode/index.mjs:SCRIPTS_DIR]`, `[adapters/opencode/index.mjs:LCB_CLI_PATH]`, `[adapters/opencode/index.mjs:GUARDED_TOOLS]`, `[adapters/opencode/index.mjs:isGuarded]`, `[adapters/opencode/index.mjs:runGuard]`.
- **OpenCode & NPM manifests:**
  - `opencode.json`: declares `[adapters/opencode/opencode.json:$schema]`, `[adapters/opencode/opencode.json:plugin]` (`["./index.mjs"]` at repo adapter root, rewritten by `lcb.py pack` to `["./adapters/opencode/index.mjs"]` in packed bundles), and `[adapters/opencode/opencode.json:skills.paths]` (`["../../skills"]`, rewritten to `["./skills"]`).
  - `package.json`: declares `[adapters/opencode/package.json:name]` (`"lcb-opencode"`), `[adapters/opencode/package.json:version]` (`"0.1.0"`), `[adapters/opencode/package.json:description]`, `[adapters/opencode/package.json:type]` (`"module"`), `[adapters/opencode/package.json:main]` (`"index.mjs"`), and `[adapters/opencode/package.json:license]` (`"Apache-2.0"`).

## Invariants

- **Single default export contract:** `index.mjs` exports only `default` (`[adapters/opencode/index.mjs:lcbOpenCodePlugin]`) so OpenCode's plugin loader (`bx`) finds only functions on module exports, with zero npm dependencies and zero forked `SKILL.md` files.
- `[adapters/opencode/index.mjs:isGuarded]` looks for an entry at `.lcb/scope.json` from the working directory up to the nearest repository root. At that root it also checks `.lcb-policy.json` and `<git-dir>/lcb`. With any of these markers, the plugin calls `guard` once per guarded tool call and once per `session.idle`. With none, it skips Python. An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs, and `guard`, not the adapter, decides.
- **Fail-closed guard wrapper & narrow permissions:** `[adapters/opencode/index.mjs:runGuard]` invokes `python3` with a `15000` ms timeout; on non-zero exit it attempts to parse trimmed `err.stdout` (when starting with `{`) for a string `decision` before failing closed with `{ decision: "deny", ... }` on execution error or malformed output; `"tool.execute.before"` throws `Error` whenever `res.decision !== "allow"`. `config(cfg)` skips `cfg.permission` updates if string-typed, preserves existing `cfg.permission.external_directory` rules atop `"*": "ask"`, and allows `${SCRIPTS_DIR}/*`, `${SCRIPTS_DIR}/**`, `${SKILLS_DIR}/*`, and `${SKILLS_DIR}/**`.
- **Trusted project root:** when the host context names the worktree it started the session in (`ctx.worktree`), `[adapters/opencode/index.mjs:runGuard]` passes it to the guard as `--project-root` on both `hook-opencode-pretool` and `hook-opencode-stop`. The guard then takes the repository from that directory (exactly as `hook-claude-*` modes take it from `$CLAUDE_PROJECT_DIR`), and the payload's `cwd` (`ctx.directory`) only resolves relative paths, so a repository the agent made under `cwd` is never used. A `ctx.worktree` that names no directory, or a directory in no git repository while `cwd` is in an lcb work tree, is a typed refusal (`invalid_project_root` / `project_not_a_repo`); it never silently falls back to `cwd` or the install path. Without `ctx.worktree` the default stays: the repository comes from the payload's `cwd`.
- **Stop loop guard:** `event` derives `sessionID` from `event?.properties?.sessionID || event?.sessionID || "default"`, tracks it in a per-instance `stopNotified` `Set`, passes `continuationActive: stopNotified.has(sessionID)` to `hook-opencode-stop`, adds `sessionID` on `"block"`, clears it otherwise, and prompts only when `ctx?.client?.session?.prompt` is a function and `sessionID !== "default"`.

## Side Effects

- **In-place OpenCode object mutations:** `config(cfg)` mutates `cfg.skills.paths` and `cfg.permission.external_directory`; `"shell.env"` mutates `output.env`; `event` mutates its internal `stopNotified` `Set`.
- **Filesystem probes & subprocesses:** `[adapters/opencode/index.mjs:SKILLS_DIR]` checks for the skills directory. `[adapters/opencode/index.mjs:isGuarded]` uses filesystem metadata to find markers and resolves the Git directory for linked worktrees; `[adapters/opencode/index.mjs:runGuard]` executes `python3 <cliPath> guard --mode hook-opencode-pretool|hook-opencode-stop` synchronously via `execFileSync`; `event` calls `ctx.client.session.prompt` on blocked stop events (ignoring rejections); `"tool.execute.before"` throws `Error` to abort blocked tool calls.

## Verification

- Run adapter parity and E2E runtime tests: `HOME=$(mktemp -d) pytest -v tests/unit/test_adapter_parity.py tests/unit/test_verify_guard.py`
- Pack and inspect live with OpenCode `1.19.3` (the plugin does not load on 2.x):

```bash
python3 scripts/lcb.py pack --target opencode --format dir --output /tmp/lcb-oc --allow-unverified
(cd /tmp/lcb-oc && HOME=$(mktemp -d) opencode debug config && opencode debug skill)
```
