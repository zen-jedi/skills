# P10.U1 — Deterministic doc-drift sensor, `scripts/lib/README.md` no-growth budget & CI ratchet parity

Round 2 draft for owner review. Read the shared contracts and owner decisions in `docs/drafts/phase-10.md`. Repository evidence below refers to `aa3f783`.

**Dependencies.** Independent. `U1` alone owns `scripts/lib/pack.py` (disjoint from `U2–U7`).

**May touch.** `scripts/lib/pack.py`, `README.md`, `SUPPORT.md`, `adapters/claude/README.md`, `tests/scenarios/release_matrix/README.md`, `scripts/lib/README.md`, and `.github/workflows/ci.yml`. Zero lines in `scripts/lib/guard.py`.

## Contract

Reconcile all active documentation drift and enforce it deterministically in `validate --strict` and CI per Owner Decision 3 (8 December 2026) and Claude Round-1 Point 1:

1. **Drop volatile byte/SHA-256 columns and reconcile counts (`L196`, `L55`).** Remove `Body Words`, `Body Bytes`, and `SHA-256` columns from the `README.md` `## Skills` table (`validate` and `pack_manifest.json` own skill budgets and hashes). Update `README.md:9` from `6` to `12 JSON schemas` and `README.md:26` from moved `[scripts/lib/guard.py:_check_run_command]` to `[scripts/lib/shell_guard.py:_check_run_command]`. Update `SUPPORT.md:59-60` to list all `13` CLI subcommands (`triage`, `scope`, `verify`, `guard`, `ground`, `worktree`, `validate`, `pack`, `goldfish`, `sandbox-profile`, `run`, `review`, `project`) and all `12` JSON schema files and stems, leaving the verbatim Phase 5 qualification section (`SUPPORT.md:5-54`) untouched.
2. **Close `L88` and `L142`.** Document `project_below_lcb_root` in `adapters/claude/README.md:68` (denying PreToolUse and blocking Stop when `$CLAUDE_PROJECT_DIR` lies below an lcb-managed root, naming the root to restart in). Replace the 9 dead relative links in `tests/scenarios/release_matrix/README.md:66-96` (unported `0be12d3` result directories) with plain text citing commit `0be12d3` (`codex/review-stable`), preserving the live link to `../results/release_matrix_caller/`.
3. **No-growth budget ratchet for `scripts/lib/README.md` (`L197`, `L198`).** Enforce `LIB_README_WORD_CEILING = 8700` (slightly below the `aa3f783` baseline of `8,716` words) with `DOC_BUDGET_MIN_HEADROOM = 0.05` (`(ceiling - words) / ceiling >= 0.05`, i.e., `<= 8,265` words) in `scripts/lib/pack.py:_validate_doc_budgets`. Emit `doc_word_budget_exceeded` when `words > ceiling` and `doc_budget_headroom_low` when headroom drops below `5.0%` (errors under `--strict`, warnings otherwise), and report metrics under `doc_budgets["scripts/lib/README.md"]`. Surgically tighten five non-frozen verbose bullets (`L23, L24, L43, L45, L50`) and document the new `pack.py` checks (`L85`) in `scripts/lib/README.md`, reducing it from `8,716` words (`76,137` bytes) to **`7,086` words (`66,370` bytes; `18.55%` headroom)** while preserving **all 290** original `[scripts/lib/<file>.py:<name>]` symbol references plus 5 new `pack.py` references (`295 > 250`) and leaving every frozen acceptance sentence and table untouched (`phase6/test_u1`, `phase6/test_u5`, `phase6/test_u6–u8`, `phase7/test_u1–u2`, `phase7/test_u4–u6`, `phase8/test_u1`, `phase8/test_u3–u4`, `phase9/test_u7`).
4. **Dynamic deterministic doc-drift validation (`scripts/lib/pack.py:_validate_doc_drift`).** Dynamically inspect `schemas/*.json` (`12` at U1 alone; `13` once `P10.U5` adds `alignment_review.schema.json`), `skills/*/SKILL.md` (`4`), and top-level CLI subcommands registered in `scripts/lcb.py:build_parser` via pure AST (`_discover_cli_subcommands`, never importing target repo code). Under `validate --strict`, fail with exit 3 on `doc_schema_count_drift` (`README.md` / `SUPPORT.md`), `doc_skill_count_drift` (`README.md`), `doc_volatile_skill_metadata` (`Body Bytes` / `SHA-256` column or 64-hex hash re-introduced in `README.md`), `doc_subcommand_drift` (`SUPPORT.md`), and `doc_broken_citation` (broken `[scripts/...:symbol]` or `[adapters/...:symbol]` bracket citation in `README.md`, verified via `ground._ground_citation`). Synthetic repos without those prose claims continue to pass unchanged.
5. **CI grounding and link parity (`L198`).** Add a `Ground docs and links` step to `.github/workflows/ci.yml` after `Validate` and before `Install bubblewrap` (preserving `Validate < install < probe < test` for `phase3/test_u4_findings.py:417`) that runs `ground --check-links --docs README.md SUPPORT.md "adapters/**/README.md" "scripts/**/README.md" "skills/**/SKILL.md" "tests/**/README.md" "docs/*.md"` (108 links, 0 broken; omitting only frozen root-transcluded `docs/specs/phase-5-support.md`) and `ground --diff <range> --check-links` enforcing zero broken links and zero stale/removed symbol citations in maintained docs.

