---
name: lcb-harness-ratchet
description: Use when turning recurring defects or review misses into lint rules and regression tests, pruning AGENTS.md or CLAUDE.md, or fixing existing README/export drift. Do NOT use for generating docs, feature work, one-off fixes or read-only reviews.
---

# LCB Harness Ratchet

**Iron Law:** `NEVER FIX A RECURRING BUG CLASS WITH PROSE ALONE — ADD A NEGATIVE-TESTED SENSOR + >=5% BUDGET HEADROOM + FULL lcb.py verify && guard.`

Planning only? Defer file inspection.

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## 1. Sensor Escalation Ladder

Pick the lowest effective rung:
1. Type, schema, or database constraint.
2. Custom lint rule with self-fixing error.
3. Repo static/architecture gate or negative-tested regression test.
4. Git or `lcb.py` hook.

Record `Sensor_Rejection_Proof`: the sensor/test **FAILS** before the fix and **PASSES** afterward.

## 2. Diff-Scoped Doc Drift

Cover the entire task with `lcb.py --repo . ground --diff <base>..<tip> --check-links`. For uncommitted work use `--diff <base>`. [Diagnose drift](references/drift.md). Edit **ONLY** scoped docs and required translations. **NEVER** edit nested architecture docs or unrelated packages.

## 3. `AGENTS.md` 3-Slot Index Contract (`<=100` Lines / `<=950` Words)

- **Slot 1 — Essential Commands:** Preserve install, test/coverage, typecheck, lint, build, doc-sync, and repo hygiene commands.
- **Slot 2 — Irreversible Invariants:** Preserve persisted schema/format version constants and compatibility constraints.
- **Slot 3 — Scoped Doc Pointers:** Preserve the architecture overview and scoped subsystem rule docs.

Ratchet the doc-budget manifest down, keeping **`>=5%` headroom**: `(ceiling - words) / ceiling >= 0.05`.

## 4. Verification & Tier 1 Goldfish

Run repo doc-budget, link/reference, type, export-doc, and package/doc test gates via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard`. A wrapped command must be in `verify_commands` and skips the empty-oracle check. When pruning `AGENTS.md` by `>20%`, run `lcb.py --repo . goldfish pack` (never hand-write `goldfish_bundle`) for fresh-context checks or record `GOLDFISH_UNAVAILABLE` / `NOT_RUN`.

## Red Flags

`"Just add prose to AGENTS.md"`, `"Set budget headroom <5%"`, `"Skip repo doc gates or lcb verify"`.
