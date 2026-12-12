# Codex CLI Adapter (Thin Single-Source Stub)

Status: **unverified**. `pack --target codex` needs `--allow-unverified` and records `verification_status: "unverified"`.

This adapter packages `.codex-plugin/plugin.json` and `hooks/hooks.json` for Codex CLI
(tested against the installed codex-cli `0.176.0-alpha.10`) without duplicating `skills/`
or CLI logic. Both hooks delegate to the shared guard:

- `PreToolUse` (matcher `shell|apply_patch`) runs `guard --mode hook-codex-pretool`:
  no objection prints `{}`; a violation prints `decision: "block"` with
  `hookSpecificOutput.permissionDecision: "deny"` and `permissionDecisionReason`
  (Codex CLI's documented PreToolUse hook output; `permissionDecision: "allow"` and
  `continue: false` are rejected by its output schema, so an allow is no output fields).
  Codex CLI sends `tool_name`, `tool_input` (the shell tool's `command` may be an argv
  array), `cwd` and `session_id` on stdin as JSON.
- `Stop` (matcher `*`) runs `guard --mode hook-codex-stop`: a clean tree prints `{}`;
  violations print `decision: "block"` with `reason` (Codex CLI's Stop hook output),
  and `stop_hook_active: true` in the payload still evaluates the tree, so a turn that
  keeps failing ends in a visible failure instead of a loop.
- The wrapper resolves the repository from the payload's `cwd` only. F7's
  `guard --project-root` (CU-15) will give non-Claude hosts an explicit root;
  until then a `cwd` in a nested repository is judged against that repository,
  the same rule every other non-Claude hook mode uses.

Configuration notes, all from the installed binary's own strings and schemas (no live
hook run has been recorded yet, so the wiring stays unverified):

- Hooks are configured as a `hooks.json` file (config keys `hooks.managed_dir`,
  `hooks.windows_managed_dir`; the same file name Codex CLI itself writes when it
  serializes hook state) with per-event arrays of matcher groups (`matcher`, `hooks`)
  whose handlers are Command handlers (`type: "Command"`, `command` as an argv array).
- The plugin root is substituted via `${PLUGIN_ROOT}` in hook commands.
- Hook commands require persisted hook trust (the UI's "Trust" flow or the
  `--dangerously-bypass-hook-trust` CLI flag, which this adapter never uses or suggests).

Build a Codex bundle with `python3 scripts/lcb.py pack --target codex --output <new_dir> --allow-unverified`.
