# Gemini CLI Adapter (Thin Single-Source Stub)

Status: **unverified**. `pack --target gemini` needs `--allow-unverified` and records `verification_status: "unverified"`.

- `hooks/hooks.json` registers `BeforeTool` (matcher `write_file|replace|run_shell_command`) and the end-of-turn `AfterAgent` (Gemini CLI 0.47.0 hook events; both wrappers start Python only when an entry exists at `.lcb/scope.json`).
- The `BeforeTool` hook runs `guard --mode pre-commit` and skips Python when `.lcb/scope.json` is absent. On a clean working tree the first write to a protected or out-of-scope path is therefore allowed; only the next tool call blocks. Repos with only `.lcb-policy.json`, or with `.lcb/scope.json` deleted, never reach the guard.
- `AfterAgent` runs `guard --mode hook-gemini-stop --no-require-verify` once per turn: a clean tree prints `{}` (response accepted); a violation prints `{"decision":"deny","reason":...}` with the retry reason (Gemini CLI rejects the response and retries the turn with it). Both wrappers never touch installed files or user home configuration.

This adapter packages `gemini-extension.json` and `hooks/hooks.json` for Gemini CLI without duplicating `skills/` or CLI logic.

- Skills are discovered automatically by Gemini CLI from canonical `skills/*/SKILL.md` in packed bundles.
- The hook starts Python only when an entry exists at `.lcb/scope.json`, including a dangling symlink. It clears `LCB_REQUIRE_SCOPE` for the call to `guard --mode pre-commit --no-require-verify`.
- Build a Gemini bundle with `python3 scripts/lcb.py pack --target gemini --output <new_dir> --allow-unverified`.

An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs, and `guard`, not the adapter, decides.
