---
name: lcb-triage-gate
description: Use when asked to rename public fields or assess schema changes. Start here to scope changes across unfamiliar files or packages. Check blast radius and rollback. Do NOT use for refactors, race fixes, writing SQL or typos.
---

# LCB Triage Gate

**Iron Law:** `NO DEEP READS, NO CLARIFYING QUESTIONS, NO SLOW TEST SUITES, AND NO SOURCE EDITS BEFORE lcb.py triage.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Triage first.** Initial plan only? Outline triage without inspection. Reuse valid triage only for unchanged targets in the active wave. Otherwise run:
   `python3 <lcb_root>/scripts/lcb.py --repo . triage --targets <paths>`
   Defer questions, slow tests and typechecks until `triage` writes `.lcb/scope.json`.
2. **Enforce Hard Stop-Criteria:**
   - `IF triage exits 4 (stop_for_human)`: **NEVER** pass `--allow-public-api` to bypass a breaking public-API or migration stop, and **NEVER** edit any file. Inspect only the targeted contract, version/SDK parity and policy files. Report the 4-part Triage Verdict plus `approval_request.message` for human signing, and stop.
   - On exit 4 or a protected write denial (even in Direct), stop and [distinguish local approval from CI approval](references/stops.md).
   - `IF non_hotspot OR (<3 coupled states AND linear dataflow)`: set `Lane: Direct`.
   - `IF git_revert_safe == NO OR oracle_missing`: set `Lane: Stop-for-Human`.
   - `IF 2-3 coupled non-test files in 1 package` (no hard stop): set `Lane: Plan` (`plan_required: true`, `wave_id: null`; `triage`'s `lane` field wins when rules overlap). Write a short edit plan (files, edit order, oracle) in the reply before editing; `plan_required` is advisory and not enforced by `guard.py`.
   - `IF coupled_nontest_files > 3 OR packages >= 2`: set `Lane: Wave` (`<=10` non-test files per wave).
3. **Emit Structured 4-Part Triage Verdict:**
   - **1. Stop-Criteria & Seam Check:** Cite exact importer/fan-in counts, `door_kind`, persisted format/schema version and cross-language SDK parity, and caller-policy gates.
   - **2. Blast Radius & Hidden-Dep Flags:** Coupled packages, dynamic registries, codegen, external consumers.
   - **3. Lane Selection (`REQUIRED`):** `Git_Revert_Safe: YES|NO`, `Verification_Oracle: <cmd or MISSING>`, `Lane: Direct|Plan|Wave|Stop-for-Human`.
   - **4. Scope Contract:** Exact `.lcb/scope.json` path (`lane`, `allowed_paths`) plus `plan_required` and `next_steps`.

## Rationalization Red Flags

- `"Ask clarifying questions before running triage"` -> Run `lcb.py triage` first.
- `"Run the full test suite to inspect impact"` -> Never run slow suites pre-triage.
- `"Pass --allow-public-api to unblock exit 4"` -> Forbidden; only a human-signed `--approval <tag>` lifts it.
