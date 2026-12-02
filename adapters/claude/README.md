# Claude Code Adapter

Status: **UNVERIFIED**. The hooks are tested against Claude Code hook payloads, but no one has loaded the plugin in a live Claude Code session yet, so `pack --target claude` still requires `--allow-unverified`.

- `.claude-plugin/plugin.json` is the plugin manifest; it references the canonical `./skills/`.
- `hooks/hooks.json` registers two `command` hooks that run the bundled `scripts/lcb.py`:
  - `PreToolUse` on `Write|Edit|MultiEdit|NotebookEdit|Bash`: `guard --mode hook-claude-pretool`. It denies writes outside the active scope, to locked tests, to `protected_paths` and to LCB state.
  - `Stop`: `guard --mode hook-claude-stop`. It blocks a stop while the scope, cap or verify receipt check fails, but only once per turn: Claude Code marks the next stop with `stop_hook_active`, and the guard then allows it. CI is the gate that holds.
- `hook-claude-pretool`/`hook-claude-stop` behave exactly like `hook-zcode-pretool`/`hook-zcode-stop`.
- **Caveat:** when the guard allows a call, the hook prints `permissionDecision: "allow"`, which skips Claude Code's permission prompt. With the plugin enabled, every Write/Edit/MultiEdit/NotebookEdit/Bash call the guard does not deny runs without asking, in any repository, including one with no policy and no scope. Your settings' `deny` and `ask` rules still apply. See `docs/FOLLOWUPS.md`.
- Zero `SKILL.md` files or duplicated skill prose are stored under `adapters/claude/`.

## Build and load

```sh
python3 scripts/lcb.py --repo . pack --target claude --format dir --output /tmp/lcb-claude --allow-unverified
claude --plugin-dir /tmp/lcb-claude
```

The bundle root holds `.claude-plugin/plugin.json`, `hooks/hooks.json`, `scripts/` and `skills/`. Claude Code finds `hooks/hooks.json` at the plugin root without a manifest entry. Prefer `--target claude`. An `all` bundle also loads, because Claude Code merges the root `hooks/hooks.json` (Gemini's) with the manifest's `./adapters/claude/hooks/hooks.json`, but it ignores Gemini's `BeforeTool` event with a warning, so `claude plugin validate --strict` fails on it.

Check a bundle with `claude plugin validate --strict /tmp/lcb-claude`.
