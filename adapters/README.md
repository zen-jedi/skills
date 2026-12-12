# adapters

## Overview

`adapters` contains thin host-specific wrappers, hook configurations, and plugin manifests linking external coding harnesses and VCS/CI triggers to canonical `../skills/` and `../scripts/lcb.py`. Strict single-source validation (`[scripts/lib/pack.py:_validate_adapters_single_source]`) prohibits forked `SKILL.md` files or duplicated skill prose anywhere under this directory.

## Subdirectories & Boundaries

- `opencode`: [`./opencode/README.md`](./opencode/README.md) — **Unverified** interactive plugin: written for OpenCode `1.19.3`, it does not load on `2.4.3` (the verified OpenCode route is the headless `scripts/lib/opencode.py` driver). Native zero-dependency plugin (`index.mjs`, `opencode.json`, `package.json`) wiring `config`, `"shell.env"`, `"tool.execute.before"`, and `session.idle` events to `scripts/lcb.py`. It passes the host `ctx.worktree` as `guard --project-root` when present (unit-tested only).
- `git-hooks`: [`./git-hooks/README.md`](./git-hooks/README.md) — POSIX `sh` `pre-commit` and `pre-push` scripts delegating commit and push gates to `scripts/lcb.py guard`.
- `zcode`: [`./zcode/README.md`](./zcode/README.md) — **Unverified** thin ZCode plugin manifest (`./zcode/.zcode-plugin/plugin.json`) and `type: "process"` `PreToolUse`/`Stop` hooks (`./zcode/hooks/hooks.json`).
- `gemini`: [`./gemini/README.md`](./gemini/README.md) — **Unverified** thin Gemini CLI extension manifest (`./gemini/gemini-extension.json`) and `BeforeTool`/`AfterAgent` hook config (`./gemini/hooks/hooks.json`).
- `codex`: [`./codex/README.md`](./codex/README.md) — **Unverified** thin Codex CLI plugin manifest (`./codex/.codex-plugin/plugin.json`) and `PreToolUse`/`Stop` hook config (`./codex/hooks/hooks.json`); shapes from the installed codex-cli `0.176.0-alpha.10` binary's own schemas.
- `claude`: [`./claude/README.md`](./claude/README.md) — Claude Code plugin manifest (`./claude/.claude-plugin/plugin.json`) and `command` `PreToolUse`/`Stop` hooks (`./claude/hooks/hooks.json`); verified live with Claude Code v2.1.335.
- `antigravity`: [`./antigravity/README.md`](./antigravity/README.md) — Antigravity `PreToolUse` and `Stop` hook config (`./antigravity/hooks.json`) running `guard --mode hook-pretool` and `hook-stop` from `$LCB_ROOT/scripts/lcb.py`, else `./scripts/lcb.py`, else failing closed.
- `github-actions`: [`./github-actions/lcb-guard.yml`](./github-actions/lcb-guard.yml) — CI workflow executing the base commit's `guard --mode ci --run-verify` and diff-scoped `ground --diff ... --check-links`.
