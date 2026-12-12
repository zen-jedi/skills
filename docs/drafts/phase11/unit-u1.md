# P11.U1 — Active-scope invariant, CI partial-skip of locked tests, and `compute_tree_hash`

**Closes.** Owner decision D1 (`docs/FOLLOWUPS.md` line 240) and FOLLOWUPS lines 215, 218, 219, 223, 224 and 238. Repository line references identify `6fa79f7` (unchanged through `fdb0ca7`).

**Dependencies.** `P11.U0` (freeze). `U1` lands before `U2` (shared `scripts/lib/triage.py` and `scripts/lib/git_ops.py`, disjoint functions) and before `U3` (shared `scripts/lib/worktree.py`: `U1` changes `_verify_worktree_receipt`, `U3` only adds the `prove-test` registration in `register_subparsers`).

**May touch.** New `scripts/lib/scope_rules.py`; `scripts/lib/triage.py` (`_guarded_active_scope` only); `scripts/lib/guard.py` (net lines `<= 0`; the prototype is `-40`, 2433 to 2393); `scripts/lib/worktree.py` (`_verify_worktree_receipt`, drop the token comparison); `scripts/lib/ci_guard.py` (`_locked_test_violations` only); `scripts/lib/git_ops.py` (`compute_tree_hash` only); `schemas/verify_receipt.schema.json` (one optional property); `scripts/lib/README.md` (word-neutral, three bullets); the unit tests listed under "Changed unit tests"; new `tests/unit/test_scope_rules.py`. Not touched: `scripts/lcb.py`, `README.md`, `SUPPORT.md`, `.lcb-policy.json` handling in `scripts/lib/policy.py`.

## Contract

### 1. D1 — the active-scope lock holds without `.lcb-policy.json`

Whenever `read_active_scope(root)` returns a scope (`.lcb/scope.json`, or the `<git-dir>/lcb/` record), a writing `triage` applies the same lock it applies today under a policy, with or without a committed policy:

- lane `stop_for_human`, any lane outside `direct | plan | wave`, or a malformed scope: exit `3`, `code: "scope_locked"`, `details: {"lane", "scope_path"}` (plus `tampered` for a tampered record), and `.lcb/scope.json` is byte-identical afterwards. `--dry-run` is never blocked. Without a policy no approver exists, so the `Next:` text says a human reviews the stop and deletes `.lcb/scope.json` (or commits a policy with approvers and signs the `approval_request`); with a policy the text is unchanged.
- releasable lanes: `_carry_over_scope_fields`, `_loosened_fields` and `_widening_patterns` apply as under a policy — dropping a locked path, raising `max_nontest_files`, changing a non-null `verification_cmd`, or widening `allowed_paths` exits `3` `scope_widening_blocked` with `details.loosened` or `details.widening`; an identical or narrowing re-triage is accepted. [Historical draft; superseded 2026-12-12: a null→set `verification_cmd` change is also `scope_widening_blocked` — see `docs/specs/phase-0.md` P0.U9.]
- `scope lock-tests` on the active scope refuses to move `locked_tests_base_ref` past a change to a locked file (`scope_widening_blocked`, `details.changed_locked_files`), with or without a policy (today only with one: `scripts/lib/guard.py:464`).

The scope-less **and** policy-less path stays pass-through: no `.lcb/scope.json` and no record means `verify -- true` exits `0`, the pretool hook allows, and `guard --mode cli` still exits `2` `missing_scope`. The frozen tests that pin this (`tests/acceptance/phase0/test_u11_scope_tamper.py:82`, `tests/acceptance/phase8/test_u2_host_receipt.py:582`, `tests/acceptance/phase10/test_u6_host_review_replay.py:115`) keep passing. The scope record under `<git-dir>/lcb/` is still written only under a policy (`scripts/lib/triage.py:_handle_triage`), so deleting `.lcb/scope.json` in a policy-less repo still ends the scope: D1 covers the active scope, not tampering with it.

### 2. D1 / D5a — a trivial or unexecuted oracle does not satisfy `guard` under an active scope

`guard` (`cli`, `pre-commit`, `pre-push` and the Stop-hook modes that read the receipt) keeps every current receipt check and, under an active scope, adds `scope_rules.oracle_problem(root, receipt, scope)`:

