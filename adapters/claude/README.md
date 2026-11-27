# Claude Adapter (UNVERIFIED Thin Schema-Only Stub)

Status: **UNVERIFIED** (`claude` CLI is not installed on the verification host; packaging requires `--allow-unverified`).

- `.claude-plugin/plugin.json` is a thin manifest referencing canonical `./skills/`.
- All workflow sensors execute via `python3 scripts/lcb.py`.
- Zero `SKILL.md` files or duplicated skill prose are stored under `adapters/claude/`.
