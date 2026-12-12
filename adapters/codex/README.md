# Codex CLI Adapter (Thin Single-Source Stub)

Status: **unverified**. `pack --target codex` needs `--allow-unverified` and records `verification_status: "unverified"`.
The F3 qualification run (`codex-hook-qualification`) recorded four true native callbacks
(PreToolUse allow/deny, Stop deny/accept) on Codex CLI 0.176.0-alpha.10, but via the
`$CODEX_HOME/hooks.json` operator route below, not the plugin-bundled route.

## How Codex CLI actually dispatches hooks (0.176.0-alpha.10)

The only hooks route this build dispatches is a `hooks.json` **directly in `$CODEX_HOME`**:

- Wrapper shape: `{"description": ..., "hooks": {"<Event>": [{"matcher": ..., "hooks": [...]}]}}`.
- Handler `type` must be the lowercase string `"command"` (not `"Command"`).
- Handler `command` must be a **single shell string** (an argv array does not load).
- The matcher is a regex string; `*` is the only PreToolUse matcher empirically verified to
  fire on this build's shell/exec tool (an explicit tool-name alternation did not fire).
- Plugin-bundled hooks are **not** dispatched: the Agent Plugins manifest ignores the
  `hooks` and `skills` fields (`ignoring unknown Agent Plugins manifest field`), so
  `.codex-plugin/plugin.json` and the plugin-bundled `hooks/hooks.json` are inert on this
  host. They stay in the bundle for hosts that fix that loader gap; they are not the
  install route.
- Hook commands require persisted hook trust (the UI's "Trust" flow or the per-invocation
  `--dangerously-bypass-hook-trust` CLI flag for automation that has already vetted the
  hook source). This adapter never writes, overwrites or reads the user's live
  `$CODEX_HOME`/config; the operator owns that step.

## Generating the real hooks.json (explicit trusted install root)

After unpacking the bundle to a trusted location, run the shipped helper from the bundle:

```sh
python3 scripts/lcb.py hook codex-install <trusted-install-root> --output <new-file>
```

- Dry run: without `--output`/`--apply` it only prints the JSON envelope and touches nothing.
- `--output <file>` writes a **new** file (it refuses to overwrite an existing one).
- `--apply <file>` merges into an existing hooks.json and preserves every existing event,
  matcher group and handler (nothing is removed or overwritten; a `.lcb-backup` copy of the
  previous file is kept next to it). Re-running is idempotent.
- The rendered commands are shell-quoted single strings, so install roots containing
  spaces work; the bundle itself stays deterministic and never bakes in an install path.
- The rendered handlers run the same supported guard core as every other host:
  `guard --mode hook-codex-pretool --no-require-verify` and `guard --mode hook-codex-stop
  --no-require-verify`, preserving the full operator/project guard scope, environment
  hardening and retry policy. No external dependency is introduced (Python 3 stdlib only).

Then copy/merge the rendered file into `$CODEX_HOME/hooks.json` yourself — the adapter
never assumes the install location and never touches the live home/config.

## Guard contract

- `PreToolUse` runs `guard --mode hook-codex-pretool`: no objection prints `{}`; a
  violation prints `decision: "block"` with `hookSpecificOutput.permissionDecision: "deny"`
  and `permissionDecisionReason` (Codex CLI's documented PreToolUse hook output;
  `permissionDecision: "allow"` and `continue: false` are rejected by its output schema).
  Codex CLI sends `tool_name`, `tool_input` (the shell tool's `command` may be an argv
  array), `cwd` and `session_id` on stdin as JSON.
- `Stop` runs `guard --mode hook-codex-stop`: a clean tree prints `{}`; violations print
  `decision: "block"` with `reason`, and `stop_hook_active: true` in the payload still
  evaluates the tree, so a turn that keeps failing ends in a visible failure instead of a
  loop.
- The wrapper resolves the repository from the payload's `cwd` only, unless the operator's
  generated command passes `--project-root` (F7 CU-15) for an explicit trusted root.

Build a Codex bundle with `python3 scripts/lcb.py pack --target codex --output <new_dir> --allow-unverified`.
The bundle additionally ships `adapters/codex/hooks/home-hooks.template.json`, the exact
wrapper shape above for reference.