## Evidence and acceptance

FOLLOWUPS `L55`, `L88`, `L142`, `L196`, `L197`, and `L198`. Verified code sites at `aa3f783`: `scripts/lib/pack.py:36-37,1058-1108`, `README.md:9,26,35-42`, `SUPPORT.md:59-60`, `adapters/claude/README.md:68`, `tests/scenarios/release_matrix/README.md:66-96`, `scripts/lib/README.md` (`96` lines / `8,716` words / `76,137` bytes / `290` unique refs), and `.github/workflows/ci.yml:34-36`.

Owner Decision 3 (8 December 2026) and Claude Round-1 Point 1. On `aa3f783 + U1`, all 24 existing unit and frozen doc/CI/validate acceptance test files (`723` tests, including `phase7/test_u6_lib_readme.py`, `phase9/test_u7_audit_recursion.py`, `phase6/test_u5_drive_budget.py`, `phase5/test_u5_qualification_record.py`, `tests/unit/test_validate_pack.py`, and `tests/unit/test_ci_workflow.py`) pass with 0 skips; `validate --strict --require-skills --builtin-collisions` passes with 0 errors and 0 warnings; `ground --check-links --docs ...` checks 108 links with 0 errors; `ruff check` is clean; `scripts/lib/guard.py` remains untouched (`2,433` lines, `+0`).

Acceptance file: `docs/drafts/acceptance/phase10/test_u1_doc_ratchet.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 12 failed, 1 passed, 0 skipped (the 1 passing case is the existing `ground --check-links` dead-link negative control) |
| With `p10u1-prototype.diff` | 13 passed, 0 skipped |
| Prototype size | 385 added and 25 removed lines (`+0` in `scripts/lib/guard.py`) |
| `scripts/lib/README.md` budget | `7,086` words / `8,700` ceiling (`18.55%` headroom `>= 5.0%`), `295` unique valid refs (`> 250`) |
| Mutant M1: disable `<5%` headroom check (`pack.py:_validate_doc_budgets`) | 13 collected / 1 failed (`test_u1_doc_ratchet.py:333`: `assert rc_low == 3 and out_low["ok"] is False`) |
| Mutant M2: disable schema-count drift check (`pack.py:_validate_doc_drift`) | 13 collected / 1 failed (`test_u1_doc_ratchet.py:234`: `assert {"README.md", "SUPPORT.md"} <= drift_paths`) |
| Mutant M3: disable volatile skill metadata check (`pack.py:_validate_doc_drift`) | 13 collected / 1 failed (`test_u1_doc_ratchet.py:269`: `assert rc_vol == 3 and out_vol["ok"] is False`) |
