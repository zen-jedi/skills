---
name: lcb-harness-ratchet
description: Use when pruning or ratcheting bloated AGENTS.md/CLAUDE.md (>100 lines) and doc-budget manifests, reconciling diff-scoped export/README drift, or adding deterministic static gates or tests to block a recurring defect class. Do NOT use for full-repo doc rewrites, bootstrapping directory READMEs, or isolated one-off typos.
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

Run `lcb.py --repo . ground --diff HEAD~1..HEAD --check-links`. Edit **ONLY** diff-scoped docs (including mandatory package i18n siblings such as `README.zh.md` and `README.i18n.yaml` when present). **NEVER** edit `docs/AGENTS.md` or unrelated packages.

## 3. `AGENTS.md` 3-Slot Index Contract (`<=100` Lines / `<=950` Words)

- **Slot 1 — Essential Commands:** Preserve core workflow commands (`pnpm install`, `test:coverage`, `typecheck`, `lint`, `build:check`, `doc-sync`, `hygiene`).
- **Slot 2 — Irreversible Invariants:** Preserve schema/format version guards (`SESSION_FORMAT_VERSION`).
- **Slot 3 — Scoped Doc Pointers:** Preserve key references (`docs/architecture.md`, `docs/AGENTS.md`).

Ratchet the doc-budget manifest downward while keeping **`>=5%` headroom**: `(ceiling - words) / ceiling >= 0.05`.

## 4. Verification & Tier 1 Goldfish

Run all doc-budget, doc-ref, concrete-term, type, export-JSDoc, and package/doc test gates via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard`. When pruning `AGENTS.md` by `>20%`, write `.lcb/goldfish_bundle.json` for fresh-context invariant verification or record `GOLDFISH_UNAVAILABLE` / `NOT_RUN`.

## Red Flags

`"Just add prose to AGENTS.md"`, `"Set budget headroom <5%"`, `"Skip doc-sync or lcb verify"`.
