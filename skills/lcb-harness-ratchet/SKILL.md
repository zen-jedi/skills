---
name: lcb-harness-ratchet
description: Use when pruning bloated AGENTS.md/CLAUDE.md (>100 lines) and doc budgets, reconciling diff-scoped export/README drift, or adding static gates for recurring bugs. Do NOT use for full-repo doc rewrites, README bootstrapping, or one-off typos.
---

# LCB Harness Ratchet

**Iron Law:** `NEVER FIX A RECURRING BUG CLASS WITH PROSE ALONE — ADD A NEGATIVE-TESTED SENSOR + >=5% BUDGET HEADROOM + FULL lcb.py verify && guard.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## 1. Sensor Escalation Ladder

Pick the lowest rung making the defect class impossible:
1. Type, schema, or database constraint.
2. Custom lint rule with self-fixing error.
3. Repo static/architecture gate or negative-tested regression test.
4. Git or `lcb.py` hook.

Record `Sensor_Rejection_Proof`: confirm the new sensor/test **FAILS** against the unfixed defect and **PASSES** after the fix.

## 2. Diff-Scoped Doc Drift

Run `lcb.py --repo . ground --diff HEAD~1..HEAD --check-links`. Edit **ONLY** diff-scoped docs (including mandatory localized/i18n sibling docs when present in that package). **NEVER** edit nested architecture docs or unrelated packages outside the diff.

## 3. `AGENTS.md` 3-Slot Index Contract (`<=100` Lines / `<=950` Words)

- **Slot 1 — Essential Commands:** Preserve core workflow commands (install, test/coverage, typecheck, lint, build, doc-sync, and repo hygiene commands).
- **Slot 2 — Irreversible Invariants:** Preserve schema/format version guards (persisted schema/format version constants and compatibility constraints).
- **Slot 3 — Scoped Doc Pointers:** Preserve key references (architecture overview and scoped subsystem rule docs).

Ratchet the doc-budget manifest downward while keeping **`>=5%` headroom**: `(ceiling - words) / ceiling >= 0.05`.

## 4. Verification & Tier 1 Goldfish

Run all repo doc-budget, link/reference, type, export-doc, and package/doc test gates via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard`. When pruning `AGENTS.md` by `>20%`, run `lcb.py --repo . goldfish pack` (not a hand-written `goldfish_bundle`) for fresh-context checks or record `GOLDFISH_UNAVAILABLE` / `NOT_RUN`.

## Red Flags

`"Just add prose to AGENTS.md"`, `"Set budget headroom <5%"`, `"Skip repo doc gates or lcb verify"`.
