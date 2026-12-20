---
name: lcb-characterize-refactor
description: Use when extracting, splitting or refactoring legacy code across files while preserving behavior, callers, exports and runtime bindings. Do NOT use for contract changes, scope assessment alone, new features or race fixes.
---

# LCB Characterize Before Refactor

**Iron Law:** `NO SOURCE EDIT BEFORE CHARACTERIZATION COMMIT + lcb.py scope lock-tests.`

Initial plan only? Outline the gates without inspecting files.

## CLI Resolution

Locate `<lcb_root>/scripts/lcb.py` in order: skill-relative `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`. Invoke `python3 <lcb_root>/scripts/lcb.py --repo . ...`.

## 5-Step Wave Recipe

1. **Triage & Ground:** Run `lcb.py --repo . triage --targets <existing_and_planned_paths> --allowed-paths <src_and_test_globs>` (include planned new paths; pass `--allow-public-api` ONLY when the request explicitly authorizes an extraction preserving all public exports). Check exports/callers via `lcb.py --repo . ground --targets <files>`.
2. **Isolate (When Needed):** On a shared/main branch (not a worktree), create one with `lcb.py --repo . worktree create <slug>`, then merge commits back and pass `lcb.py --repo . worktree land-check --path <dir>` before finishing.
3. **Characterize & Lock (Commit 1):** Write characterization tests pinning public/subpath exports, runtime bindings, ownership maps, and caller invariants with **zero source edits**. Run tests AND the repo linter via `lcb.py --repo . verify -- <test_and_lint_cmd>` before `git commit` (tests only) and `lcb.py --repo . scope lock-tests --paths <test_glob>`. Prove each pin bites: break one pinned source line, `M=$(git stash create)`, restore it; `lcb.py --repo . prove-test --base-ref $M --test <path> -- <pytest_cmd>` must say `PROVEN` (pytest/unittest only; else `Prove_Test: NOT_RUN`). A wrapped command must be in `verify_commands` and skips the empty-oracle check. Never weaken locked tests. [Diagnose refusals](references/prove-test.md).
4. **Extract Wave (`<=10` Non-Test Files, Commit 2+):** For identical changes across six or more files, [use a codemod](references/codemod.md). Preserve exports, required docs/annotations and runtime invariants. Record existing defects in `QUIRKS.md` (`[file:line]`) without fixing them. Commit after scoped `lcb.py verify` and `lcb.py guard` pass. Defer slow repo-wide catalog/codegen until package gates pass.
5. **Full Package & Repo Static Gates:** Run package + consumer tests, typecheck, linter, and repo static/export/caller policy gates via `lcb.py --repo . verify -- <cmd> && lcb.py --repo . guard` before committing.

## 6 Hidden-Dep Checks

Audit: dynamic imports/registries, queues/outbox/webhooks, feature flags, DI/ownership maps/init order, codegen sources, external package consumers.

## Tier 1 Goldfish Gate (Fail-Closed)

Run `lcb.py --repo . goldfish pack` (writes `.lcb/goldfish_bundle.json`; never by hand; zero parent narrative). Dispatch a fresh-context reviewer ONLY in interactive sessions with sync spawns; in headless/single-turn runs or on error, NEVER wait on async subagents—set `Goldfish_Verdict: GOLDFISH_UNAVAILABLE` or `NOT_RUN` (never `"PASS"`).

## Required Wave Report

`Wave_ID`, `Baseline_Commit`, `Nontest_File_Count`, `Verification_Receipt`, `Prove_Test`, `Quirks_Logged`, `Goldfish_Verdict`.

## Red Flags

`"Extract before committing characterization tests"`, `"Skip repo lint, export-doc, or static gates"`, `"Fix quirk inside refactor"`.
