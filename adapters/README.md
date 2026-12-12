# adapters

## Overview

`adapters` contains thin host-specific wrappers, hook configurations, and plugin manifests linking external coding harnesses and VCS/CI triggers to canonical `../skills/` and `../scripts/lcb.py`. Strict single-source validation (`[scripts/lib/pack.py:_validate_adapters_single_source]`) prohibits forked `SKILL.md` files or duplicated skill prose anywhere under this directory.

## Subdirectories & Boundaries

- `opencode`: [`./opencode/README.md`](./opencode/README.md) — **Live-probed on OpenCode `2.5.1`** via the 2.x setup plugin (`server.mjs`, loaded through the adapter directory's `exports["./server"]`): PreToolUse blocking, stop-guard blocking with session-prompt continuation, and trusted `--project-root` from `input.location.project.canonical` all verified live against the real host with a local provider (single run, no release claim; [docs/F3-INTEGRATION.md](../docs/F3-INTEGRATION.md)). The legacy `1.19.3` load path (`index.mjs`: `config`, `"shell.env"`, `"tool.execute.before"`, `session.idle`) is preserved and shares `guard-core.mjs`; the headless `scripts/lib/opencode.py` driver remains the verified OpenCode route. `pack --target opencode` still needs `--allow-unverified`.
- `git-hooks`: [`./git-hooks/README.md`](./git-hooks/README.md) — POSIX `sh` `pre-commit` and `pre-push` scripts delegating commit and push gates to `scripts/lcb.py guard`.
- `zcode`: [`./zcode/README.md`](./zcode/README.md) — **Unverified** thin ZCode plugin manifest (`./zcode/.zcode-plugin/plugin.json`) and `type: "process"` `PreToolUse`/`Stop` hooks (`./zcode/hooks/hooks.json`).
- `gemini`: [`./gemini/README.md`](./gemini/README.md) — **Unverified** thin Gemini CLI extension manifest (`./gemini/gemini-extension.json`) and `BeforeTool`/`AfterAgent` hook config (`./gemini/hooks/hooks.json`).
- `codex`: [`./codex/README.md`](./codex/README.md) — **Unverified**: on Codex CLI `0.176.0-alpha.10` plugin-bundled hooks are inert (the Agent Plugins loader ignores the manifest's `hooks`/`skills` fields), so the qualified route is an explicit `$CODEX_HOME/hooks.json` rendered by the shipped `lcb.py hook codex-install` helper (lowercase `command`-string handlers, matcher `*`; new-file exclusive create only); the manifest and `hooks/hooks.json` stay in the bundle for hosts that fix that loader gap.
- `claude`: [`./claude/README.md`](./claude/README.md) — Claude Code plugin manifest (`./claude/.claude-plugin/plugin.json`) and `command` `PreToolUse`/`Stop` hooks (`./claude/hooks/hooks.json`); verified live with Claude Code v2.1.335.
- `antigravity`: [`./antigravity/README.md`](./antigravity/README.md) — Antigravity `PreToolUse` and `Stop` hook config (`./antigravity/hooks.json`) running `guard --mode hook-pretool` and `hook-stop` from `$LCB_ROOT/scripts/lcb.py`, else `./scripts/lcb.py`, else failing closed.
- `github-actions`: [`./github-actions/lcb-guard.yml`](./github-actions/lcb-guard.yml) — CI workflow executing the base commit's `guard --mode ci --run-verify` and diff-scoped `ground --diff ... --check-links`.
