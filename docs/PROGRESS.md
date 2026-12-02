# Progress

Tick a line in the same commit that completes the unit. The Stop hook runs the acceptance file of every unit ever ticked here.

## Phase 0 (docs/specs/phase-0.md)

- [x] P0.U1 Pin dev tooling, ruff config, repo CI
- [x] P0.U2 Work with `.lcb/` ignored by git
- [x] P0.U3 Policy file read from git
- [x] P0.U4 Triage cannot widen or lift an active scope
- [x] P0.U9 Re-triage and lock-tests cannot loosen other scope fields
- [x] P0.U5 Oracle comes from policy and must execute tests
- [x] P0.U10 Count executed tests from a JUnit report
- [x] P0.U6 Human approval replaces `--allow-public-api`
- [x] P0.U7 CI mode enforces the policy
- [x] P0.U8 No false blocks; every deny says what to do next
- [x] P0.U11 Scope state survives deletion and replacement

## Phase 1 (docs/specs/phase-1.md)

- [x] P1.U1 Move shell-command analysis out of guard.py
- [x] P1.U2 A working Claude Code plugin adapter
- [x] P1.U3 Sandbox profile for Claude Code
- [x] P1.U4 verify runs only freshly compiled bytecode
- [ ] P1.U5 uv run wrappers and base test patterns
- [ ] P1.U6 Signed approval in CI; approval ids bind stop criteria
- [ ] P1.U7 Fail closed on a bad hook environment; docs
