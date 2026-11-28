---
name: lcb-characterize-refactor
description: Use when extracting classes or subsystems out of large modules, refactoring coupled legacy code, or migrating modules in <=10-file waves while preserving public/subpath exports, runtime bindings, ownership maps, or caller invariants. Do NOT use for breaking public-API contract renames, isolated greenfield helpers, single-file typos, or manual SQL migrations.
---

# LCB Characterize Before Refactor

**Iron Law:** `NO SOURCE EDIT BEFORE CHARACTERIZATION COMMIT + lcb.py scope lock-tests.`

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## 5-Step Wave Recipe

1. **Triage & Ground:** Run `lcb.py --repo . triage --targets <existing_and_planned_paths> --allowed-paths <src_and_test_globs>` (include planned new paths; pass `--allow-public-api` ONLY when the request explicitly authorizes internal extraction preserving all public exports). Check exports/callers via `lcb.py --repo . ground --targets <files>`.
2. **Isolate (When Needed):** If on a shared/main branch (not already an isolated worktree), create one with `lcb.py --repo . worktree create <slug>`, then merge commits back and pass `lcb.py --repo . worktree land-check --path <dir>` before finishing.
3. **Characterize & Lock (Commit 1):** Write characterization tests pinning existing public/subpath exports, runtime bindings, ownership maps, and caller invariants with **zero source edits**. Run tests AND package linter (`oxlint`/repo lint) via `lcb.py --repo . verify -- <test_and_lint_cmd>` before `git commit` (tests only) and `lcb.py --repo . scope lock-tests --paths <test_glob>`, so locked tests pass final lint. Never weaken locked tests.
4. **Extract Wave (`<=10` Non-Test Files, Commit 2+):** Extract/refactor source modules preserving all exports, JSDoc on exported symbols, and runtime invariants. Log pre-existing defects in `QUIRKS.md` (`[file:line]`) without fixing them in structural commits. Commit each verified extraction wave (`git commit`) immediately after `lcb.py verify` + `lcb.py guard` pass on the scoped package gates; do NOT run slow repo-wide catalog/codegen scripts outside the target package before committing.
5. **Full Package & Repo Static Gates:** Run package + consumer tests (`vitest`), typecheck (`tsc --noEmit`), lint (`oxlint`), and repo static checks (`verify-export-jsdoc`, `verify-plugin-record-callers`) via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard` before committing.

## 6 Hidden-Dep Checks

Audit: dynamic imports/registries, queues/outbox/webhooks, feature flags, DI/WeakMap/init order, codegen sources, external package consumers.

## Tier 1 Goldfish Gate (Fail-Closed)

Write `.lcb/goldfish_bundle.json` (diff paths, `.lcb/scope.json`, `.lcb/verify_receipt.json`, `ground` output, `QUIRKS.md`; zero parent narrative) and dispatch a fresh-context reviewer if supported. If fresh spawn is unavailable or fails, set `Goldfish_Verdict: GOLDFISH_UNAVAILABLE` or `NOT_RUN` (never `"PASS"`).

## Required Wave Report

Include `Wave_ID`, `Baseline_Commit`, `Nontest_File_Count`, `Verification_Receipt`, `Quirks_Logged`, `Goldfish_Verdict`.

## Red Flags

`"Extract before committing characterization tests"`, `"Skip verify-export-jsdoc or static gates"`, `"Fix quirk inside refactor"`.
