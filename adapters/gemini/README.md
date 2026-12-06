# Gemini CLI Adapter (Thin Single-Source Stub)

This adapter packages `gemini-extension.json` and `hooks/hooks.json` for Gemini CLI without duplicating `skills/` or CLI logic.

- Skills are discovered automatically by Gemini CLI from canonical `skills/*/SKILL.md` in packed bundles.
- The hook starts Python only when an entry exists at `.lcb/scope.json`, including a dangling symlink. It clears `LCB_REQUIRE_SCOPE` for the call to `guard --mode pre-commit --no-require-verify`.
- Build a Gemini bundle with `python3 scripts/lcb.py pack --target gemini --output <new_dir>`.

An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs, and `guard`, not the adapter, decides.
