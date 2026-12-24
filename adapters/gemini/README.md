# Gemini CLI Adapter (Thin Single-Source Stub)

Status: **unverified**. `pack --target gemini` needs `--allow-unverified` and records `verification_status: "unverified"`.

The `BeforeTool` matcher runs two commands for `write_file`, `replace` and `run_shell_command`.
Both must allow the call. The first runs `guard --mode pre-commit --no-require-verify` when a
scope entry exists. It can refuse a dirty scoped tree before a new tool runs.

The second checks the proposed operation with `guard --mode hook-gemini-pretool`.
An ordinary unmarked repository root skips Python after three Git calls. The hook checks
worktree-local state and the committed policy even if the working copy lost the policy file.
It delegates ambiguous entries to the guard. Only exit 0 and exactly `{}` followed by one
newline allow the call. A refusal exits 2 and writes the reason to stderr. Check the tool
response and the resulting file when diagnosing a refusal. The CLI can still exit 0.

`AfterAgent` runs `guard --mode hook-gemini-stop --no-require-verify` once per turn when the
scope entry exists. A clean tree prints `{}`. A violation returns a denial with a retry reason.

This adapter packages `gemini-extension.json` and `./hooks/hooks.json` for Gemini CLI without duplicating `skills/` or CLI logic.

- Skills are discovered automatically by Gemini CLI from canonical `skills/*/SKILL.md` in packed bundles.
- Build a Gemini bundle with `python3 scripts/lcb.py pack --target gemini --output <new_dir> --allow-unverified`.

An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs, and `guard`, not the adapter, decides.

## Generated files

The [scope][output:.lcb/scope.json] schema describes this worktree output.

[output:.lcb/scope.json]: ../../schemas/scope.schema.json
