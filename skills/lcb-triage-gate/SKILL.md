---
name: lcb-triage-gate
description: Use when asked to rename public fields or assess schema changes. Start here to scope changes across unfamiliar files or packages. Check blast radius and rollback. Do NOT use for refactors, race fixes, writing SQL or typos.
---

# LCB Triage Gate

**Iron Law:** `NO DEEP READS, NO CLARIFYING QUESTIONS, NO SLOW TEST SUITES, AND NO SOURCE EDITS BEFORE lcb.py triage.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Triage first.** Planning only? Outline without inspection. Reuse valid active-wave scope only for identical targets and verification. Otherwise run without probes:
   `python3 <lcb_root>/scripts/lcb.py --repo . triage --targets <paths> --verification-cmd "<command>"`
   Record supplied verification without running it. Omit `--verification-cmd` if unspecified. Stop on conflicts. Never release scope to retry. For scope-only success report returned JSON and stop.
2. **Read the Criteria, Pick the Lane:**
   - `stop_criteria_triggered` and `warnings` never block. Name each `missing_oracle`, `mixed_tidy_and_fix` and `public_api_or_migration_seam` in the verdict. Inspect only targeted contracts, version/SDK parity and policy.
   - `IF door_kind == one_way`: plan Expand, Migrate, Contract as separate releases.
   - Protected write denied or scope tampered? Stop, even in Direct. [Who can act](references/stops.md).
   - `IF non_hotspot OR (<3 coupled states AND linear dataflow)`: set `Lane: Direct`.
   - `IF 2-3 coupled non-test files in 1 package`: `Lane: Plan` (`plan_required: true`, `wave_id: null`; returned `lane` wins overlaps). Before editing, reply with files, order and oracle. `plan_required` is advisory, not enforced by `guard.py`.
   - `IF coupled_nontest_files > 3 OR packages >= 2`: set `Lane: Wave`.
3. **Emit Structured 4-Part Triage Verdict:**
   - **1. Stop-Criteria & Seam Check:** Cite exact importer/fan-in counts, `door_kind`, persisted format/schema version and cross-language SDK parity, and caller-policy gates.
   - **2. Blast Radius & Hidden-Dep Flags:** Coupled packages, dynamic registries, codegen, external consumers.
   - **3. Lane Selection (`REQUIRED`):** `Git_Revert_Safe: YES|NO`, `Verification_Oracle: <cmd or MISSING>`, `Lane: Direct|Plan|Wave`.
   - **4. Scope Contract:** Exact `<worktree>/.lcb/scope.json` path (`lane`, `allowed_paths`) plus `plan_required` and `next_steps`.

## Rationalization Red Flags

- `"Ask clarifying questions before running triage"` -> Triage first.
- Defer slow suites and typechecks until scoped.
- `"The warning did not block, so skip it"` -> Report it with the exact contract at risk.
