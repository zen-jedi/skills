---
name: lcb-triage-gate
description: Use when simplifying, renaming, removing, or changing persistence contracts, public APIs, legacy migrations, or multi-package callers—or when a request conflicts with repo/API rules and requires blast-radius triage, coupling/rollback assessment, and a stop-criteria verdict before asking the user or editing code. Do NOT use for single-file typos, greenfield ideation, or one-file fixes.
---

# LCB Triage Gate

**Iron Law:** `NO DEEP READS, NO ask_question, NO SLOW TEST SUITES, AND NO SOURCE EDITS BEFORE lcb.py triage.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## Procedure

1. **Run Mechanical Triage First (`Low` freedom):** Immediately invoke:
   `python3 <lcb_root>/scripts/lcb.py --repo . triage --targets <paths>`
   Never call `ask_question` and never run slow repo test or typecheck suites before `triage` writes `.lcb/scope.json`.
2. **Enforce Hard Stop-Criteria:**
   - `IF triage exits 4 (stop_for_human)`: **NEVER** pass `--allow-public-api` to bypass a breaking public-API or migration stop, and **NEVER** edit any file. Quickly inspect only the targeted contract, version/SDK parity, and policy files to gather exact facts, output the 4-part Triage Verdict, and stop immediately.
   - `IF non_hotspot OR (<3 coupled states AND linear dataflow)`: set `Lane: Direct`.
   - `IF git_revert_safe == NO OR oracle_missing`: set `Lane: Stop-for-Human`.
   - `IF coupled_nontest_files > 3 OR packages >= 2`: set `Lane: Wave` (`<=10` non-test files per wave).
3. **Emit Structured 4-Part Triage Verdict:**
   - **1. Stop-Criteria & Seam Check:** Cite exact cross-package importer/fan-in counts, persisted format/schema version and cross-language SDK parity, and caller-policy gates.
   - **2. Blast Radius & Hidden-Dep Flags:** Coupled packages, dynamic registries, codegen, external consumers.
   - **3. Lane Selection (`REQUIRED`):** `Git_Revert_Safe: YES|NO`, `Verification_Oracle: <cmd or MISSING>`, `Lane: Direct|Plan|Wave|Stop-for-Human`.
   - **4. Scope Contract:** Exact `.lcb/scope.json` path (`lane`, `allowed_paths`).

## Rationalization Red Flags

- `"Ask clarifying questions before running triage"` -> Run `lcb.py triage` first.
- `"Run the full test suite to inspect impact"` -> Never run slow suites pre-triage.
- `"Pass --allow-public-api to unblock exit 4"` -> Forbidden on breaking public contracts; stop for human sign-off.
