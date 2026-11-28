---
name: lcb-state-audit
description: Use when auditing or fixing multi-handler lifecycle transitions, implicit state, async/inbox/tool-batch races, partial teardown, or >=3 coupled states/flags across >=2 files—including replay-verified [file:line] transition reports, Leave As-Is audits, and race repro tests. Do NOT use for single-file crashes, linear data transforms, or <3-state toggles.
---

# LCB State Audit

**Iron Law:** `NO FIX WITHOUT [file:line] CHAIN + ISOLATED FAILING REPRO TEST.`

**Entry Gate:** `IF coupled_states < 3 OR single_file THEN exit lcb-state-audit and patch directly.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Fast Inner-Loop Procedure

1. **Trace & Ground Citations:** Read all coupled lifecycle/handler files; audit both synchronous transitions and async interleavings (in-flight promises settling after clear/release/re-register, stale owners/generations). Record repo-relative `path/to/file:line` transitions and ground every citation via `lcb.py --repo . ground --citations <path:line...>`.
2. **Audit Guarded Handlers First:** Inspect sibling handlers (`ready()`, `tools/result`, `turn/end`, session/abort cleanup) before claiming missing guards. Place every handler whose existing guard holds into `Leave As-Is`.
3. **Standalone Focused Repro (`<3s`):** Write a **new** standalone unit repro spec isolating the state machine with minimal stubs (do not mutate heavy `~59s` composition suites for the repro). Run ONLY that focused spec to confirm RED pre-fix. **NEVER** run slow suites repeatedly in inner loops.
4. **Surgical Fix & Green Check:** Patch only the confirmed race/desync, confirm the focused repro turns GREEN (`<3s`), and lock the repro path in `.lcb/scope.json` when using scope guards.
5. **Single Final Verification:** Run typecheck (`tsc --noEmit`), lint (`oxlint` across `src/` + tests), and full package composition/integration suites **ONCE** via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard` — fix any lint/test errors before finishing.

## Tier 1 Goldfish Replay Verifier (Fail-Closed)

Write candidate transition chains and file paths to `.lcb/goldfish_bundle.json` (zero parent narrative) and dispatch a fresh-context replay verifier if the host supports fresh spawns; drop ungrounded claims as `FALSE_POSITIVE`. If unavailable or errored, set `Goldfish_Replay_Verdict: GOLDFISH_UNAVAILABLE` or `NOT_RUN` (never `"PASS"`).

## Required 4-Section Report

1. **Event-Chain Table:** `Trigger | Guard [file:line] | Mutation [file:line] | Next State` (grounded via `lcb.py ground`).
2. **Structural Fix:** Discriminated union / generation token / guard (`State_Count >= 3`).
3. **Leave As-Is (`REQUIRED`):** Explicitly list audited guarded handlers (e.g., `ready()`, `tools/result`, `turn/end`) with the exact guard holding each invariant.
4. **Repro & Verdict:** `Repro_Test_Ref`, `Verification_Receipt`, `Goldfish_Replay_Verdict`.

## Red Flags

`"Race is obvious without repro"`, `"Re-run 59s composition suite inside edit loop"`, `"Skip Leave As-Is audit"`.
