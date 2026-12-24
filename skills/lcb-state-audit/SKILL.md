---
name: lcb-state-audit
description: Use when asked to audit cancellation, trace logout or diagnose a race across files. Use this skill for initial plans too. Check callbacks after partial teardown. Do NOT use for blast radius, single-file bugs, refactors or PR reviews.
---

# LCB State Audit

**Iron Law:** `NO FIX WITHOUT [file:line] CHAIN + ISOLATED FAILING REPRO TEST.`

**Entry Gate:** `IF coupled_states < 3 OR single_file THEN exit lcb-state-audit and patch directly.`

Planning only? Defer file inspection.

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Trace & Ground Citations:** Read all coupled handlers and lifecycle files. [Audit synchronous transitions](references/transitions.md) and async interleavings (in-flight promises settling after clear/release/re-register, stale owners/generations). Record repo-relative `<path>:<line>` chains and ground citations via `lcb.py --repo . ground --citations <path:line...>`.
2. **Audit Guarded Handlers First:** Inspect sibling handlers (readiness, result, turn-end, and session/abort cleanup) before claiming missing guards. List every guarded handler under `Leave As-Is`.
3. **Standalone Focused Repro (`<3s`):** Write a **new** isolated unit repro with minimal stubs (never mutate heavy e2e/composition suites). Confirm RED with ONLY that repro. **NEVER** rerun slow suites inside loops.
4. **Surgical Fix & Green Check:** Patch only the confirmed race/desync, confirm the focused repro turns GREEN (`<3s`), prove it with `lcb.py --repo . prove-test --test <repro_path> -- <pytest_cmd>` on the uncommitted fix (`PROVEN` only; pytest/unittest only, else `Prove_Test: NOT_RUN`), and lock the repro path in `<worktree>/.lcb/scope.json` when using scope guards. [Diagnose refusals](references/repro.md).
5. **Single Final Verification:** Run typecheck, repo linter (source + tests), and full package composition/integration suites **ONCE** via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard`, fixing lint/test errors. A wrapped command must be in `verify_commands` and skips the empty-oracle check.

## Tier 1 Goldfish Replay Verifier (Fail-Closed)

Run `lcb.py --repo . goldfish pack --no-scope` for `<worktree>/.lcb/goldfish_bundle.json` (no scope needed; never by hand; zero parent narrative). Dispatch a fresh replay verifier ONLY in interactive sessions with sync spawns; drop ungrounded claims as `FALSE_POSITIVE`. In headless/single-turn runs or on error, NEVER wait on async subagents—set `Goldfish_Replay_Verdict: GOLDFISH_UNAVAILABLE` or `NOT_RUN` (never `"PASS"`).

## Required 4-Section Report

1. **Event-Chain Table:** `Trigger | Guard [file:line] | Mutation [file:line] | Next State` (grounded via `lcb.py ground`).
2. **Structural Fix:** Discriminated union / generation token / guard (`State_Count >= 3`).
3. **Leave As-Is (`REQUIRED`):** Explicitly list audited guarded handlers (e.g., readiness, result, and turn/teardown) with the exact guard holding each invariant.
4. **Repro & Verdict:** `Repro_Test_Ref`, `Prove_Test`, `Verification_Receipt`, `Goldfish_Replay_Verdict`.

## Red Flags

`"Race is obvious without repro"`, `"Re-run slow composition suite inside edit loop"`, `"Skip Leave As-Is audit"`.
