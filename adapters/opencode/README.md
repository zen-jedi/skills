# OpenCode Adapter (Thin Single-Source Stub)

This adapter configures OpenCode to discover canonical skills directly from `../../skills/` and run CLI sensors via `../../scripts/lcb.py`.

Zero `SKILL.md` files or duplicated skill prose live under `adapters/opencode/`.

## Usage

- From the repository root or a packed bundle (`python3 scripts/lcb.py pack --target opencode --output <new_dir>`):
  - `opencode.json` registers canonical `skills/` via `skills.paths`.
  - `index.mjs` resolves `../../skills` and `../../scripts/lcb.py` dynamically.
  - CLI enforcement delegates directly to `python3 scripts/lcb.py`.