- `scope.verification_cmd` set: the receipt's `cmd` must match it through `scope_rules.commands_match` (today's `_commands_match`, unchanged semantics: same string, same `shlex` tokens, or `sh -c` / `bash -c` of the exact command).
- `scope.verification_cmd` null: the receipt must have an integer `tests_executed >= 1` (so `verify -- true`, an unrecognized runner, gives `tests_executed: null` and does not count), and every tracked file present in the working tree that matches a `locked_test_paths` pattern must appear in the receipt's `executed_test_files`.

A failing check is the existing violation `stale_or_missing_verify_receipt` (exit `3`, `verify_fresh: false`), whose `message` names the missing locked file(s). This is the same code `guard` already uses for a receipt whose `cmd` does not match `verification_cmd`. It applies with or without a policy: the policy's `verify_commands` allow-list (`verify_command_not_allowed` at `verify` time) is unchanged and does not by itself stop `pytest tests/test_trivial.py`, `-k`, `--deselect` or `--ignore` (FOLLOWUPS line 219).

`verify` adds one receipt field, `executed_test_files`: for a pytest run with a readable JUnit report, the sorted repo-relative `.py` files of executed (not skipped) test cases, mapped from each case's `classname` to the longest dotted prefix that names an existing `<path>.py` under the repo root; `null` for every other runner and for an unreadable report. Like `tests_executed`, it comes from the report lcb owns; a test can rewrite its own JUnit attributes (`record_xml_attribute`), which is the same corroboration limit `scripts/lib/junit.py:executed_cases` documents. `schemas/verify_receipt.schema.json` gains the optional property (`type: ["array", "null"]`, items strings).

### 3. D5b — one command matcher

`scope_rules.commands_match` is the one matcher (it replaced the guard-local `_commands_match` of `6fa79f7`, kept in `guard.py` only as an import alias because `scripts/lib/goldfish.py` imports it from there, and the raw token comparison in `scripts/lib/worktree.py:_verify_worktree_receipt`; the README citation moved to `scope_rules.py`, see below). [Historical draft; implemented: the matcher is `scripts/lib/scope_rules.py:commands_match`, `guard.py` aliases it, and `_verify_worktree_receipt` calls it at `scripts/lib/worktree.py:205`; the old `_normalize_cmd` helper is gone.] `worktree land-check --path <wt>` therefore accepts the `bash -c <verification_cmd>` and `sh -c <verification_cmd>` receipts that `guard` accepts, and both still refuse a receipt for another command (`verify_receipt_cmd_mismatch` in `reasons`, exit `3`; `guard` `stale_or_missing_verify_receipt`).

### 4. D5c — `scope.json` matches the schema's enum and minimum

`scope_rules.validate_scope` (moved out of `guard.py`, which keeps `_validate_scope` as a facade import of `scripts/lib/scope_rules.py:validate_scope`) adds two checks from `schemas/scope.schema.json`: `lane` in `direct | plan | wave | stop_for_human`, and `max_nontest_files >= 0`. Either failure is exit `2` `invalid_scope` (the code every other malformed-scope refusal already uses) with `details: {"field", "value"}`; the pretool hook denies, as it does for any malformed scope.

### 5. D5 (CI) — every expected locked test must execute

In `scripts/lib/ci_guard.py:_locked_test_violations` (`scripts/lib/ci_guard.py:366`), a locked file whose tests `ast` lists passes only when **all** listed tests executed (call phase run, not skipped, and corroborated by the JUnit case), not when `any` did. A file whose tests `ast` cannot list keeps today's rule (one executed test from that file). The violation stays `locked_tests_not_run` with `path`, `missing_tests` (never reported), and a new `not_executed_tests` (reported but not executed, as node ids); the message says `k of its n tests did not execute`. `guard --mode ci --run-verify` exits `3`. The top-level `tests_executed` already reported by CI mode is unchanged and is pinned by the acceptance test (`2` for the clean change, `1` with one locked test skipped).

### 6. FOLLOWUPS 215 — `compute_tree_hash` with a tracked-then-ignored `.lcb/`

