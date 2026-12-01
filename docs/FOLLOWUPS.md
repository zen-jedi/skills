# Follow-ups

One line each: date, unit, what, why it was not done now.

- 2026-12-01 P0.U1: README "System Verification" should start with `python3 -m pip install -r requirements-dev.txt`; README is outside U1's may-touch list.
- 2026-12-01 P0.U3: shell directory targets are expanded to their tracked files for protected checks, so `cp x .` is denied in a repo whose root holds `.lcb-policy.json`; telling copy-into-dir from delete-dir needs per-command target kinds (fits U8 false-block work).
- 2026-12-01 P0.U3: without an active scope, a write after a dynamic `cd $X` is denied only when its relative target matches part of a tracked protected file; creating a new file there (`cd "$X" && touch 002.sql`) is not caught. CI (U7) is the backstop.
- 2026-12-01 P0.U3: `adapters/zcode/hooks/hooks.json` matcher lacks `MultiEdit`, so Claude Code never sends MultiEdit to the hook that now checks it; adapters are outside U3's may-touch list.
- 2026-12-01 P0.U3: without a scope the policy comes from HEAD, and HEAD-moving git commands (`reset`, `checkout <sha>`, `switch`, committing a policy removal via `update-index`) are not denied; blocking them would block normal branch work. CI on the PR base (U7) is the authoritative check.
- 2026-12-01 P0.U4: the re-triage subset check covers `allowed_paths` only; a writing `triage` can still drop `locked_test_paths`, raise `max_nontest_files`, or change `verification_cmd`, which loosens the scope without widening `allowed_paths`. The U4 contract defines widening by `allowed_paths`; CI on base `locked_tests` (U7) is the backstop for tests.
- 2026-12-01 P0.U4: `scope lock-tests --ref <later commit>` re-pins `locked_tests_base_ref` unchecked, so edits committed to locked tests drop out of the local guard's diff; `lock-tests` is outside U4's contract. CI (U7) diffs against the PR base.
