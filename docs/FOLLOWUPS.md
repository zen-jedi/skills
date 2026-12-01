# Follow-ups

One line each: date, unit, what, why it was not done now.

- 2026-12-01 P0.U1: README "System Verification" should start with `python3 -m pip install -r requirements-dev.txt`; README is outside U1's may-touch list.
- 2026-12-01 P0.U3: shell directory targets are expanded to their tracked files for protected checks, so `cp x .` is denied in a repo whose root holds `.lcb-policy.json`; telling copy-into-dir from delete-dir needs per-command target kinds (fits U8 false-block work).
- 2026-12-01 P0.U3: without an active scope, a write after a dynamic `cd $X` is denied only when its relative target matches part of a tracked protected file; creating a new file there (`cd "$X" && touch 002.sql`) is not caught. CI (U7) is the backstop.
- 2026-12-01 P0.U3: `adapters/zcode/hooks/hooks.json` matcher lacks `MultiEdit`, so Claude Code never sends MultiEdit to the hook that now checks it; adapters are outside U3's may-touch list.
- 2026-12-01 P0.U3: without a scope the policy comes from HEAD, and HEAD-moving git commands (`reset`, `checkout <sha>`, `switch`, committing a policy removal via `update-index`) are not denied; blocking them would block normal branch work. CI on the PR base (U7) is the authoritative check.
- 2026-12-01 P0.U9: a re-triage that adds locked test paths keeps the old `locked_tests_base_ref`, so a test committed after it shows as `locked_test_modified` until `scope lock-tests --ref HEAD` re-pins; making re-triage re-pin when old locked files are unchanged would avoid that step (U8 false-block work).
- 2026-12-01 P0.U9: a guarded re-triage with `--base-ref HEAD` still moves the scope's `base_ref`, hiding earlier committed non-test edits from `out_of_scope` and `nontest_file_cap_exceeded`; U9's contract covers only `locked_test_paths`, `max_nontest_files`, `verification_cmd` (and the locked base). CI on the PR base (U7) is the backstop.
- 2026-12-01 P0.U5: the empty-oracle check recognizes only direct pytest argv; a wrapped command (`sh -c "pytest && ruff"`, `make test`, `uv run pytest`) records `tests_executed: null` and skips it. With a policy such wrappers run only if `verify_commands` lists them; skills telling agents to combine tests and lint in one `verify` should say so (skills are outside U5's may-touch list).
