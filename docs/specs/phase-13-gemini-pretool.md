# P13.U24 — Check proposed Gemini tool calls in an additive BeforeTool hook

Approved 2026-12-19.

Append the approved reference object from docs/drafts/phase13-u24/before-tool.json as the second command in the existing matcher. Preserve the first command and AfterAgent. Either refusal may block the tool, including the existing dirty-tree check. The ordinary unmarked repo root skips Python after three Git calls. Use git rev-parse --git-path lcb for the current worktree and check the committed policy even if deleted locally. Delegate ambiguous entries, including empty markers, links and special files, to the shared guard.

Register `guard --mode hook-gemini-pretool`. Allow only on exit 0 with the entire stdout equal to bytes 7b 7d 0a. Denials must include a specific actionable reason on stderr. The wrapper exits 2 on refusals, missing Python, a nonzero exit or malformed output. Preserve the specific reason in addition to a diagnostic fallback. Exercise write_file, replace and run_shell_command. Resolve file paths against the supplied working directory and respect dir_path or directory for shell calls. Refuse ambiguous, invalid or out-of-repository shell directories and unreadable tool inputs when enrolled. Preserve other hosts and keep the Gemini adapter unverified. Test actual file effects and tool responses separately from the overall Gemini CLI process exit.
