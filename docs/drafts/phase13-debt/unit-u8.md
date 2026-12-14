# P13.U8 — Local `guard` checks locked-test coverage per test, not per file

Status: **P13.U8** in `docs/specs/phase-13-debt.md` (unit id and spec file assigned at freeze, 2026-12-14). Repository line references are to `12e40f4`.

**Closes.** `docs/FOLLOWUPS.md` line 245 (P11.U1 review): "local `guard` under an active scope without `verification_cmd` checks coverage per locked file (`scripts/lib/scope_rules.py:oracle_problem` needs each file in `executed_test_files`), so `-k`/`--deselect` of one test in a locked file that defines several still passes locally while another test of that file runs; CI (`ci_guard._locked_test_violations`) checks every test."

**Dependencies.** None. Shares `scripts/lib/guard.py` with P13.U7 (P13.U8 touches `run_verification` only).

## Problem

- `scripts/lib/scope_rules.py:oracle_problem` (line 210), with no `scope.verification_cmd`, accepts a receipt when `tests_executed >= 1` and every file from `scripts/lib/scope_rules.py:locked_files` (line 154) appears in `executed_test_files`. One executed test from a locked file is enough.
- `scripts/lib/scope_rules.py:executed_test_files` (line 125) keeps only file names, and `scripts/lib/guard.py:run_verification` (line 676, the receipt at line 804) records nothing finer, so `guard` cannot tell which tests of the file ran.
- CI already lists every test of a locked file from its base copy (`scripts/lib/ci_guard.py:_static_tests`, line 282, called from `_expected_locked_tests`, line 521) and requires each one (`_locked_test_violations`, line 589).
- Measured on `12e40f4`, with or without a policy: under a scope locking `tests/test_app.py` (five tests: two functions, a two-case parametrized function, a class method), `verify` with `-k "not test_f_again"`, `-k "not TestApp"`, `--deselect tests/test_app.py::test_f_again`, the node id `tests/test_app.py::test_f` beside a trivial file, or a `conftest.py` that silently drops one item, passes and `guard` then exits `0`, `violations: []`.

## Contract

### 1. The receipt records executed node ids

`verify` adds one receipt field (and the same key in its stdout result):

- `executed_tests`: for a pytest run with a readable JUnit report, the sorted node ids of the executed (not skipped, not xfail) cases that `executed_test_files` accepts (the case's `file` attribute is an existing repository `.py` file and its `classname` is that file's module or a class in it). Node id: `<file>::<classes>::<name>`, where `<classes>` is the classname with the `<module>.` prefix removed and `.` replaced by `::` (empty for a module-level test), and `<name>` keeps its parameters (`tests/test_app.py::test_g[1]`). `null` whenever `executed_test_files` is `null` (other runners, unreadable report).
- Same corroboration as `executed_test_files`: it comes from lcb's own JUnit report (`verify_report_args`), with the forgery limit that report already documents (FOLLOWUPS line 246).
- `schemas/verify_receipt.schema.json` gains the optional property `executed_tests` (`type: ["array", "null"]`, items strings). `schema_version` stays `1.0`.

### 2. `oracle_problem` requires every statically listed locked test

Under an active scope with no `verification_cmd`, after today's two rules (counted tests, every locked file in `executed_test_files`), `oracle_problem` adds:

