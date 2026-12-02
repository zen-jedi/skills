# Claude Code Adapter

Status: **UNVERIFIED**. The hooks are tested against Claude Code hook payloads, but no one has loaded the plugin in a live Claude Code session yet, so `pack --target claude` still requires `--allow-unverified`.

- `.claude-plugin/plugin.json` is the plugin manifest; it references the canonical `./skills/`.
- `hooks/hooks.json` registers two `command` hooks that run the bundled `scripts/lcb.py`:
  - `PreToolUse` on `Write|Edit|MultiEdit|NotebookEdit|Bash`: `guard --mode hook-claude-pretool`. It denies writes outside the active scope, to locked tests, to `protected_paths` and to LCB state.
  - `Stop`: `guard --mode hook-claude-stop`. It blocks a stop while the scope, cap or verify receipt check fails, also when `stop_hook_active` is set. The one exception: a repeat stop (`stop_hook_active`) is let through only when the remaining violations are `stop_for_human` or `scope_state_tampered`, plus at most a stale verify receipt, since only a human can clear those. Claude Code's own cap on consecutive Stop blocks ends a loop.
- The two modes reach the same decisions as `hook-zcode-pretool`/`hook-zcode-stop`, but print Claude Code output:
  - a deny is only `hookSpecificOutput` with `permissionDecision: "deny"` and a reason ending in `Next: ...`, so Claude reads the reason and keeps working (no `continue: false`, which would end the turn);
  - with no objection the hook prints `{}` and never `permissionDecision: "allow"`, so Claude Code's own permission rules and prompts still apply. `lcb` only takes permission away.
- Zero `SKILL.md` files or duplicated skill prose are stored under `adapters/claude/`.

## Build and load

```sh
python3 scripts/lcb.py --repo . pack --target claude --format dir --output /tmp/lcb-claude --allow-unverified
claude --plugin-dir /tmp/lcb-claude
```

The bundle root holds `.claude-plugin/plugin.json`, `hooks/hooks.json`, `scripts/` and `skills/`. Claude Code finds `hooks/hooks.json` at the plugin root without a manifest entry. Prefer `--target claude`. An `all` bundle also loads, because Claude Code merges the root `hooks/hooks.json` (Gemini's) with the manifest's `./adapters/claude/hooks/hooks.json`, but it ignores Gemini's `BeforeTool` event with a warning, so `claude plugin validate --strict` fails on it.

Check a bundle with `claude plugin validate --strict /tmp/lcb-claude`.
