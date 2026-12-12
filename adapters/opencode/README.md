# OpenCode Adapter (Native Plugins + Single-Source Skills)

Status:
- **Verified headless driver:** `scripts/lib/opencode.py` drives OpenCode `2.4.3` over its HTTP API (`/api/session`) for `run drive` and review waves. It ships in every bundle and does not use these plugins.
- **Live-probed 2.x plugin (`server.mjs`):** loads and enforces the guard on OpenCode **2.5.1** (the installed `@opencode/cli` nvm-global binary). Evidence (2026-12-12, isolated `$HOME`, local vLLM `glm-5.3` provider, no external network):
  - `opencode --print-logs serve` logs `loading plugin id=.../adapters/opencode entrypoint=.../adapters/opencode/server.mjs` for a packed `--target opencode` bundle configured as `"plugin": ["./adapters/opencode"]`.
  - **Benign route:** `opencode run --model abi-local/glm-5.3 "Read src/app.py ..."` completed normally with the plugin active and a real scope (`.lcb/scope.json`) in place.
  - **Policy-blocked PreToolUse:** `opencode run ... "Edit README.md ..."` — the model's `edit` call failed with the guard's exact reason (`Blocked write outside allowed_paths: 'README.md' ...`) surfaced in the tool error; `README.md` stayed unchanged.
  - **Policy-blocked Stop:** with only a stale/missing verify receipt outstanding, an interactive `serve` session's `experimental.idle` hook ran the stop guard (`block` with `stale_or_missing_verify_receipt`) and injected the reason into the same session via `session.prompt`; the model re-ran `lcb.py verify`, wrote `.lcb/verify_receipt.json`, and the next idle allowed.
  - No live run of an independent host/model beyond this single local provider has been performed; **no release or pack status change is claimed from it** (the `opencode` pack target still requires `--allow-unverified` and records `verification_status: "unverified"`).
- **Legacy 1.x load path (`index.mjs`):** written for OpenCode `1.19.3` (`config` + `shell.env` + `tool.execute.before` + `session.idle`). OpenCode 2.x does not load it: 2.x resolves plugin *directories* via package `exports` (or `./server.<ext>`) and requires `export default { id, setup(input) }`, so the file-path plugin entry fails (`configured plugin path must be a directory` / `Plugin must export a default definition...`). It is kept for 1.x compatibility only.

## Verified OpenCode 2.5.1 plugin ABI (from the installed binary + live runs)

- **Loading:** a `plugin` config entry must name a *directory*; the entrypoint resolves via the directory `package.json` `exports` (e.g. `"./server": "./server.mjs"`) or falls back to `./server.<ext>` / `./index.<ext>` (package `main` is **not** used). The module's default export must be `{ id: string, setup(input) }` (an `effect` function is the alternative).
- **`input.tool.hook(name, cb)`** with `name === "execute.before"`: `cb(call)` receives `{ tool, input, info?, sessionID, agent, messageID, id, codemode }`. The host awaits the hook before dispatching the tool; **a thrown error from `cb` fails the tool call before execution** (blocking). `"execute.after"` receives the completed/errored call.
- **`input.session.hook(name, cb)`**: names observed in the binary are `context`, `compaction`, `generate`, `prompt`, `fork`, `retry`, `title`, `model.request`, `http.request`, `http.response`, `experimental.idle`, `experimental.model.resolve`, `experimental.ws.handshake`. The 2.x stop surface is **`"experimental.idle"`** with payload `{ sessionID, background }` (the legacy `session.idle` *event* is not emitted by 2.5.1).
- **`input.event.subscribe({ types })`**: returns an **async iterable** of host events (2nd argument is an options object with `signal`, not a callback). The v2 event stream publishes `session.execution.started/succeeded/failed/interrupted`, `session.step.*`, `session.text.*`, etc.
- **`input.session.prompt({ sessionID, text })`**: adds a user message to a session and runs it (`text` is the only required payload field).
- **`input.location`**: `{ directory, workspaceID, project: { id, directory, canonical } }`. `project.canonical` is the repository root OpenCode resolved for the session and is the trusted `--project-root` passed to the guard; `directory` only resolves relative paths.
- **`input.permission.hook("evaluate", cb)`**: `cb(request)` receives `{ sessionID, agent, action, resources, metadata, source, effect }`; setting `effect: "deny"` (plus `message`) blocks the action. The lcb plugin does not use it (the tool hook already blocks), but it is a supported blocking callback on this host.
- **No `shell.env` hook exists in 2.5.1** (the 1.x `shell.env` surface is absent); the 2.x plugin therefore does not claim to inject `LCB_ROOT`/`LCB_BIN`.

## Overview

Thin native OpenCode plugin adapter referencing canonical `../../skills/` and `../../scripts/lcb.py` with zero copied skills and zero npm dependencies. An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs, and `guard`, not the adapter, decides.

Both load paths share `[adapters/opencode/guard-core.mjs]` so `1.x` and `2.x` enforce the exact same `scripts/lcb.py guard` decisions:

