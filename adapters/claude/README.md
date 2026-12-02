# Claude Code Adapter

Status: **UNVERIFIED**. The hooks are tested against Claude Code hook payloads, but no one has loaded the plugin in a live Claude Code session yet, so `pack --target claude` still requires `--allow-unverified`.

- `.claude-plugin/plugin.json` is the plugin manifest; it references the canonical `./skills/`.
- `hooks/hooks.json` registers two `command` hooks that run the bundled `scripts/lcb.py`:
  - `PreToolUse` on `Write|Edit|MultiEdit|NotebookEdit|Bash`: `guard --mode hook-claude-pretool`. It denies writes outside the active scope, to locked tests, to `protected_paths` and to LCB state.
  - `Stop`: `guard --mode hook-claude-stop`. It blocks the stop while the scope, cap or verify receipt check fails.
- `hook-claude-pretool`/`hook-claude-stop` behave exactly like `hook-zcode-pretool`/`hook-zcode-stop`.
- Zero `SKILL.md` files or duplicated skill prose are stored under `adapters/claude/`.

## Build and load

```sh
python3 scripts/lcb.py --repo . pack --target claude --format dir --output /tmp/lcb-claude --allow-unverified
claude --plugin-dir /tmp/lcb-claude
```

The bundle root holds `.claude-plugin/plugin.json`, `hooks/hooks.json`, `scripts/` and `skills/`. Claude Code finds `hooks/hooks.json` at the plugin root without a manifest entry.