`scripts/lib/git_ops.py:compute_tree_hash` decides whether to add the `:!.lcb` exclude with `git check-ignore --no-index -q .lcb` instead of `git check-ignore -q .lcb` (`scripts/lib/git_ops.py:789`). Without `--no-index`, `check-ignore` calls a tracked `.lcb` "not ignored" even when `.gitignore` lists it; the exclude is then added and git refuses `add` because the pathspec names an ignored path. With `--no-index` only the ignore rules count, so a `.lcb` committed once and ignored later gets no exclude, and the existing `rm --cached` of `.lcb` from the copied index (`scripts/lib/git_ops.py:822`, unchanged) drops what `add -A` staged. The exclude cannot simply be dropped: with no real index (`real_index is None`) a non-ignored `.lcb/` would be hashed (frozen `tests/acceptance/phase6/test_u6_host_scope_placeholder.py:254` also fails then, because `add` opens an unreadable `.lcb/scope.json`). All 13 layouts of the audit script (`.review/report-audit/refute/d1_ignore_variants.sh`, untracked) hash, leave `.lcb` content out of the hash, and change with a source edit.

## Code sites at `6fa79f7`

- `scripts/lib/triage.py:1744` — the `read_policy_at(...) is None` early return that makes the lock policy-only.
- `scripts/lib/scope_rules.py:29` — `REQUIRED_SCOPE_KEYS`; `scripts/lib/scope_rules.py:validate_scope` (at `6fa79f7` these were `guard.py`'s `_REQUIRED_SCOPE_KEYS` and `_validate_scope`, with no enum or minimum check).
- `scripts/lib/scope_rules.py:commands_match` (at `6fa79f7`, `guard.py`'s `_commands_match`); `scripts/lib/guard.py:_check_verify_receipt` (takes only `scope_cmd`).
- `scripts/lib/guard.py:run_verification` builds the receipt (`scripts/lib/guard.py:739` holds `tests_executed`).
- `scripts/lib/guard.py:464` — `scope lock-tests` checks moved locked files only under a policy.
- `scripts/lib/worktree.py:205` — the command comparison, now `scripts/lib/scope_rules.py:commands_match` (at `6fa79f7` a raw token comparison through the since-removed `_normalize_cmd`).
- `scripts/lib/ci_guard.py:366` — `ran = any(...)`.
- `scripts/lib/git_ops.py:789` — `check-ignore` without `--no-index` decides the exclude; `scripts/lib/git_ops.py:822` is the `rm --cached` the fix relies on.
- `schemas/scope.schema.json:44` and `schemas/scope.schema.json:48` — `max_nontest_files` minimum and `lane` enum.

## `scripts/lib/README.md` (word-neutral)

Three bullets change, net `-2` words (8,264 to 8,262; frozen pin `<= 8,265` in `tests/acceptance/phase10/test_u1_doc_ratchet.py`). No limitation sentence and no frozen pinned sentence is removed.

- `Scope lock` (`scripts/lib/README.md:38`): "with a policy at the active scope's `base_ref`," becomes "under any active scope,"; "With a policy, `[scripts/lib/guard.py:_handle_scope_lock_tests]`" becomes "With a scope or policy, ..."; the final "Without a policy re-triage and `lock-tests` behave as before." (old legacy behaviour, not a limit of lcb) becomes "Without `verification_cmd`, `[scripts/lib/scope_rules.py:oracle_problem]` also requires executed tests covering every locked file."; "and then the record" becomes ", then the record".
- `CI mode` (`scripts/lib/README.md:24`): "reports `locked_tests_not_run` (with `missing_tests`) ... when none ran per both the probe and the JUnit report" becomes "(`missing_tests`, `not_executed_tests`) ... when any did not run per both ..."; "is still checked and needs one executed test" becomes "still needs one executed test".
- `Hash-bound verification` (`scripts/lib/README.md:83`): the citation became `[scripts/lib/scope_rules.py:commands_match]` (the old guard-local `_commands_match` of `6fa79f7` no longer resolves). `ground` resolves symbols by definition, so a re-exported name in `guard.py` does not resolve (measured: `symbol_not_found`, which fails frozen `tests/acceptance/phase7/test_u6_lib_readme.py` and `test_lib_readme_preserves_frozen_reference_and_sentence_pins` in `tests/acceptance/phase10/test_u1_doc_ratchet.py`). The README cites no `guard.py:_validate_scope`. The import alias in `guard.py` stays only for `scripts/lib/goldfish.py`.

## Acceptance

`tests/acceptance/phase11/test_u1_scope_ci_and_tree_hash.py` (staged at `docs/drafts/acceptance/phase11/`), 48 items:

| Group | Items | Planted failure or control |
|---|---:|---|
| Re-triage lock, no policy | 5 | `stop_for_human` lift (`scope_locked`), drop locked tests / raise cap (`loosened`), widen to `**` (`widening`); identical re-triage passes (control) |
| Scope-less pass-through | 1 | `verify -- true` exits 0, hook allows, `guard` `missing_scope` (control) |
| Trivial oracle | 13 | `verify -- true` with and without locked tests (the second isolates the `tests_executed >= 1` rule); trivial file, `-k`, `--deselect`, `--ignore` with and without a policy; honest run with `tests_executed == 3` (control, both modes); `executed_test_files` shape |
| `scope lock-tests` | 3 | rebase onto a commit that edited a locked test, with and without a policy (`scope_widening_blocked`, `changed_locked_files`; the policy case is a control); rebase over unchanged locked files without a policy (control) |
| Command matcher | 3 | `bash -c` and `sh -c` receipts pass `land-check`; a receipt for another command fails both |
| Scope schema | 3 | `lane: "stop-for-human"`, `lane: "Direct"`, `max_nontest_files: -5` |
| CI partial skip | 4 | `conftest.py` skips `test_f_again` or `test_f` (`not_executed_tests`, `tests_executed == 1`); all skipped (control); clean change `tests_executed == 2` (control) |
| `compute_tree_hash` | 15 | 13 layouts (12 are controls); tracked-then-ignored end to end with and without a policy |
| Self-count | 1 | collects exactly 48 |

## Changed unit tests

D1 reverses behaviour these tests pin. No assertion is deleted: each legacy test now asserts the refusal, then the way out (delete the scope, or a rebase over unchanged files), so the commit body lists them.

- `tests/unit/test_scope_lock.py:128` `test_legacy_repo_retriage_may_still_widen_and_lift`, renamed `..._is_locked_like_a_policy_repo`: widening gives `scope_widening_blocked`, lifting `stop_for_human` gives `scope_locked`; after the scope is deleted, triage passes.
- `tests/unit/test_scope_fields.py:110` `test_legacy_repo_retriage_resets_omitted_fields`, renamed `..._keeps_omitted_fields`: changing `verification_cmd` is `scope_widening_blocked`, and a plain re-triage keeps `locked_test_paths` and the cap.
- `tests/unit/test_scope_fields.py:137` `test_legacy_lock_tests_may_still_move_the_base`, renamed `..._moves_the_base_only_past_unchanged_locked_files`: the rebase onto an edited locked test is refused; a rebase over a source-only commit still moves the base.
- `tests/unit/test_approval.py:254` `test_legacy_repo_keeps_allow_public_api`: the second triage over the `stop_for_human` scope is `scope_locked`; after the scope is deleted, `--allow-public-api` still passes.
- `tests/unit/test_triage.py:42` and `tests/unit/test_triage.py:194`: the tests triage several times in one repo, so they delete `.lcb/scope.json` between steps (a human ending the previous scope). Every lane assertion is unchanged.
- `tests/unit/test_verify_guard.py:222` and `tests/unit/test_verify_guard.py:309`: the hand-written scopes gain `verification_cmd` matching the `verify -- python -c pass` the tests run (as lines 101, 953 and 1164 of that file already do), because without it the receipt counts no tests and the oracle rule refuses it.

## Mutants

| ID | Mutation (on the prototype) | Killed by (measured) |
|---|---|---|
| `U1-M1` | `ci_guard._locked_test_violations`: `ran = not not_executed` back to `any(...)` | `test_ci_refuses_a_conftest_that_skips_one_of_two_locked_tests` (2/2) |
| `U1-M2` | `scope_rules.guarded_active_scope`: return `None` when no policy (restore `triage.py:1744`) | `test_retriage_cannot_lift_stop_for_human_without_policy`, `test_retriage_cannot_loosen_or_widen_an_active_scope_without_policy` (3/3) |
| `U1-M3` | `compute_tree_hash`: `check-ignore` without `--no-index` (the base bug) | `test_compute_tree_hash_under_every_lcb_layout[tracked_then_ignored]`, `test_tracked_then_ignored_lcb_end_to_end` (2/2) |
| `U1-M4` | `compute_tree_hash`: always add the `:!.lcb` exclude | five layouts (`tracked_then_ignored`, `symlink_ignored`, `global_excludes_xdg`, `file_named_lcb`, `anchored_no_slash`), `test_tracked_then_ignored_lcb_end_to_end` (2/2) |
| `U1-M5` | `scope_rules.validate_scope`: drop the `lane` enum check | `test_hand_edited_scope_outside_the_schema_is_invalid[lane-*]` (2/2) |
| `U1-M6` | `scope_rules.validate_scope`: drop the `max_nontest_files >= 0` check | `test_hand_edited_scope_outside_the_schema_is_invalid[max_nontest_files--5]` |
| `U1-M7` | `worktree._verify_worktree_receipt`: compare raw `shlex` tokens again | `test_land_check_accepts_the_shell_c_receipt_guard_accepts` (2/2) |
| `U1-M8` | `scope_rules.oracle_problem`: skip the `tests_executed >= 1` rule | `test_verify_true_under_an_active_scope_does_not_satisfy_guard_without_policy[no_locked_tests]` (survived the first run, where every `verify -- true` scope had locked tests; that case was added for it) |
| `U1-M9` | `scope_rules.oracle_problem`: skip the locked-file coverage rule | `test_trivial_oracle_beside_locked_tests_does_not_satisfy_guard` (8/8) |
| `U1-M10` | `guard.run_verification`: omit `executed_test_files` | `test_receipt_records_executed_test_files`, `test_honest_oracle_under_an_active_scope_passes_with_executed_count` (2/2) |
| `U1-M11` | `guard._handle_scope_lock_tests`: check moved locked files only under a policy again | `test_lock_tests_cannot_rebase_onto_an_edited_locked_test[no_policy]` |

## Evidence

Measured on 2026-12-09 in throwaway clones of `fdb0ca7` with `P11.U0` applied (`base`) and with `docs/drafts/phase11/p11u1-prototype.diff` applied on top (`proto`). The diff covers 13 files, +248/-135, and applies to `base` with `git apply --check`.

- Acceptance file, 48 collected: `base` 26 failed / 22 passed (the 22 are the regression controls, the policy cases of the lock-tests and honest-run tests, 12 layouts and the self-count); `proto` 48 passed, both plainly and with `CLAUDE_PROJECT_DIR` exported; Python 3.11 collects 48; `ruff check` clean.
- Gate counts the tests pin: CI `tests_executed` is `2` for the clean change and `1` with one locked test skipped; the honest local run records `tests_executed == 3`.
- Mutants: 11 of 11 killed (table above). `U1-M8` survived the first run and is killed by the `no_locked_tests` case added for it.
- `proto`: `validate --strict --require-skills --builtin-collisions` ok; `ruff check scripts tests` clean; `scripts/lib/guard.py` 2433 to 2393 lines; `scripts/lib/scope_rules.py` 173 lines.
- Words: `scripts/lib/README.md` 8,264 to 8,262; `README.md` 4,013 and `SUPPORT.md` 3,714 unchanged. Every `[scripts/lib/...]` citation in `scripts/lib/README.md` resolves with `ground --citations`. The CI link step `ground --check-links --docs ...` is ok. CI's `ground --diff HEAD~1..HEAD` on a simulated U1 commit reports only `missing_file` entries, which the workflow filters.
- Frozen pass-through tests pass on `proto`: `tests/acceptance/phase0/test_u11_scope_tamper.py`, `tests/acceptance/phase8/test_u2_host_receipt.py`, `tests/acceptance/phase10/test_u6_host_review_replay.py`, `tests/acceptance/phase6/test_u6_host_scope_placeholder.py`, `tests/acceptance/phase7/test_u6_lib_readme.py`, `tests/acceptance/phase10/test_u1_doc_ratchet.py`.
- Full suite on `proto` (`pytest -n 6 tests`, including every frozen acceptance phase and the phase-11 file): 2,636 passed, 0 failed, 0 errors. On a loaded machine `test_ci_workflow_runs_ground_check_links_and_diff` can exceed its own 170 s subprocess timeout; that happened once in an isolated rerun and is load, not the unit (`ground --diff` alone takes 82 s).
- Two prototype dead ends, recorded so the unit does not retry them. (1) Dropping the `:!.lcb` exclude outright fails frozen `tests/acceptance/phase6/test_u6_host_scope_placeholder.py:254` (`git add` opens an unreadable `.lcb/scope.json`). (2) Keeping the old guard-local `_commands_match` citation in the README through an import alias fails frozen `tests/acceptance/phase7/test_u6_lib_readme.py` (`symbol_not_found`; hence `[scripts/lib/scope_rules.py:commands_match]`).
