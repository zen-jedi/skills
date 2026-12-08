# P10.U4 — Weakened-test precision and pure-AST assumption footprint

Round 2 draft for owner review, based on `aa3f783` and Owner Decision 6 (`/var/tmp/lcb-phase10-inputs/owner-decisions-phase10-round1.md`). Read the shared contracts in `docs/drafts/phase-10.md`.

**Dependencies.** Independent.

**May touch.** `scripts/lib/weakened_tests.py`, new `scripts/lib/assumptions.py`, and `scripts/lib/ground.py`. Neither `scripts/lib/guard.py` (`2,433` lines, `0` lines touched) nor `scripts/lib/triage.py` is modified, keeping `guard.py` untouched across Phase 10 and `P10.U4` strictly disjoint from `P10.U2`.

## Contract

1. **`unittest` delegate override propagation (`L178`, `scripts/lib/weakened_tests.py`).** Extend `_file_names` with `_DELEGATE_CALLERS` so overriding any stock `unittest.TestCase` delegate propagates to every stock equality caller that dispatches to it on `self`:
   - `assertSequenceEqual` propagates to `assertListEqual`, `assertTupleEqual`, `assertEqual`, and `assertEquals`;
   - `assertListEqual`, `assertTupleEqual`, `assertSetEqual`, `assertDictEqual`, and `assertMultiLineEqual` propagate to `assertEqual` and `assertEquals`.
   Propagation applies regardless of how the file overrides the delegate (`def`, assignment, import, or `setattr`). Stock methods that do not dispatch to the overridden delegate (for example `assertDictEqual`, `assertSetEqual`, `assertMultiLineEqual`, and `assertTrue` when only `assertSequenceEqual` is overridden) remain judged as trivial on literal arguments.
2. **CI two-view deduplication (`L180`, `scripts/lib/weakened_tests.py`).** In `audit_change` (`head_and_tracked_edits`), deduplicate violations across the `HEAD` and working-tree views by `(path, function, change)`, retaining the stronger weakening via `_weakening_rank` (fewer remaining checks for `fewer_checks`, fewer remaining real checks for `trivial_check`, higher skip count for `skip_added`) while preserving distinct violation kinds (`change`) on the same test and deterministic base path/source ordering.
3. **Pure-AST static assumption footprint (`#print axioms`, `scripts/lib/assumptions.py` + `scripts/lib/ground.py`).** Add `--assumptions [PATH ...]` to `lcb ground` (preserving the exact 13 top-level subcommands in `scripts/lcb.py`). When passed, `ground` performs a pure-AST static scan (never importing or executing subject code) over all repo Python test files (or the explicit file/directory paths given) and emits canonical JSON under `assumption_footprint` (`schema_version`, `scanned_files`, `not_scanned`, `counts`, `total`, and sorted `occurrences` with `path`, `line`, `category` in `{"mock", "monkeypatch", "skip", "xfail"}`, and `symbol`):
   - `mock`: `unittest.mock` / `mock` direct and aliased imports (such as `from unittest import mock as m`), `patch` / `patch.object` / `patch.dict` / `MagicMock` / `AsyncMock` calls and decorators;
   - `monkeypatch`: `monkeypatch` fixture parameters, `monkeypatch.*` calls/usages, and `pytest.MonkeyPatch` references;
   - `skip`: `@pytest.mark.skip`, `@pytest.mark.skipif` (including aliased `mark` imports and `pytestmark`), `pytest.skip` / `pytest.importorskip`, `@unittest.skip` / `skipIf` / `skipUnless`, `*.skipTest`, and `SkipTest`;
   - `xfail`: `@pytest.mark.xfail` (including `pytestmark` and `pytest.param(..., marks=...)`), `pytest.xfail`, and `@unittest.expectedFailure`.
   Strings, docstrings, and comments are ignored. Findings are strictly informational and never cause `ground` to fail (exit 0 `ok: true`); when `--assumptions` is omitted, `ground` omits `assumption_footprint`. Explicit paths that do not exist exit 2 `missing_target`, path escapes outside the repo exit 3 `path_escapes_repo`, and unparseable `.py` files are listed under `not_scanned` (`syntax_error` / `recursion_error`).
4. **Explicit deferral of `L179` (Owner Decision 6 & Claude Round-1 Point 5).** Owner Decision 6 admits `L179` only if it can be closed without touching `scripts/lib/guard.py`. At `aa3f783`, `scripts/lib/guard.py:956` resolves the scope audit base via `_resolve_commit_sha(root, str(effective_base_ref))` (a commit-only helper shared with `scope lock-tests --ref` at `guard.py:455`), and `tests/unit/test_triage.py:382` pins `base_ref == "HEAD"` on unborn-repo triage. `L179` therefore cannot be closed without modifying `guard.py` (and overlapping `triage.py` with `P10.U2`), so `L179` is deferred per Decision 6.

## Evidence and acceptance

`scripts/lib/weakened_tests.py:176-188, 308-311, 610-675`, `scripts/lib/assumptions.py`, `scripts/lib/ground.py:2771, 2865-2877, 2913-2919`. Deferral evidence for `L179`: `scripts/lib/guard.py:455, 956`, `scripts/lib/triage.py:403-407`, `tests/unit/test_triage.py:382`.

Acceptance file: `docs/drafts/acceptance/phase10/test_u4_audit_and_axioms.py`. Move the entire `docs/drafts/acceptance/phase10/` directory to `tests/acceptance/phase10/` when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 28 failed, 6 passed, 0 skipped (34 collected; 6 non-delegate regression guards pass on base) |
| With `p10u4-prototype.diff` | 34 passed, 0 skipped |
| Existing regressions (`phase8/test_u3_weakened_test.py`, `phase9/test_u7_audit_recursion.py`, `unit/test_weakened_tests.py`, `unit/test_ground.py`) | 229 passed, 0 skipped |
| Prototype size | 455 added and 1 removed lines (`scripts/lib/guard.py`: 2,433 lines, 0 lines touched) |

### Sensitivity of the acceptance tests (mutants, 0 fixture errors)

| Mutant | Result (`collected / failed`) | Failing assert(s) |
|---|---|---|
| U4-M1: drop `"assertSequenceEqual"` entry from `_DELEGATE_CALLERS` in `weakened_tests.py` | 34 / 10 failed (24 passed) | `test_u4_audit_and_axioms.py:126` |
| U4-M2: revert CI two-view deduplication in `weakened_tests.py:audit_change` to list equality | 34 / 3 failed (31 passed) | `test_u4_audit_and_axioms.py:190`, `:219` |
| U4-M3: drop `monkeypatch` fixture-param & attribute detection in `assumptions.py` | 34 / 2 failed (32 passed) | `test_u4_audit_and_axioms.py:351`, `:391` |
| U4-M4: drop `xfail` category recording in `assumptions.py` | 34 / 1 failed (33 passed) | `test_u4_audit_and_axioms.py:340` |
