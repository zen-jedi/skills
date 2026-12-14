# P13.U9 — A file path triage writes into `allowed_paths` admits that file only

Status: **P13.U9** in `docs/specs/phase-13-debt.md` (unit id and spec file assigned at freeze, 2026-12-14). Repository line references are to `12e40f4`.

**Closes.** `docs/FOLLOWUPS.md` line 252 (P11.U2): "`triage --targets app/users/[id]/page.tsx` writes the bracket string itself into `scope.allowed_paths` (pinned by `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py`), and `_matches_glob` reads it as literal-or-class, so the scope also admits `app/users/i/page.tsx` and `app/users/d/page.tsx`".

**Dependencies.** None. Disjoint from P13.U7 and P13.U8 except `scripts/lib/guard.py` (P13.U9 touches only the two `allowed_paths` match sites).

## Problem

- `scripts/lib/triage.py:_resolve_targets` (line 385) treats a target that names an existing file as literal (`has_glob` is false when the normalized path is a repository file) and adds the raw path to the default allowed globs (`_add_glob(rel)`, line 456). `scripts/lib/triage.py:_handle_triage` copies those into `scope.allowed_paths` (lines 2154-2163), together with temporally coupled paths and matched tests, all raw.
- `scripts/lib/triage.py:_matches_glob` (line 240) reads any entry containing `*`, `?` or `[` as a glob; since P11.U2 a bracket expression matches its own text **or** one character of its class (`_glob_to_regex`, line 157). So the literal target `app/users/[id]/page.tsx` in `allowed_paths` also admits `app/users/i/page.tsx` and `app/users/d/page.tsx`, and a target file named `src/what?.ts` admits `src/whatX.ts`.
- The two consumers are `scripts/lib/guard.py:_evaluate_guard` (`in_allowed`, line 987) and `scripts/lib/guard.py:_check_proposed_write` (line 1324, every pretool write decision, shell write targets included).
- The frozen spec already promises the narrow reading: `docs/specs/phase-11.md` P11.U2, "A `triage --targets` value naming an existing file is literal". The frozen acceptance pins the raw string: `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py::test_triage_targets_accept_bracket_literal_paths` asserts `target in out["scope"]["allowed_paths"]`.
- Measured on `12e40f4`: after `triage --targets app/users/[id]/page.tsx`, edits to `app/users/i/page.tsx` and `app/users/d/page.tsx` produce no `out_of_scope` and the pretool hook allows writing them; the same for `src/whatX.ts` beside the target `src/what?.ts`.

## Contract

### 1. Triage records which `allowed_paths` entries are literal

