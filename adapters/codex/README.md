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
  `<bundle>/.codex-plugin/plugin.json` and the plugin-bundled `<bundle>/hooks/hooks.json` are inert on this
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

- Dry run: without `--output` it only prints the JSON envelope and touches nothing.
- `--output <file>` creates a **new** file exclusively. It refuses to overwrite anything
  that already exists — including a symlink or a dangling destination — and never modifies
  or backs up an existing hooks file. This helper never mutates an existing operator hook
  configuration in place.
- If `$CODEX_HOME/hooks.json` (or any destination) already exists, install **additively by
  hand**: read the rendered document, copy the LCB matcher groups/handlers into your
  existing file yourself, and keep your own events, matchers and handlers intact. The
  tool deliberately offers no automatic merge for existing configurations.
- A `hooks.json` that an older version rendered passes `--no-require-verify`. `guard` no longer has that
  option, so the hook ends with a command-line error (exit 2). Render the file again after an upgrade.
- The rendered commands are POSIX shell-quoted single strings, so install roots containing
  spaces or quotes work; the bundle itself stays deterministic and never bakes in an
  install path.
- The rendered handlers run the same supported guard core as every other host:
  `guard --mode hook-codex-pretool` and `guard --mode hook-codex-stop`, preserving the full operator/project guard scope, environment
  hardening and retry policy. No external dependency is introduced (Python 3 stdlib only).
- The document shape and the guard arguments come from one trusted distributable
  definition (`scripts/lib/host_hooks.py`), the same module `pack --target codex` uses for
  the relocatable plugin-bundled hooks template; nothing is loaded from the caller's
  working tree.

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
The bundle ships `<bundle>/hooks/hooks.json` (the relocatable plugin-bundled template, rendered from
`scripts/lib/host_hooks.py`) and the `lcb.py hook codex-install` helper that renders the
dispatched `$CODEX_HOME/hooks.json` shape for a trusted install root.

In an `all` bundle, Gemini owns `<bundle>/hooks/hooks.json`. The staged Codex
manifest points to `<bundle>/adapters/codex/hooks/hooks.json` instead. Both
targets ship the same Codex template. Neither installs user hooks.