- Let `B` be the scope's `locked_tests_base_ref`, else `base_ref` (the commit `_locked_files_changed_between` diffs against). For each file `F` from `locked_files` that ends in `.py` and is a regular blob in `B`'s tree, list its tests with CI's own inventory: `ci_guard._static_tests(<F at B>, python_classes, python_functions)`, the patterns from `junit.base_pytest_patterns(root, B)`. A base copy that `ci_guard._module_disables_collection` exempts lists nothing (it stays required per file, as today).
- Every listed `(classes, func)` needs a receipt id `i` in `executed_tests` with `junit.node_id_is(i, junit.node_id_for(F, classes, func))` (any parametrized instance counts, as in CI's static check).
- A missing one is the existing violation `stale_or_missing_verify_receipt` (exit `3`, `verify_fresh: false`). Its `message` names the missing node ids (the first five, then "and N more") and keeps today's `Next:` text for `.py` locks ("run `verify` with a command that runs every locked test, without -k/--deselect/--ignore"). No new reason code: this is the same "the receipt does not verify the scope" condition P11.U1 already reports with this code.
- A receipt with no `executed_tests` key (written before this unit) counts as having executed none, so it is refused once and `verify` rewrites it.
- Unchanged: `scope.verification_cmd` set (the command match alone decides), the `tests_executed >= 1` rule, the per-file rule (still checked first, with its message), non-`.py` locks, `locked_files` selection, `PytestConfigError` handling, every `verify` exit code.

## Compatibility

- Byte-identical: `guard` results under a scope with a `verification_cmd`, with no scope, or with no locked `.py` file that `_static_tests` can list from; `verify` exit codes and every existing receipt field.
- Additive: the receipt and `verify` result gain `executed_tests`.
- Only adds refusals: a receipt that ran a strict subset of a locked file's listed tests is now `stale_or_missing_verify_receipt`.
- Frozen spec sentences amended:
  - `docs/specs/phase-11.md` line 83: "Under an active scope with no `verification_cmd`, `guard` accepts a receipt only if it executed at least one test and its new `executed_test_files` (an optional property in `schemas/verify_receipt.schema.json`) covers every tracked locked test file; otherwise `stale_or_missing_verify_receipt`." becomes "... covers every tracked locked test file and its `executed_tests` covers every test CI's static inventory (`_static_tests` at the locked base) lists in them; otherwise `stale_or_missing_verify_receipt`."
  - `docs/specs/phase-11.md` line 36 (results table): "a receipt that ran zero tests or whose new `executed_test_files` misses a tracked locked test file" becomes "a receipt that ran zero tests, whose `executed_test_files` misses a tracked locked test file, or whose `executed_tests` misses a test listed in one".
  - `docs/specs/phase-0.md` P0.U9: "A null `verification_cmd` is the built-in oracle: it requires executed tests covering the tracked locked test files" becomes "... covering every statically listed test of the tracked locked test files".
- Frozen acceptance: no assertion changes. Checked: `tests/acceptance/phase11/test_u1_scope_ci_and_tree_hash.py` (`test_trivial_oracle_beside_locked_tests_does_not_satisfy_guard` still refused, `test_honest_oracle_...` runs every locked test, `test_receipt_records_executed_test_files` pins only `executed_test_files`). No frozen acceptance test compares the receipt's key set. The implementing unit must still run the whole suite.
- Unit tests whose pinned behaviour changes (no assertion deleted; each hand-built receipt gains the matching `executed_tests`): `tests/unit/test_scope_rules.py` lines 182 and 415, and 552 if its locked set still holds a listable `.py` file (`oracle_problem(...) is None` with a receipt that lists the locked files but no node ids; the implementer confirms the exact set by running the file); other direct `oracle_problem` calls there already expect a refusal and stay as they are.
- `scripts/lib/README.md` (8,263 words, pin `<= 8,265`): the `Scope lock` bullet (line 36) reads "also requires executed tests covering every locked file."; recommended minimal edit: "covering every locked file" becomes "covering every listed locked test" (+1 word, 8,263 to 8,264, under the pin). Nothing else.

## May touch

`scripts/lib/scope_rules.py` (`oracle_problem`, new `executed_node_ids` beside `executed_test_files`), `scripts/lib/guard.py` (`run_verification`: one receipt field), `schemas/verify_receipt.schema.json` (one optional property), `scripts/lib/README.md` (the one phrase above), `tests/unit/test_scope_rules.py` (the three receipts above plus new cases), `docs/FOLLOWUPS.md` (resolve line 245), `docs/PROGRESS.md`. Not touched: `scripts/lib/ci_guard.py` (imported, not edited), `scripts/lib/junit.py`, `scripts/lib/triage.py`.

## Acceptance

`tests/acceptance/phase13/test_u8_local_per_test_locked_coverage.py` (staged at `docs/drafts/phase13-debt/acceptance/`), 16 items. Each builds a repository whose locked `tests/test_app.py` defines `test_f`, `test_f_again`, `test_g[1]`, `test_g[2]` and `TestApp::test_m`, triages a policy-less or policy scope with no `verification_cmd`, edits `src/app.py` and adds `tests/test_trivial.py`.

| Test | Items | Kind |
|---|---:|---|
| `test_partial_run_of_a_locked_file_does_not_satisfy_guard` | 10 | planted: `-k` function, `-k` class, `--deselect`, node-id selection, `conftest.py` silent drop, each with and without a policy. `verify` passes and its `executed_test_files` contains the locked file (so the per-file rule alone is met); `guard` must exit `3` `stale_or_missing_verify_receipt`, `verify_fresh: false`, naming the missing node id |
| `test_receipt_records_executed_node_ids` | 2 | new field: exact sorted node ids for a full run; `null` for `verify -- true` (no-policy case) |
| `test_full_run_still_satisfies_guard` | 2 | control: `tests_executed == 6`, `guard` exit `0` |
| `test_selection_that_keeps_every_locked_test_still_satisfies_guard` | 1 | control: `-k "not trivial"` (`tests_executed == 5`) passes: selection stays allowed when it covers every locked test |
| `test_verify_true_is_still_refused` | 1 | control: P11.U1's `tests_executed >= 1` rule |

## RED evidence

Scratch copy of `12e40f4`, `tests/acceptance/phase13/`, Python 3.14.4 and 3.11.18, identical outcome: **16 collected, 12 failed, 4 passed**; `ruff check` clean.

- All 10 `test_partial_run_...` items fail on `rc == 3`: `guard --mode cli` returns exit `0`, `violations: []` (the receipt's `executed_test_files` holds the locked file, which is all today's rule asks).
- Both `test_receipt_records_executed_node_ids` items fail with `KeyError: 'executed_tests'` (the field does not exist).
- The 4 controls pass today.

## Known limits

- Only tests `ast` lists are checked per test. Tests only the run can see (a `TestCase` subclass inherited from another module, tests made by assignment, doctests) keep the per-file rule locally; CI enumerates them through its probe (`pytest_deselected`, ordinary-item inventory), which `verify` does not install.
- Parametrized instances: as in CI's static check, one executed instance of `test_g` satisfies `test_g`; `-k "test_g and 1"` deselecting `test_g[2]` passes locally (CI catches it through its dynamic ids).
- `python_classes` / `python_functions` come from the root pytest configuration at `B` only (the same subdirectory-config limit as FOLLOWUPS line 248). A configuration committed in the change that stops collecting a listed test is refused (fail closed), as in CI.
- The node ids come from the JUnit report, which in-process code can forge (FOLLOWUPS line 246); this unit narrows what an honest-but-partial command can get away with, not what a malicious `conftest.py` can.
- A locked file added after `B` (not a blob at `B`) keeps the per-file rule; it already shows as a locked-file change.

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. Receipts written before this unit (no `executed_tests` key): (a) refused, treated as having executed no node ids; one more `verify` fixes it.
2. Where the inventory reads the locked file: (a) the blob at `B` (`locked_tests_base_ref`, else `base_ref`) with `B`'s pytest patterns, as CI reads the base commit.
3. Name and shape of the new receipt field: (a) `executed_tests`, sorted node id strings.
