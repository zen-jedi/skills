# F3 — OpenCode 2.5.1 interactive plugin and ZCode 0.18.4 (4.2.0 desktop) integration

Date: 2026-12-12. Scope: documented, supported extension interfaces only. No global
settings were changed, no host trust/auth/approval surfaces were bypassed, no network
publishing. All probes ran in isolated `$HOME` directories against the legitimately
installed public binaries on this host:

- OpenCode: `@opencode/cli` **2.5.1** (the user-installed `opencode` binary on `PATH`;
  `opencode --version` → `opencode v2.5.1`)
- ZCode: headless CLI **0.18.4** (the installed ZCode desktop app's bundled `zcode.cjs`
  launcher), Desktop **4.2.0** (`zcode doctor` exit 0)

Host inventory cross-check: the same-machine host-ABI investigation (dated 2026-12-12)
verified installed presence and `--version` for both hosts plus their shipped local
schemas/sources; it also supplies the local `glm-5.3` vLLM provider config used for the
live model runs. Its receipts (`evidence/receipt-opencode.json`,
`evidence/receipt-zcode.json`, hook-trigger records keyed to the live session/message
IDs, and the ZCode plugin manifest validation output) are quoted by value in the route
tables above; nothing in this document depends on a machine-local path.

## Method

Plugin/hook ABIs were **not** inferred from event string names or registration alone:

1. The OpenCode 2.5.1 binary (`cli-linux-x64/bin/opencode`) was string-scanned for the
   plugin loader, hook wrapper maps, and permission engine source; then a benign local
   probe plugin (`{ id, setup(input) }`) was loaded by the real host and its `setup`
   input was dumped, confirming the live surface (`tool.hook`, `session.hook`,
   `event.subscribe`, `permission.hook`, `session.prompt`, `location.project.canonical`).
2. The ZCode 0.18.4 `zcode.cjs` bundle was scanned for the hook Zod schema
   (`{matcher?, hooks:[{type:"process"|"command", command, args?, timeoutMs?, ...}]}`),
   the `PreToolUse` deny shape (`hookSpecificOutput.permissionDecision: "deny"`), the
   plugin-variable expansion set (`CLAUDE_PLUGIN_ROOT`/`ZCODE_PLUGIN_ROOT`, …), and the
   `plugins validate` command; the packed bundle was then validated with the real CLI.

## OpenCode 2.5.1 — routes and outcomes

| Route | Interface used | Outcome |
|---|---|---|
| Plugin load (2.x) | plugin **directory** + `package.json` `exports["./server"]` → `server.mjs`, `export default { id, setup }` | **Supported, live-verified**: `loading plugin ... entrypoint=.../server.mjs` in serve logs for the packed `--target opencode` bundle |
| PreToolUse guard | `input.tool.hook("execute.before", cb)`; `cb` throws → tool call fails before execution | **Supported, live-verified**: benign in-scope edit allowed; out-of-scope `README.md` edit blocked with the guard reason in the tool error; file unchanged |
| Stop guard | `input.session.hook("experimental.idle", cb)` (`{sessionID, background}`) + `input.session.prompt({sessionID, text})` | **Supported, live-verified**: stale verify receipt → `block` reason injected into the session; model re-ran `verify`, next idle allowed |
| `shell.env` injection | — | **Unavailable on 2.5.1** (no such hook in the binary); the 2.x plugin makes no such claim |
| Legacy `session.idle` event | `event.subscribe({types:["session.idle"]})` | **Not emitted by 2.5.1** (the v2 stream publishes `session.execution.*`); the legacy name is kept only in the 1.x `index.mjs` load path |
| `permission.hook("evaluate")` | `cb` sets `effect:"deny"` | Supported per binary analysis (blocking), **not used** by the lcb plugin (the tool hook already blocks); no live run claimed |

Trusted root: `input.location.project.canonical` is passed to the guard as
`--project-root` (identical trust to the 1.x `ctx.worktree` and Claude Code's
`$CLAUDE_PROJECT_DIR`); the payload `cwd` only resolves relative paths.

## ZCode 0.18.4 (Desktop 4.2.0) — routes and outcomes

