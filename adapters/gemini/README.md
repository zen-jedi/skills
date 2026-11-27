# Gemini CLI Adapter (Thin Single-Source Stub)

This adapter packages `gemini-extension.json` and `hooks/hooks.json` for Gemini CLI without duplicating `skills/` or CLI logic.

- Skills are discovered automatically by Gemini CLI from canonical `skills/*/SKILL.md` in packed bundles.
- `hooks/hooks.json` delegates tool boundary checks directly to `python3 "${extensionPath}/scripts/lcb.py"`.
- Build a Gemini bundle with `python3 scripts/lcb.py pack --target gemini --output <new_dir>`.
