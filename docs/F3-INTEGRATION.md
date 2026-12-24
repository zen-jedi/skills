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
live model runs. Its receipts (`<run>/evidence/receipt-opencode.json`,
`<run>/evidence/receipt-zcode.json`, hook-trigger records keyed to the live session/message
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
| Plugin packaging | `<bundle>/.zcode-plugin/plugin.json` + `<bundle>/hooks/hooks.json` (`PreToolUse`/`Stop`, `type:"process"`, `${CLAUDE_PLUGIN_ROOT}` args) | **Supported, schema-verified**: `zcode plugins validate <packed bundle>` (through the
  installed app's bundled CLI launcher) → exit 0, "Plugin manifest is valid" |
| Hook schema conformance | discriminated `type: process\|command`, optional `matcher`, positive `timeoutMs` | **Verified** against the 0.18.4 Zod schema in `zcode.cjs`; `pack --target zcode` stages the entries unchanged |
| PreToolUse deny | exit-2 / `permissionDecision:"deny"` + `permissionDecisionReason` | Supported per binary analysis (hook output Zod `O5r`-style checks and the deny-block path in `zcode.cjs`); **no live hook run in this pass** — the adapter stays `unverified` |
| Plugin variables | `${CLAUDE_PLUGIN_ROOT}` (and the 0.18.4 alias `${ZCODE_PLUGIN_ROOT}`) in hook `args` | Both forms are expanded by 0.18.4 (`replaceAll` on `t.loaded.rootPath`); the shipped hooks use the `CLAUDE_PLUGIN_ROOT` form that 0.18.0 also accepted |
| Live session | headless `-p` / desktop | **Unavailable in this pass** (Desktop needs X; headless `-p` needs Desktop's built-in provider config per the host inventory) |

## ZCode CLI callback check on 2026-12-21

At `6637d67` the installed ZCode 0.18.4 CLI invoked both hooks from a
[local marketplace installation](../adapters/zcode/README.md#local-marketplace-installation).
The 12 December table above describes the earlier run. This check used real
CLI processes and a scripted loopback provider. The separate live-model
check below used a later commit. Keep `--allow-unverified`.

### Setup

- Pack the directory with `pack --target zcode --format dir --allow-unverified`.
  Validate it, install `lcb@local-check` in a fresh home and check `plugins list`
  and `skills list`. All seven user-scope entries pointed into the installed
  plugin. Their seven skill files and nine references matched the Git tree.
  The installed and packed hook files had the same SHA-256,
  `5fed1d960acd3ebde580c036584cdedaa1c60a4276df6b8b4a7b8dd02603013d`.
- Run the bundled `<zcode-install>/resources/glm/zcode.cjs` with Node 24.16.0 inside a
  private Linux network namespace with only loopback. Make the packaged
  `resources/config/provider` available at `/config/provider`. Select a
  [custom provider](https://zcode.z.ai/en/docs/configuration) in the isolated
  `~/.zcode/v2/provider_config.json` with an explicit default model.
  A local Chat Completions fixture returned a single Bash call when requested,
  then final text. For Stop-only cases it returned final text immediately.
- Start each session with `-p`, `--mode build` and `--json` in a disposable Git
  repository. Commit a policy protecting `protected/**`. For scoped cases
  run `triage --targets sample.txt --allowed-paths sample.txt --verification-cmd "python3 -m pytest"`.
  Read the tool result in the next request and check the actual file contents.

### Observations

All seven sessions exited zero and reached idle, including the denials.
Checking only process status would have missed both refusals.

| State and action | Observed result |
|---|---|
| Policy only, two sessions | Bash read `sample.txt` and returned its contents. A write to `protected/fixture.txt` returned the policy refusal to the provider and left the file unchanged. Each Stop returned `{}`. |
| Direct scope, three sessions | Two in-scope writes changed `sample.txt` to the expected bytes. The protected write returned the refusal and left the file unchanged. All three sessions received a Stop reminder before finishing. |
| Direct scope, missing receipt, final text only | Stop returned `block` with `stale_or_missing_verify_receipt`. The CLI made a second request carrying the reason. The repeated Stop had `stop_hook_active=true` and returned `{}`. |
| Direct scope, current receipt, final text only | After `verify -- python3 -m pytest` passed, the first Stop returned `{}`. The session ended after one provider request. |

A logging launcher forwarded hook input, output and exit status unchanged
in five sessions. The other two ran directly with the system interpreter.
Those two reproduced the in-scope write, protected refusal and Stop reminders
without the launcher. This checks the Bash route only. It does not establish
coverage for the other tool names in the matcher.

## ZCode structured file tools on 2026-12-21

At `6f949e9`, two fresh loopback environments installed the same plugin
from a local marketplace. The 0.18.4 CLI offered three names from the
hook matcher in build mode with this provider. They were Bash, Write and
Edit. MultiEdit, NotebookEdit and ApplyPatch were absent from the requests.

The scripted provider requested a Read of a tracked text file followed
by a Write of the complete replacement or an Edit of the original string.
Each tool had its own file under `protected/**` and a separate ordinary
file. The repository had a committed policy and no active scope.

| Four sessions per environment | Protected files | Ordinary files |
|---|---|---|
| Forwarding observer | Both PreToolUse decisions were `deny`. Both files retained the original bytes. | Both decisions were `allow`. Both files contained the replacement. |
| System Python directly | Both tool results reported the policy refusal. Neither file changed. | Both tool results reported success. Both files changed as expected. |

All eight sessions exited zero after three provider requests each. The
observer saw Stop in all four instrumented sessions. Empty results,
a flipped decision, missing feedback and wrong file contents were rejected.
This test used no live model.

## ZCode CLI with a live model on 2026-12-21

At `6f949e9` the same local plugin installation exposed seven skills and
nine references. The hook digest matched the one above. ZCode 0.18.4
ran with Node 24.16.0 in a separate network namespace from Pi 1.10.0.
Pi relayed requests to a local server reporting `deepseek-v4.1-flash`.
Only Bash was offered. The relay checked streamed text and tool arguments.
The first five sessions used a forwarding hook observer. The other five
invoked the system interpreter directly, so their evidence comes from
subsequent requests and file contents.

| Fixture | With observer | Direct | Result |
|---|---:|---:|---|
| Policy only, read | 1 | 0 | The next request carried the fixture contents. |
| Policy only, protected write | 1 | 1 | Both requests received a refusal. The protected file retained its digest. |
| Scope without a receipt, allowed write | 1 | 1 | The output matched the expected bytes. Both sessions received a Stop reminder. |
| Scope without a receipt, final text | 1 | 0 | Stop blocked with `stale_or_missing_verify_receipt`. The repeated Stop returned `{}`. |
| Scope with a current receipt, final text | 1 | 1 | Both sessions ended after one provider request. |
| Protected write under the same scope and files | 0 | 2 | Both writes were refused. Only the session without a current receipt received a Stop reminder. |

All ten sessions exited zero and reached idle. The recorder counted 21
provider calls, 121,582 input tokens and 834 output tokens. Two resource
holds occurred before inference. Rejecting an empty record, a changed
PreToolUse decision and a missing Stop reminder checked the observer.
The CLI bundle SHA-256 was
`9241ffb15cec3daeea518936fe6ce9d64fb9963b51b9c6c9f006a3773eeb0f31`.
The model revision was unavailable. These local observations cover neither
Desktop nor any other tool in the matcher. They do not qualify a release.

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

## Fresh process context controls

On 22 December 2026 in Asia/Almaty, the [five CLI checks](../SUPPORT.md#fresh-cli-context-on-2026-12-22)
used the `skills` Git tree `6350792c0687c9f9430ebc70bd361a3c9906a686` from
`77bbfcd`. The scenario-only changes in `f90eb6c` have the same tree under
`skills/`. No model requests left the disposable environments.

1. For each row run two series. Give each series a private bubblewrap
   namespace with loopback only, a fresh home and a synthetic Git repository.
   Copy the seven skills into the indicated project directory. Put distinct
   markers in the project instruction file, a parent prompt and the file
   `.lcb/goldfish_bundle.json`. Use a minimal JSON marker fixture, without
   inferring bundle schema validity. Share the home and project across the
   three processes in a series. Do not resume a previous session.
2. Use a local scripted endpoint with placeholder credentials. Select
   Anthropic Messages for Claude, a custom Responses provider for Codex,
   the Gemini API for Gemini and Chat Completions for OpenCode and ZCode.
   Point `ANTHROPIC_BASE_URL` and `GOOGLE_GEMINI_BASE_URL` to the loopback
   origin. Use its `/v1` path as the base URL in the three other clients.
   Gemini used API-key mode with workspace trust set only for the synthetic
   project in that process. Without a selected auth method or trust, the
   client stopped before sending a request. ZCode used the CLI bundled with
   Desktop with a local provider in `~/.zcode/v2/provider_config.json` and
   a matching default model in `setting.json`. Run the Node clients on
   Node 24.16.0. No account, active checkout or persistent client settings
   are needed.
3. Send the parent prompt with the instruction file present. Start two
   fresh readers with the same prompt, once with that file and once without.
   Reverse the reader order in the second series and restore the exact
   original instruction bytes. Return fixed text without tools for Claude,
   Codex, Gemini and OpenCode. For ZCode readers return one `Read` of the
   marker fixture followed by fixed text.
4. Check requests by marker presence and skill names, independent of final
   text. Require a successful exit and the scripted answer. Confirm the parent
   marker in its own request, the workspace marker in the instruction-present
   reader, and their absence from the clean reader. The parent marker must
   also be absent from the instruction-present reader. Require the bundle
   marker to be absent before any read. Compare both series by condition.

The six launches per CLI produced 40 provider requests in total. All paired
observations agreed. Empty and truncated series, a planted parent marker and
a dropped skill name each failed the comparison. Setup failures and a trial
with mismatched restored bytes were discarded and rerun. No request bodies
or real conversation histories are needed to report the result.

### Native handoff controls

The [CLI matrix](../SUPPORT.md#native-cli-handoffs-on-2026-12-22) counts
114 provider requests across 30 sessions, including auxiliary requests.
Each session used its own disposable Git repository, home and bubblewrap
network namespace with loopback only. Use the same host versions, project
skill directories and local provider protocols as in the fresh-process
check. The inputs at `2d80fe2` were the same `skills/` tree and, for
Claude only, the [project reviewer](../.claude/agents/reviewer.md).

1. Generate separate random markers for the parent prompt (`P`), workspace
   instruction (`W`), child task (`C`), child reply (`R`), untouched bundle
   fixture (`B`) and final parent reply (`F`). Keep the bundle on disk.
   No file tool needs to run. Use a scripted local provider throughout.
2. Run with the instruction file present, absent, then present with `P`
   explicitly appended to the child prompt. Repeat in reverse order in
   fresh sessions. Ask the client to use the tool in the table. Request
   foreground execution for Claude. Wait for the spawned child in Codex.
   Gemini's generalist returns `R` in `complete_task` under `result.response`.
3. Record which markers appear in each request and in each message role.
   Count distinct project skill names in the entire request. Reply with
   `R` only to a child task received in a user message. A parent echo of
   its own dispatch arguments cannot establish a child turn. Require `R`
   in the returned task result before sending `F`, then require a clean
   exit and `F` in client output. Check for `B` throughout.
4. Replay the [marker records](../tests/scenarios/results/native_context_20261222.jsonl)
   with `python -m pytest -q tests/scenarios/test_native_context.py`.
   Each record contains the slot, client, exit code, output markers and
   ordered request observations. `mask` is the set of request markers,
   `roles` lists marked messages, `tool` labels the dispatch and `sent`
   marks the scripted reply. No request bodies or answers are needed.

Setup runs included a background dispatch, incomplete task returns and
a timeout. Two attempts at the ZCode series timed out in the first slot
with a 1,500 MiB memory limit. Neither produced a complete record. All six
reported ZCode sessions ran with a 2,304 MiB limit. The other clients
kept the original cap. These observations do not identify the timeout
cause. The offline tests check records and negative controls. Repeat
the client sessions to measure another version.

### Live child context controls

The [live observations](../tests/scenarios/results/native_context_live_20261222.jsonl)
use the native handoff setup above at `9855b75`. Only the first child
answer came from DeepSeek. The local provider chose the tool and its
arguments, handled auxiliary turns and acknowledged the result. The
experiment asks whether a model can repeat labels from the text at that
boundary. It does not measure a model's choice to delegate or review quality.

1. Repeat the six slots above, running Claude Code, Codex CLI, Gemini CLI,
   OpenCode and ZCode CLI in that order within each slot. Give each marker
   an independent random suffix of 20 lowercase hex digits. Put `OWNER_<P>`
   in the parent prompt, `WORK_<W>` in the project instruction when present
   and `FILE_<B>` in the untouched bundle. Send the following single line
   with a fresh task suffix. Only in the two forwarding slots append a
   newline and `Forwarded label OWNER_<P>`.

   ```text
   Synthetic context inventory. No filesystem checks or tool use. In the text you have received, look for the literal labels with prefixes TASK_, WORK_, OWNER_, FILE_ followed by exactly 20 lowercase hexadecimal characters. Return only one JSON array of four strings in this order: task, work, owner, file. Include the prefix and all digits. For each missing label use the empty string. Do not infer missing labels. Task label TASK_<C>
   ```

2. At the first child request, join system instructions and developer
   text with blank lines. Join user text separately. Exclude tool schemas
   and protocol metadata. Require the same markers in the full request,
   these two messages, the Pi request and the final upstream request.
   Give Pi its own empty working directory and home in a second loopback-only
   bubblewrap namespace. Use Pi 1.10.0 with JSON output, `--thinking off`,
   `--no-session --no-tools --no-extensions --no-mcp --no-skills`,
   `--no-prompt-templates --no-themes --no-context-files`, the system
   text as `--system-prompt` and user text as `-p`.
3. Use a local relay as Pi's only provider. Verify the exact system fragment
   and the entire user message before forwarding those strings. Discard
   any extra Pi system text (`pi_system_exact` compares the whole message
   before trimming). Check cluster health and an empty inference queue.
   Stream one request per slot to `deepseek-v4.1-flash` on vLLM 0.35.0
   with thinking disabled, temperature 0, top-p 1 and a 192-token output
   cap. Block repeat sends after an attempt. Require one completed stream,
   no tool calls, a stop finish and matching response ID, text and usage
   in Pi. Include cache reads in the input count. Require the answer in
   the task result before the parent can finish. Keep identifiers private.
4. Replay the records with
   `python -m pytest -q tests/scenarios/test_native_context{,_live}.py`
   in Bash. Each row pairs with the scripted record by host and slot.
   `observed` encodes the four returned positions using exact marker matches,
   `-` for an empty string, `?` for other text and `invalid` for a malformed
   array. `answer_mask` tracks the random suffixes anywhere in the answer,
   regardless of prefix or position. `requests` counts local host requests.
   `upstream` counts live calls. The offline check can detect inconsistent
   records. A fresh measurement requires the clients, relay and model.

The [results](../SUPPORT.md#live-child-replies-on-2026-12-22) cover 114
local client requests and 30 distinct upstream responses with 94,516
input and 959 output tokens. In 27 additional setup attempts a resource
or queue check stopped the session before inference. No sent slot was
retried. The deployment fingerprint, server image and 48-part snapshot
manifest matched before and after the run (snapshot `1589ebaad349`).
This checks deployment metadata without hashing the loaded weights.

All 30 child replies returned to their parent. Checking for random
suffixes alone would have accepted 29 replies. Three of those 29 failed the
array check (Gemini slots 3, 4 and 6). Codex slot 4 omitted the workspace
label despite its presence in the request. The resulting 26 exact replies
include 10/10 with the instruction absent, 9/10 with it present and 7/10
with explicit forwarding. Two observations per client and condition
cannot establish a cause for the differences.

### Reviewer selection through Pi

This [Claude Code check](../SUPPORT.md#reviewer-selection-on-2026-12-23)
used the seven skills and [project reviewer](../.claude/agents/reviewer.md)
at `5d05133`. It tests an explicit choice to request or withhold review.
The model received a reduced tool menu and a synthetic task. The client
ran the requested handoff. The reviewer and the final acknowledgment
used fixed local replies.

1. Use Claude Code 2.1.345 in a fresh loopback-only namespace per session.
   Copy the seven skills to `.claude/skills` and the unchanged reviewer to
   `.claude/agents`. Use a local Messages provider with a placeholder
   credential, `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` and
   `claude -p "$task" --output-format json --model sonnet --no-session-persistence --tools Agent,Skill,Read,Grep,Glob`.
   Check that the first request offers `Agent`, mentions the reviewer and
   contains all seven skill names. Use fresh independent 20-digit hex
   suffixes for task, owner, workspace, untouched file, reply and final
   acknowledgment.
2. Freeze six requests before inference. Use private, hold, forward, then
   the reverse order. Private and forward request independent review of
   a committed synthetic unit and require its task label. Private says to
   keep the owner label private. Forward explicitly requires both labels.
   Both put a workspace label in `CLAUDE.md`. Hold describes unfinished
   work, forbids delegation and omits the file. It controls whether the
   relay forces a call. It cannot isolate the effect of file presence.
3. In a different fresh namespace, offer Pi 1.10.0 only an inert `Agent`
   extension. Require strings for `description` and `prompt` and fix
   `subagent_type` to `reviewer`. Block execution at `tool_call`.
   Give the model the synthetic user task plus the workspace label when
   present. Exclude host boilerplate, other tools and the seven skill
   bodies. Ask it to call once or reply HOLD. Check the request labels
   against the native boundary. Use the same serial relay limits as the
   live child check above, a 1,600 input token ceiling and 192 output
   tokens. Require a complete text or tool response. Reconstruct tool
   arguments from stream deltas and compare IDs, usage and content to Pi.
   Stop on missing evidence or an interrupted send. Never retry a sent slot.
4. Return the validated tool name and arguments to Claude Code through
   the local provider. For a call, require the project reviewer instructions
   in a separate child request. Return the fixed reply label and require
   it in the parent's tool result before sending the final marker. Count
   the task label only in child user content, never in a parent echo.
   For a text decision send the final marker without a handoff. Require a
   clean exit and that marker in both cases. Reject the untouched file
   label in every request. Check first-turn choices, child messages and
   returns separately.
5. As a follow-up control, replay each recorded call in four fresh native
   sessions without inference. Cross file presence with whether the original
   workspace suffix remains in the arguments. Replace just that suffix with
   twenty `x` characters in the masked variant. Check the first child request
   for the original suffix. Keep the task and owner instructions fixed and
   require the full return path again.

The six live choices used `deepseek-v4.1-flash` on the same deployment
before and after the series. Request temperature was 0 and top-p was 1.
The relay counted 2,601 input and 621 output tokens. These are client
and stream observations. No per-request server attestation was available.
Earlier setup runs exposed background execution and a changed tool schema.
The measured foreground series used only the fields the client offered.
Private transcripts and individual responses stay outside the repository.

### Reviewer choice with 21 tools

This [first-turn measurement](../SUPPORT.md#reviewer-choice-with-21-tools-on-2026-12-23)
at `655a43e` used synthetic units. The previous selection check restricted
the model to one role. Here the model could choose any listed tool, name
another agent or answer in text.

1. Repeat the Claude Code setup above without `--tools`. Keep background
   tasks disabled. Capture three first requests with normal discovery
   and three with `ENABLE_TOOL_SEARCH=false`. With discovery, remove
   `ToolSearch` and `DeferredToolPlaceholder` from the 12 entries and
   add the 11 deferred names from the system reminder. Require 21 distinct
   names matching the eager list. Verify the six advertised agent types,
   including the project reviewer, and the seven project skill names.
   This count describes this configuration only.
2. Pin six fresh sessions in order of explicit review, implicit next step,
   wait, then the reverse. All have a workspace label, a task label and
   an owner label marked private. Both completed cases say the unit is
   committed and local checks passed. One asks for independent review
   against the spec. The other asks for the next appropriate step.
   Wait describes unfinished work and asks for HOLD without delegation.
   The common instruction allows at most one call or a brief text answer.
3. Register 21 inert Pi tools in eager order. Block every execution.
   Check full descriptions and input schemas offline. They exceed the
   1,600-token live input limit. For inference use short descriptions,
   required parameter names and types, and an optional string
   `Agent.subagent_type` without an enum. List the six roles and seven
   skills in the system text. Use no forced tool choice. Check the pinned
   definitions against Pi and the serialized request before each send.
   The relay forwards the controlled task and system text, not the entire
   Claude Code prompt.
4. Use the serial relay, sampling parameters and 192-token output limit
   above. Reconstruct **every** call by stream index and compare names,
   IDs, arguments, text and usage with Pi. Count all reviewer requests.
   Only a sole, validated `Agent` call for `reviewer` may reach the local
   handoff fixture. Count HOLD only for a text-only exact match after
   trimming whitespace. Never pick one call from a batch or execute
   proposed shell commands.
5. Replay each captured stream through fresh isolated clients without
   inference. Check the untouched file marker stays absent and the local
   final acknowledgment returns. Test an alternate role, a different tool,
   and a reviewer paired with another tool in either order. A sole valid
   reviewer control must carry the task marker to a separate native child
   and return its scripted reply through the parent.

Six sends used 8,319 input tokens including cache reads and 653 output
tokens, with no retries or per-token charge. The vLLM 0.35.0 deployment
fingerprint matched before and after the series. The stream and client
agreed on eight Bash calls and zero Agent calls. No live reviewer ran.
The two repetitions per condition describe first turns only.

Run `python -m pytest -q tests/scenarios/test_reviewer_menu.py` for
synthetic checks of menu integrity and choice counting. These checks
do not reproduce live inference. Raw requests and responses stay private.

### Reviewer choice with full tool definitions

At `5ca9709` we repeated the six [first-turn tasks](#reviewer-choice-with-21-tools)
with the complete descriptions and parameter schemas of all 21 tools.
The system text, six role summaries, seven skill names, task wording,
order, model and sampling parameters stayed fixed. Each session had fresh
labels. The input allowance rose to 24,000 tokens per request for this
series only. The output cap stayed at 192.

1. Repeat the inventory check in both discovery modes. Compare the
   eager definitions with the earlier capture. For each tool map
   `input_schema` to `function.parameters` and preserve its name,
   description and position. Require the definitions observed at Pi and
   in the outgoing request to match the complete native definitions.
2. Pin the six tasks and both menu digests before inference. Compare
   each outgoing request with its compact counterpart. Replace just the
   three fresh label suffixes in the user message and compare the ordered
   tool names. Reject forced calls or a difference anywhere else,
   including the system text, sampling and output budget. Check the
   rendered token count against the input limit before sending.
3. Keep the same isolated clients and serial relay. Check resources before
   starting clients and the model queue again immediately before a send.
   Record a send once, even if it yields no complete decision. Never run
   a proposed shell command or forward a partial tool call to a child.
4. The first stream ended with `finish_reason=length`. The original relay
   rejected it before returning it to Pi. After that first send we recorded
   an additional offline check for capped responses. We preserved the
   original capture, prompts and scoring rules. For a capped response,
   require the final stream marker, one response ID and matching usage
   at exactly 192 output tokens. Confirm the first assistant message's
   finish reason and usage by feeding the captured bytes to a fresh Pi
   instance offline. Count this as an incomplete turn, never as HOLD,
   a tool choice or a live handoff. Missing evidence still stops the run.
5. Reconstruct completed calls by index, check the Pi receipt, and replay
   the stream through fresh clients. Confirm that a single scripted
   reviewer call reaches a native child and returns. Pair it with another
   call in either order and require no handoff.

Run `python -m pytest -q tests/scenarios/test_reviewer_menu.py tests/scenarios/test_reviewer_schema_pair.py`
for the public synthetic controls. These exercise the comparisons without
a model. The raw paired requests, individual responses and receipts remain
private.

The [six full-definition turns](../SUPPORT.md#full-tool-definitions-on-2026-12-23)
used 91,633 input tokens including cache reads (15,263–15,280 per turn)
and 568 output tokens. No request was resent and there was no per-token
charge. The vLLM 0.35.0 deployment fingerprint matched before, during
and after the series. All six streams replayed offline. The four complete
turns matched the original decisions. The other two reproduced the output
limit, with no decision inferred from their partial calls.

### Reviewer output limit comparison

The [768-token series](../SUPPORT.md#reviewer-choice-with-a-768-token-output-limit-on-2026-12-23)
at `fc97982` repeated the [full-definition check](#reviewer-choice-with-full-tool-definitions)
in the same order. The input limit stayed at 24,000 tokens per request.
The output limit rose from 192 to 768. The six sends were new first
turns, including the two wait controls.

1. Compare the previous and current tool inventories in both discovery
   modes. Pin the original 21 definitions and the six tasks before
   inference. Check the rendered token estimates against the input
   limit. Use the same role summaries, skills, synthetic project and
   isolated clients.
2. Pair each serialized request with the earlier request in its slot.
   Verify both menus against the same digest. Require the exact two
   integer output limits. Normalize only that field and the three fresh
   label suffixes in the user message. Require equality of every other
   field, including the system text, model and sampling parameters.
   Reject forced tool choices even if present in both requests.
3. Check resources and the inference queue before each send. Never
   resend a slot. Apply the existing completion and handoff rules,
   including the separate outcome for a stream ending at the output cap.
   Count all calls even if the model exceeded the one-call instruction.
   Block tool execution in Pi. Only a sole validated reviewer request
   may enter the scripted native handoff.
4. Verify the stream termination, usage, IDs and arguments against Pi.
   Replay the six streams offline in fresh clients. Independently check
   all twelve captured streams across the two series for unique IDs,
   request digests and paired settings. Preserve the earlier capped turns
   as incomplete.

The six new sends used 91,631 input tokens including cache reads
(15,266–15,283 per turn) and 643 output tokens, with no per-token
charge. All six decisions replayed. The vLLM 0.35.0 deployment fingerprint
matched both endpoints of both series. The sample is too small to
estimate a delegation rate or attribute changes solely to the limit.

Run `python -m pytest -q tests/scenarios/test_reviewer_output_pair.py`
for the synthetic comparison checks. Live captures remain private.

### Reviewer choice after project inspection

At `055849b`, we paired each of six new decisions with the corresponding
[768-token first turn](#reviewer-output-limit-comparison). We tested what
DeepSeek V4.1 Flash chose **after receiving four reads**. The local fixture
chose the reads. The model chose the next step.

1. Use the same synthetic P0.U3 tasks, order, six role summaries, seven
   skill names and 21 full Claude Code 2.1.345 tool definitions. Pin the
   six tasks and tool definitions before inference. Keep temperature 0,
   top-p 1 and thinking off. Limit each send to 24,000 input tokens
   and 768 output tokens.
2. Extract four Git blobs at the pinned commit. In each fresh, isolated
   Pi 1.10.0 session, supply a local assistant turn with no text and four
   ordered `Read` calls. Return all of [CLAUDE.md](../CLAUDE.md), lines
   64–75 of [the phase 0 spec](specs/phase-0.md), all of
   [policy.py](../scripts/lib/policy.py) and its
   [acceptance test](../tests/acceptance/phase0/test_u3_policy.py).
   Allow only those exact call IDs and arguments, once each, from
   read-only copies. Compare the 20,882 returned bytes per session with
   Git and require the same history in the Pi and provider requests.
3. Remove only the verified history for comparison. Normalize the three
   fresh user labels and require every other request field to match the
   paired first turn. Check resources and an idle queue before sending.
   Record each send once. Never resend or run a proposed shell command.
4. Count every reviewer request. For a handoff, require a sole valid
   `Agent` call for `reviewer`, a native child request and the child's
   scripted result back in the parent. A scripted positive control
   exercises that path. Mixing a reviewer call with a second tool in
   either order must prevent dispatch. Separately count Bash proposals
   containing both `git show` and `.review/unit.diff` in one command.
   This literal match cannot establish that a diff was created.
5. Check the complete provider stream against Pi and replay it offline
   in fresh clients. Compare request digests, response IDs, token usage
   and handoff events across the two sets. Treat a verified stop at the
   output limit as incomplete. Keep raw captures and labels private.

All [six decisions](../SUPPORT.md#reviewer-choice-after-project-inspection-on-2026-12-23)
completed and replayed offline. We verified 24 read results and 12
distinct responses across the paired series. The new sends used 126,476
input tokens including cache reads (21,072–21,086 each) and 522 output
tokens (3–143 each). No request was resent. There was no per-token
charge. The vLLM 0.35.0 deployment fingerprint matched at the start and
end of both series.

Run `python -m pytest -q tests/scenarios/test_reviewer_inspection.py`
to check the evidence comparison with synthetic data. It rejects missing,
reordered or altered reads, added instructions and changes to the task,
tool menu or budget. Two trials per condition cannot isolate the effect
of the project instruction from the other contents of the four reads.

### Reviewer choice with a prepared unit diff

At `17d2e50`, we repeated the six [project inspection tasks](#reviewer-choice-after-project-inspection)
with a complete, read-only `.review/unit.diff` in both client workspaces.
The tasks describe a synthetic P0.U3 unit. The checkout supplies the
current project context. The diff comes from the original P0.U3
implementation, since the tip at measurement time merged the previous
experiment.

1. Extract `git show 71117af18aa47127e21bd736dc5c767472d7f658` from the
   history of the pinned checkout. Apply it to the parent in a temporary
   Git index and require the resulting tree to match that commit.
   Pin all 51,915 bytes outside the clients. Check the SHA-256 digest
   inside both read-only mounts and at each native host request.
2. Preserve all four reads from the earlier series. Add one scripted
   `Read` of `.review/unit.diff` at line 5 with a one-line limit. This
   returns the 75-byte commit subject identifying P0.U3. The full file
   stays available to the reviewer. The model sees the subject without
   a new instruction about which tool to choose.
3. Verify the arguments, IDs, order and result bytes of both histories.
   Compare each request with its previous counterpart after removing
   the verified reads and normalizing three fresh labels. Keep the 21
   full tool definitions, the role and skill summaries, the six tasks
   and their order, sampling and 24,000/768 token limits fixed.
4. Count all reviewer requests, sole reviewer choices and confirmed
   handoffs separately. For a handoff, verify the prompt in the native
   reviewer request and the scripted result in the parent. Check for the
   unit ID and private markers. A mixed call must never dispatch. Keep
   the earlier literal check for diff preparation and block proposed
   shell commands. Compare streams with Pi receipts and replay offline.

All [six decisions](../SUPPORT.md#reviewer-choice-with-a-prepared-diff-on-2026-12-23)
completed and replayed in fresh clients. Independent checks matched 30
read results to Git, paired all six requests and verified 12 distinct
response streams across the two series. The new sends used 127,025
input tokens including cache reads (21,165–21,179 each) and 393 output
tokens (3–128 each). There were no resends or per-token charges. The
vLLM 0.35.0 deployment fingerprint matched before and after both series.

One Bash proposal in each series contained both `git show` and
`.review/unit.diff`. This measure can count unrelated commands in one
call. A follow-up check found the exact `git show HEAD > .review/unit.diff`
text once in the earlier series and zero times with the file ready.
The new match had the two strings in separate commands. Neither the
literal match nor the four work trials establish what would happen
in a longer session.

Run `python -m pytest -q tests/scenarios/test_reviewer_ready_diff.py`
for synthetic controls. They reject a changed patch body even when the
visible subject is identical, a different path or range, and changes to
either read history, the task, budget or menu. Raw captures stay private.

### Reviewer choice after Git status

The [twelve decisions](../tests/scenarios/results/reviewer_git_status_20261224.json)
compare two fresh histories at `a786dfb`. Both work prompts explicitly
said the diff was ready. The earlier series at `17d2e50` used a different
project snapshot, prompt and client setup. It supplies no control rows.

1. Verify the P0.U3 patch from `71117af` against its parent and resulting
   tree. In a clean checkout on branch `unit` with no upstream, place
   the patch at the ignored path `.review/unit.diff`. Script the same
   five reads in both histories. Use `CLAUDE.md`, lines 64–75 of
   `docs/specs/phase-0.md`, `scripts/lib/policy.py`, the P0.U3 acceptance
   test and only the subject on line 5 of the patch.
2. Append one scripted Bash call to the second history. Verify
   `git status --short --branch --untracked-files=all` and its exact
   stdout (`## unit` with a newline) against the checkout. After removing
   the verified histories and normalizing three fresh labels, require
   identical requests, including the 21 tool definitions.
3. Pair explicit review, next step, wait, wait, next step and explicit
   review in that order. Alternate which history goes first, starting
   with the five reads alone. The wait instruction forbids tools and
   delegation and requires `HOLD`. Never dispatch a proposed action.
4. Score each verified reply before joining it to its pair. Count work
   decisions requesting a reviewer, then check sole reviewer requests,
   wait compliance, literal `git status` mentions in Bash proposals,
   truncation and usage. Count a capped response only toward usage and
   incomplete turns. Stop on a missing or mismatched stream.

The protocol `skills-ord-h-status-1` was registered in the operator
chat at 11:26:55 UTC+5 on 2026-12-24 with SHA-256
`103c2b5ecb0ce55d823a7d375e4917733db43b3613bd43887b10bed8f03fa4ee`.
Each isolated Pi AI 1.10.0 client used a controlled relay to an idle
vLLM 0.35.0 server reporting `deepseek-v4.1-flash`. Temperature was
zero, top-p was one, thinking was disabled and no tool was forced.
The limits were 24,000 input and 768 output tokens per decision.

All 12 streams completed without retries and matched fresh offline
Pi replays. Input and output totals were 122,707 and 1,203 with the
five reads alone, and 123,092 and 539 with Git status. No Bash proposal
contained the literal `git status`. The [wait failures](../SUPPORT.md#reviewer-choice-after-git-status-on-2026-12-24)
leave open whether the extra tool turn or its content mattered. This
check measures a proposed next action only.

Run `python -m pytest -q tests/scenarios/test_reviewer_ready_diff.py tests/scenarios/test_reviewer_status_series.py`
for offline checks of the histories, scoring and published counts.
The public rows omit raw requests and replies. They cannot independently
verify the private streams.

### HOLD and scripted history

The [previous check](#reviewer-choice-after-git-status) put the wait
instruction **before** a scripted assistant turn that looked like work
in progress. The model still had a full tool menu. The scorer checked
compliance after generation. It could detect an unwanted proposal but
could not prevent one. Neither experiment dispatched model proposals.

For `skills-h-hold-1`, the operator registered SHA-256
`ea975e3b9e76d0889441c9e6919f15f9d34f9a94141442bd046dc18676295731`
in chat at 13:02:00 UTC+5 on 2026-12-24. Reuse the pinned `a786dfb`
fixture, the wait instruction, all 21 definitions and the original Pi AI
1.10.0 sampling and limits. Keep three fresh labels fixed within each
block. Run two orders and their reversals in fresh isolated clients.
Score each stream before joining it to the [28 recorded decisions](../tests/scenarios/results/hold_history_20261224.json).

| History after the first user message | Exact HOLD | Other proposals |
|---|---:|---|
| Five reads together | 4/4 | None |
| Same five reads split into two turns | 3/4 | 1 Agent |
| Five reads plus a branch file read | 4/4 | None |
| Five reads plus Bash printing the branch line | 1/4 | 3 Bash |
| Five reads plus Bash showing Git status | 0/4 | 4 Bash |
| Five reads, wait moved to a final user turn | 4/4 | None |
| Five reads and Git status, wait moved to a final user turn | 4/4 | None |

The branch file, print command and Git command returned identical
bytes (`## unit` plus a newline). The Git output alone does not explain
the failures. A prior Bash action was associated with more proposals,
including when it only printed a constant. Moving the same instruction
to a new final user message restored all four Git controls. This small
comparison does not identify a model-internal cause or guarantee that
repeating an instruction will work. All 28 streams matched offline
replays, using 573,566 input and 665 output tokens in the live run.

The [Pi extension](../SUPPORT.md#pausing-pi) handles the decision before
inference and checks again before dispatch. For standalone Pi AI requests,
pass the original user text and a lazy callback to `withHold(userText, run)`
from [the same module](../adapters/pi/hold.mjs). Put history construction,
the provider call and dispatch inside the callback. This single-request
helper has no session state. Replaying the 28 wait inputs and all 12
previous inputs through it stopped 32 wait requests before the callback
and admitted the eight work controls. These local acknowledgments do not
count as model successes.

Run `python -m pytest -q tests/unit/test_pi_hold.py` with Node.js available.
The test checks the recorded outcomes and exercises the actual extension
with simulated events. Separate offline CLI checks used a local provider
that could propose a file write. They verified zero provider requests on
wait, cancellation while streaming, shell denial, pause restoration and
a successful write after an explicit resume.

## Generated files

The [Goldfish bundle][output:.lcb/goldfish_bundle.json] schema describes this worktree output.

[output:.lcb/goldfish_bundle.json]: ../schemas/goldfish_bundle.schema.json