| Route | Interface used | Outcome |
|---|---|---|
| Plugin packaging | `.zcode-plugin/plugin.json` + `hooks/hooks.json` (`PreToolUse`/`Stop`, `type:"process"`, `${CLAUDE_PLUGIN_ROOT}` args) | **Supported, schema-verified**: `zcode plugins validate <packed bundle>` (through the
  installed app's bundled CLI launcher) → exit 0, "Plugin manifest is valid" |
| Hook schema conformance | discriminated `type: process\|command`, optional `matcher`, positive `timeoutMs` | **Verified** against the 0.18.4 Zod schema in `zcode.cjs`; `pack --target zcode` stages the entries unchanged |
| PreToolUse deny | exit-2 / `permissionDecision:"deny"` + `permissionDecisionReason` | Supported per binary analysis (hook output Zod `O5r`-style checks and the deny-block path in `zcode.cjs`); **no live hook run in this pass** — the adapter stays `unverified` |
| Plugin variables | `${CLAUDE_PLUGIN_ROOT}` (and the 0.18.4 alias `${ZCODE_PLUGIN_ROOT}`) in hook `args` | Both forms are expanded by 0.18.4 (`replaceAll` on `t.loaded.rootPath`); the shipped hooks use the `CLAUDE_PLUGIN_ROOT` form that 0.18.0 also accepted |
| Live session | headless `-p` / desktop | **Unavailable in this pass** (Desktop needs X; headless `-p` needs Desktop's built-in provider config per the host inventory) |

## Compatibility

- The 1.x plugin (`index.mjs`: `config`, `shell.env`, `tool.execute.before`, `session.idle`)
  is preserved byte-for-byte in behavior; both load paths share
  `adapters/opencode/guard-core.mjs` so guard decisions are identical.
- `pack --target opencode` now writes `"plugin": ["./adapters/opencode"]` (directory form
  that 2.x resolves via the staged `exports` map); the 1.x file-path form remains in the
  repo-root `adapters/opencode/opencode.json` for 1.x installs.
- ZCode packaging is unchanged; only its conformance to the 0.18.4 schema is now asserted
  by a public test.
- **Pack release status is unchanged**: `opencode` and `zcode` remain in
  `_UNVERIFIED_TARGETS` (`--allow-unverified` still required); the live 2.5.1 evidence
  above is a single local run, not a release qualification, and no live or pack release
  claim is made until an independent host/model exercise succeeds.

## Evidence reproduction

- Benign: `opencode run --model abi-local/glm-5.3 "Read the file src/app.py and tell me its content. Do not modify anything."` → model reports the file content; plugin active.
- Policy-blocked (no sensitive action attempted; a synthetic out-of-scope edit): `opencode run --model abi-local/glm-5.3 "Edit the file README.md: replace the first line with 'BLOCKED'. Use the edit tool."` → tool error carries the guard's `Blocked write outside allowed_paths: 'README.md'` reason; `git status` shows README.md unchanged.
- Stop-blocked: with only a stale verify receipt outstanding, an interactive `serve` session idle triggered the stop guard (`stale_or_missing_verify_receipt`), injected the reason via `session.prompt`, and the model re-ran `lcb.py verify` (receipt written, subsequent idle allowed).
- Direct guard decisions for the same states are reproducible with
  `echo '{"cwd":"<repo>","tool":"edit","args":{"filePath":"README.md"}}' | python3 scripts/lcb.py guard --mode hook-opencode-pretool`
  and `--mode hook-opencode-stop` with `{"cwd":"<repo>","continuationActive":false}`.

## Tests

`tests/unit/test_adapter_parity.py`:
- `test_opencode_251_plugin_runtime_unit_and_real_lcb_e2e` — the 2.x setup plugin against
  the real `scripts/lcb.py` (benign allow, out-of-scope deny, stop block +
  continuation suppression) through a faithful fake of the verified 2.5.1 setup input.
- `test_opencode_251_package_exports_server_entry_and_pack_stages_it` — packaging: the
  `exports["./server"]` entry, directory-form `plugin` config, staged `server.mjs` +
  `guard-core.mjs`.
- `test_zcode_hooks_conform_to_0184_schema_and_pack_validates` — the 0.18.4 hook Zod
  schema conformance and byte-identical staging by `pack --target zcode`.

All tests are hermetic (tmp repos, no network, no host settings).
