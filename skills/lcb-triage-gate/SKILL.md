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
2. **Enforce Hard Stop-Criteria:**
   - `IF triage exits 4 (stop_for_human)`: **NEVER** edit files or bypass API/migration stops with `--allow-public-api`. Inspect only targeted contracts, version/SDK parity and policy. Report the 4-part verdict and `approval_request.message` for human signing. Stop.
   - Exit 4 or protected write denied? Stop even in Direct. [Check local and CI approvals](references/stops.md).
   - `IF non_hotspot OR (<3 coupled states AND linear dataflow)`: set `Lane: Direct`.
   - `IF git_revert_safe == NO OR oracle_missing`: set `Lane: Stop-for-Human`.
   - `IF 2-3 coupled non-test files in 1 package` (no stop): `Lane: Plan` (`plan_required: true`, `wave_id: null`; returned `lane` wins overlaps). Before editing, reply with files, order and oracle. `plan_required` is advisory, not enforced by `guard.py`.
   - `IF coupled_nontest_files > 3 OR packages >= 2`: set `Lane: Wave` (`<=10` non-test files per wave).
3. **Emit Structured 4-Part Triage Verdict:**
   - **1. Stop-Criteria & Seam Check:** Cite exact importer/fan-in counts, `door_kind`, persisted format/schema version and cross-language SDK parity, and caller-policy gates.
   - **2. Blast Radius & Hidden-Dep Flags:** Coupled packages, dynamic registries, codegen, external consumers.
   - **3. Lane Selection (`REQUIRED`):** `Git_Revert_Safe: YES|NO`, `Verification_Oracle: <cmd or MISSING>`, `Lane: Direct|Plan|Wave|Stop-for-Human`.
   - **4. Scope Contract:** Exact `<worktree>/.lcb/scope.json` path (`lane`, `allowed_paths`) plus `plan_required` and `next_steps`.

## Rationalization Red Flags

- `"Ask clarifying questions before running triage"` -> Triage first.
- Defer slow suites and typechecks until scoped.
- `"Pass --allow-public-api to unblock exit 4"` -> Only human-signed `--approval <tag>` lifts it.
