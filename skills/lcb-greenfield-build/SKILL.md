---
name: lcb-greenfield-build
description: Use when building an approved spec in an empty directory or implementing a new module in waves, including project init, strict types, database constraints and acceptance. Do NOT use for vague briefs, standalone helpers or legacy rewrites.
---

# LCB Greenfield Build

**Iron Law:** `NO WAVE LANDS UNTIL ITS ORACLE WENT RED, THEN GREEN, UNDER lcb.py.`

For initial plans only, outline gates without searching for files.

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Confirm the Spec:** Require an approved spec. For an lcb project spec, `lcb.py --repo . project spec-check --spec <file> --require-approval` must exit 0. Without an approved spec, stop and plan one first; never invent requirements while building.
2. **Initialize:** For a project spec on an empty directory, run `lcb.py --repo . project init --spec <file>`; it captures the first behavioral check, RED for every claim. For a new module inside an existing repository, run `lcb.py --repo . triage --targets <planned_paths>` and write each wave's failing test first.
3. **Build in Waves (`<=10` Non-Test Files):** Layers depend one way (interface -> domain -> storage; never upward). Use strict types at every boundary and state database invariants as `CHECK`/`UNIQUE`/`NOT NULL` constraints, not application code. After each wave run `lcb.py --repo . project check --spec <file>`, or `lcb.py --repo . verify -- <test_cmd>` then `lcb.py --repo . guard` for a module. For a sliced plan use `lcb.py --repo . run start --plan <plan.json>`, claim a wave with `lcb.py --repo . run resume --worker <name>` and deliver it with `lcb.py --repo . run resume --token <token>`.
4. **Accept:** For a project spec run `lcb.py --repo . project accept --spec <file>`. A `partial` receipt is a failure, never a pass; fix the named problem and accept again. [Diagnose partial receipts](references/acceptance.md).

## Required Wave Report

`Wave_ID`, `Nontest_File_Count`, `Check_Status`, `Receipt_Status`, `Epistemic_Level`.

## Red Flags

`"Add the constraint in application code later"`, `"Skip project check between waves"`, `"Treat a partial receipt as accepted"`.