- `adapters/opencode/server.mjs` (`export default { id: "lcb", setup(input) }`) — the 2.x plugin: `tool.hook("execute.before")` PreToolUse guard, `session.hook("experimental.idle")` stop guard with `session.prompt` continuation, trusted `--project-root` from `input.location.project.canonical`.
- `adapters/opencode/index.mjs` (`export default async function lcbOpenCodePlugin(ctx, options)`) — the 1.x hook-object load path (`config`, `"shell.env"`, `"tool.execute.before"`, `session.idle` `event`), unchanged behavior; it re-exports the shared helper `[adapters/opencode/index.mjs:isGuarded]` (`guard-core.mjs`'s `isGuarded`, one implementation for both load paths) so consumers importing the 1.x entry get the same probe: `.lcb/scope.json`, a committed `.lcb-policy.json` (policy-only repos invoke the guard), or `<git-dir>/lcb`.

## Interface

- **Shared guard core (`guard-core.mjs`):** `openCodeGuardCore({ options, projectRoot, baseCwd })` accepts `options.lcbCliPath` (an absolute path to `scripts/lcb.py`, used by packed bundles), returns `{ cliPath, projectRoot, baseCwd, isGuarded, runGuard(mode, payload) }` where `runGuard` execs `python3 <cliPath> guard --mode ... [--project-root <root>]` (15000 ms timeout, fail-closed deny on error or malformed output). `isGuarded(dir)` walks up to the nearest repository root looking for `.lcb/scope.json`, `.lcb-policy.json`, or `<git-dir>/lcb` (triage record; a missing scope file at a recorded root is a stop, not "no scope").
- **2.x plugin (`server.mjs`):** `setup(input)` registers `tool.hook("execute.before", cb)` for tools in `GUARDED_TOOLS` (`write`, `edit`, `apply_patch`, `applypatch`, `patch`, `multiedit`, `notebook_edit`, `notebookedit`, `bash`, `run_command`, `shell`), `session.hook("experimental.idle", cb)` for the stop guard with a per-session `stopNotified` continuation set, and prompts via `input.session.prompt` on block (rejections swallowed).
- **1.x plugin (`index.mjs`):** unchanged from the 1.19.3 adapter; see git history for its hook contract.
- **Manifests:**
  - `opencode.json`: `"plugin": ["./index.mjs"]` at the repo adapter root (1.x file path; **2.x hosts must use the directory form**, which `lcb.py pack` writes as `["./adapters/opencode"]` in packed bundles), `skills.paths: ["../../skills"]` (rewritten to `["./skills"]` when packed).
  - `package.json`: `"type": "module"`, `"main": "index.mjs"` (1.x fallback), `"exports": { ".": "./index.mjs", "./server": "./server.mjs" }` so a 2.x host loading the adapter *directory* resolves the setup plugin.

## Invariants

- **Fail-closed guard wrapper:** `runGuard` parses guard stdout for a string `decision` and fails closed (`deny` + reason) on non-zero exit without JSON, malformed output, or execution error; both plugins throw out of the blocking hook whenever `decision !== "allow"`.
- **Trusted project root:** the 2.x plugin passes `input.location.project.canonical` as `--project-root` (exactly like the 1.x `ctx.worktree`), so the repository comes from the host-resolved session root, never from the payload `cwd`. A misconfigured root is a typed refusal (`invalid_project_root` / `project_not_a_repo`), never a silent fallback.
- **No unverified claims:** the 2.x plugin registers only hooks verified against the installed 2.5.1 binary; `execute.after` is deliberately not registered (no post-check exists), and `shell.env` injection is not claimed on 2.x.

## Side Effects

- **Subprocesses:** `runGuard` executes `python3 <cliPath> guard --mode hook-opencode-pretool|hook-opencode-stop` synchronously via `execFileSync`; the 2.x stop path calls `input.session.prompt` on block (rejections ignored).
- **In-memory state:** per-instance `stopNotified` `Set`s on both load paths.
- **Filesystem probes:** `isGuarded` uses `lstat`/`readFile` metadata only.

## Verification

- Run adapter parity and plugin runtime tests (both load paths):
  `HOME=$(mktemp -d) pytest -v tests/unit/test_adapter_parity.py`
- Live 2.5.1 exercise (needs the nvm-global `opencode` 2.5.1 and a local provider):

```bash
python3 scripts/lcb.py pack --target opencode --format dir --output /tmp/lcb-oc --allow-unverified
cd /tmp/lcb-oc && git init -q . && git add -A && git -c user.email=a@b -c user.name=a commit -qm init
# scope + opencode.json with "plugin": ["./adapters/opencode"], then:
HOME=$(mktemp -d) opencode run --model <provider/model> "Read src/... "        # benign
HOME=$(mktemp -d) opencode run --model <provider/model> "Edit README.md ..."   # policy-blocked
```

Live evidence captured on 2026-12-12 is recorded in `docs/F3-INTEGRATION.md`.