- When triage builds `allowed_paths` itself (no `--allowed-paths`, releasable lane), every **file path** it adds (a `--targets` value resolved as an existing file, a temporally coupled path, a matched test) whose normalized text contains `*`, `?` or `[` is also listed in a new scope field `literal_paths`: sorted, without duplicates, a subset of `allowed_paths`.
- The raw path stays in `allowed_paths` exactly as today (the frozen pin holds).
- `literal_paths` is written only when non-empty, so every scope whose file paths have no glob characters is byte-identical to today (same keys). It appears in `.lcb/scope.json`, in the `<git-dir>/lcb/` record (which copies the scope), and in `triage`'s stdout `scope`, `--dry-run` included. `scope lock-tests` and the other scope rewriters keep it (they rewrite the whole object).
- Never literal: values passed with `--allowed-paths` (a human-written glob keeps P11.U2's literal-or-class reading), glob targets (`app/users/[id]/*.tsx`, a target that names no file), directory targets (`<dir>/**`).
- `schemas/scope.schema.json` gains the optional property `literal_paths` (`type: array`, items `string`, `minLength: 1`). `scope_rules.validate_scope` refuses a present `literal_paths` that is not a list of strings: exit `2` `invalid_scope`, `details: {"field": "literal_paths"}` (the existing code for a malformed scope). An entry that is not in `allowed_paths` has no effect.

### 2. A literal entry matches only itself

One helper, `scope_rules.allowed_by_scope(rel, scope)`, replaces the two `any(_matches_glob(rel, pat) for pat in allowed_paths)` checks in `guard.py` (both `rel` and its resolution in `_evaluate_guard`; the write target in `_check_proposed_write`):

- An `allowed_paths` entry listed in `literal_paths` matches `rel` when the normalized `rel` equals it or lies below it (`<entry>/...`): the rule `_matches_glob` already applies to a pattern with no glob characters. Neither `_glob_to_regex` nor the legacy class translation is consulted for it.
- Every other entry matches through `_matches_glob`, unchanged.
- Results: a sibling the literal entry used to admit is `out_of_scope` in `guard` (exit `3`, existing code) and the pretool hook denies writing it with the existing "Blocked write outside allowed_paths" reason. The target itself stays admitted.
- Triage's own coverage checks use the same helper: the temporally coupled / matched-test additions (`triage.py` lines 2157 and 2162) and `_widening_patterns`.

### 3. Re-triage cannot turn a literal entry back into a glob

In `_widening_patterns` (line 1860), a new `allowed_paths` entry equal to an active-scope entry is covered only if the active scope does not list it in `literal_paths` or the new scope does too. A literal entry re-requested as a glob (for example `triage --targets app/users/[id]/page.tsx --allowed-paths app/users/[id]/page.tsx` over a scope that holds it literally) is widening: exit `3` `scope_widening_blocked`, the entry in `details.widening`, `.lcb/scope.json` byte-identical (the existing code and keys). Turning a glob entry into a literal one is narrowing and is accepted. A new entry listed in the new `literal_paths` counts as a glob-free file name for the existing coverage rule.

## Compatibility

- Byte-identical: every scope, `guard` result and hook decision for targets, coupled paths and matched tests without `*`, `?` or `[`; every `--allowed-paths` value; `protected_paths`, `locked_tests`, `locked_test_paths` and `readonly_paths` matching (a protected or locked pattern never covers less, as P11.U2 requires); `_matches_glob` itself.
- Scopes written before this unit have no `literal_paths` and keep today's reading until a human releases and re-triages, or re-runs the same triage (narrowing, accepted).
- Only narrows trust: the change removes admissions, never adds one.
- Frozen acceptance: no assertion changes. `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py` keeps passing: `test_triage_targets_accept_bracket_literal_paths` (raw string still in `allowed_paths`), `test_bracket_literal_allowed_paths_admit_the_edit` (all four cases pass `--allowed-paths`, and the target itself is admitted in any case), `test_planted_literal_sibling_pattern_does_not_widen_scope`, `test_protected_bracket_literal_is_denied_and_class_semantics_kept` (protected paths untouched). `tests/unit/test_triage.py:585` (`_matches_glob("app/users/[id]/page.tsx", "app/users/i/page.tsx") is True`) pins the glob matcher, which is unchanged.
- Frozen spec sentences amended:
  - `docs/specs/phase-11.md` line 38 (results table), "Literal paths match themselves; bracket classes still match one character." becomes "Literal paths match themselves; bracket classes still match one character, except in an `allowed_paths` entry triage wrote from a file path (listed in `literal_paths`), which matches only that path."
  - `docs/specs/phase-11.md` line 91, "A `triage --targets` value naming an existing file is literal;" becomes "A `triage --targets` value naming an existing file is literal, and stays literal in the scope (`literal_paths`);".
- `scripts/lib/README.md`: no change required (no cited symbol moves; `_matches_glob` stays).

## May touch

`scripts/lib/triage.py` (`_resolve_targets` return value, the `allowed_paths` block of `_handle_triage`, `_widening_patterns`), `scripts/lib/scope_rules.py` (`validate_scope`, new `allowed_by_scope`), `scripts/lib/guard.py` (the two `allowed_paths` match sites only), `schemas/scope.schema.json` (one optional property), `tests/unit/test_triage.py` and `tests/unit/test_scope_rules.py` (new cases only), `docs/FOLLOWUPS.md` (resolve line 252), `docs/PROGRESS.md`. Not touched: `_matches_glob`, `_glob_to_regex`, `scripts/lib/policy.py`, `scripts/lib/driver_adapters.py`, `scripts/lib/shell_guard.py`.

## Acceptance

`tests/acceptance/phase13/test_u9_literal_target_paths.py` (staged at `docs/drafts/phase13-debt/acceptance/`), 10 items, on a repository holding `app/users/[id]/page.tsx`, `app/users/i/page.tsx`, `app/users/d/page.tsx`, `src/what?.ts`, `src/whatX.ts` and `src/a.py`:

| Test | Items | Kind |
|---|---:|---|
| `test_a_literal_target_admits_only_itself` | 2 | planted: after `triage --targets <bracket or ? path>`, its class siblings are `out_of_scope` in `guard --mode cli` and denied by `hook-zcode-pretool`; the target is not `out_of_scope`. Asserts the frozen pin (raw string in `allowed_paths`) on the way |
| `test_scope_records_literal_paths` | 2 | new field, writing and `--dry-run`: `literal_paths == ["app/users/[id]/page.tsx", "src/what?.ts"]`, `src/a.py` not in it, all three in `allowed_paths` |
| `test_the_literal_target_itself_stays_writable` | 2 | control: `nontest_files == [target]`, no `out_of_scope`, pretool `allow` |
| `test_an_explicit_allowed_paths_bracket_glob_keeps_class_semantics` | 1 | control: `--allowed-paths app/users/[id]/page.tsx` still admits `app/users/i/page.tsx`, no `literal_paths` key |
| `test_a_plain_target_writes_no_literal_paths_key` | 1 | control: byte-compatible key set |
| `test_retriage_cannot_turn_a_literal_entry_into_a_glob` | 1 | planted: `scope_widening_blocked`, entry in `details.widening`, scope byte-identical |
| `test_identical_retriage_of_a_literal_target_passes` | 1 | control |

## RED evidence

Scratch copy of `12e40f4`, `tests/acceptance/phase13/`, Python 3.14.4 and 3.11.18, identical outcome: **10 collected, 5 failed, 5 passed**; `ruff check` clean.

- `test_a_literal_target_admits_only_itself[bracket_class]` and `[question_mark]`: `guard`'s only violation is the missing receipt; `("out_of_scope", "app/users/i/page.tsx")` (resp. `src/whatX.ts`) is absent, i.e. the over-grant.
- `test_scope_records_literal_paths[write]` and `[dry_run]`: `KeyError: 'literal_paths'`.
- `test_retriage_cannot_turn_a_literal_entry_into_a_glob`: triage returns exit `0` (`pat in cur` counts the same text as covered).
- The 5 controls pass today.

## Known limits

- A bracketed **directory** target (`app/users/[id]`) is still read as a glob by `_resolve_targets` (it is not a repository file), which matches no file and stays `missing_target`; the user passes the files or `--allowed-paths 'app/users/[id]/**'` (a glob, with P11.U2's reading).
- A human `--allowed-paths` value that happens to name a file keeps the literal-or-class reading (owner decision 2).
- Scopes written before the unit keep the over-grant until re-triaged.
- An older lcb reading a new scope ignores `literal_paths` and over-grants exactly as today (no worse).

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. Representation of "literal" in the scope: (a) a `literal_paths` marker beside the raw string in `allowed_paths`; no frozen assertion changes.
2. A human `--allowed-paths` value that names an existing file: (a) keeps P11.U2's literal-or-class reading.
3. Which triage-written paths become literal: (a) every file path triage adds to `allowed_paths` (targets, temporally coupled paths, matched tests).
