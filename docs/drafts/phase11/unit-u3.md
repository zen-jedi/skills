# P11.U3 — `lcb.py prove-test`: mechanical proof that a brownfield test catches the change

Status: draft for owner review. Base: `fdb0ca7` (`spec-frozen` `6fa79f7` plus docs) with the P11.U0 replacements applied. Acceptance file: `docs/drafts/acceptance/phase11/test_u3_prove_test.py` (frozen home `tests/acceptance/phase11/`). Prototype: `docs/drafts/phase11/p11u3-prototype.diff`.

## Why

A test written or locked after a change can be trivial: `assert True`, a test that only imports a symbol the change adds, or a test the base cannot even collect. `scope lock-tests` and `guard` then protect a test that proves nothing (external report section 3.3; audit D5a, `docs/FOLLOWUPS.md` lines 218 and 219). Greenfield P9.U4 already demands a positive RED per claim, and `scripts/lib/weakened_tests.py` catches weakening statically, but nothing shows mechanically that a brownfield regression or characterization test fails on the old code for a real reason. U3 adds that proof.

## Dependencies and `May touch`

- **Depends on** `P11.U0` and `P11.U1` (U1 edits `scripts/lib/worktree.py` for `_commands_match`; U3 only appends to `register_subparsers`, so `U1 -> U3`).
- **May touch:** `scripts/lib/prove_test.py` (new), `scripts/lib/worktree.py` (registration lines appended to `register_subparsers` only, after U1), `schemas/prove_receipt.schema.json` (new), `README.md` (schema count only, line 9), `SUPPORT.md` (Tier 0 rows only, lines 59 and 60), `tests/unit/test_git_ops.py` (expected schema set only).
- **Not touched:** `scripts/lcb.py`, `scripts/lib/guard.py` (`+0`), `scripts/lib/sandbox.py`, `scripts/lib/pack.py`, `scripts/lib/README.md` (0 words changed; the file stays at 8,264 words against the frozen `<= 8,265` pin).
- **Order on shared files:** `README.md` and `SUPPORT.md`: `U3 -> U4 -> U5` (U3 changes only the schema count on `README.md:9` and the two Tier 0 rows on `SUPPORT.md:59` and `SUPPORT.md:60`). `scripts/lib/worktree.py`: `U1 -> U3`.

## Registration constraint (frozen P10.U1)

`tests/acceptance/phase10/test_u1_doc_ratchet.py` replaces the exact text of the module loop at `scripts/lcb.py:87` and asserts the replacement changed something, and `scripts/lib/pack.py:_discover_cli_subcommands` (`scripts/lib/pack.py:1071`) counts only literal `add_parser("<name>")` calls inside `register_subparsers` of a module in that loop. Adding `prove_test` to the loop tuple would break the frozen test; a direct `prove_test.register_subparsers(subparsers)` call after the loop would keep AST discovery non-empty under the frozen opaque-loop mutation, so `cli_subcommand_discovery_failed` would no longer fire. U3 therefore registers `subparsers.add_parser("prove-test", ...)` literally inside `scripts/lib/worktree.py:register_subparsers` (`scripts/lib/worktree.py:651`) and sets `func=prove_test.handle`. `scripts/lcb.py` is byte-identical after U3; `lcb.py --help` lists `prove-test` on Python 3.11 and 3.14, and P10.U1's `_help_subcommands` counts 14.

## Contract

### CLI

`lcb.py prove-test --test PATH [--test PATH ...] [--base-ref REF] -- <cmd...>`

- `--test` (repeatable, at least one): a regular, non-symlink file in the working tree whose path is a test path by `scripts/lib/git_ops.py:is_test_path`; duplicates collapse.
- `--base-ref` (default `HEAD`): the commit whose non-test code is the base. A fix committed on a branch is proven with `--base-ref <merge-base>` or `--base-ref HEAD~1`.
- `<cmd>`: a pytest command (`scripts/lib/junit.py:is_pytest_command`) or `python -m unittest` (`scripts/lib/junit.py:is_unittest_command`), run with the snapshot directory as working directory.

### Snapshots (no `git worktree add`)

1. `tree_hash` = `scripts/lib/git_ops.py:compute_tree_hash` of the working tree (`.lcb` excluded): the candidate, exactly as `verify` binds it.
2. `changes` = `git diff-tree -r --no-renames --name-status <base_sha> <tree_hash>`. `keep` = changed test paths (`is_test_path`) plus every `--test` file. `non_test_paths` = the other changed paths. With no non-test path the result is `UNPROVEN` `no_non_test_change` and nothing runs.
3. `base_tree` = `<base_sha>`'s tree in a private `GIT_INDEX_FILE`, with each `keep` path set to its candidate entry (`ls-tree` + `update-index --index-info`) or removed, then `write-tree`. Only non-test code returns to the base; changed `conftest.py` and helpers under `tests/` stay at the change.
4. Both trees are materialised with `read-tree` + `checkout-index -a --prefix=<tmp>/` in a fresh `tempfile.mkdtemp(prefix="lcb-prove-")` outside the repository (`invalid_tmpdir`, exit 2, when `TMPDIR` is inside it), and the directory is removed in `finally`.

This replaces the outline's "temporary `git worktree`": plumbing checkouts run no `post-checkout` hook, create no `.git/worktrees/<id>` entry (so nothing can be left behind on a crash), never touch the repository's index or working tree, and avoid the `foreign_git_dir` refusal that lcb gives inside `git worktree add` checkouts (`docs/FOLLOWUPS.md` line 186).

### Runs and classification

The candidate runs first, then the base; each with the caller's environment minus `GIT_GRAFT_ENV` keys and the crash hook, `PYTHONDONTWRITEBYTECODE=1`, and `PYTEST_ADDOPTS`/`PYTEST_PLUGINS` blanked. pytest gets `--junitxml=<tmp> -o junit_family=xunit1 --junit-prefix= --rootdir=<snapshot> -p no:cacheprovider` appended through `with_pytest_flags`, and lcb reads its own report through `scripts/lib/junit.py:_load_suites` (never stdout). unittest is read from its `Ran N tests` and `FAILED (failures=F, errors=E)` lines (`scripts/lib/junit.py:unittest_tests_ran`); as with `verify`, that output is controlled by the code under test, so unittest classification is best-effort and fails closed.

Per run: `exit_code`, `tests_executed` (not skipped, not collection errors), `failures`, `errors`, `failed_tests` (assertion failures in `--test` files, `file::name`), `executed_per_test` (per `--test` file), `classification`. A failure or error is classified from the exception object, never from words in a message (since `45d742c` for pytest, and for unittest once the later wave commit `1f3e137` "classify prove-test unittest errors from the exception, not stderr text" is integrated — this note describes that integrated state and depends on it): an `ImportError` subclass (including `ModuleNotFoundError`) is an import error; a `SyntaxError` subclass (including `IndentationError`/`TabError`) a syntax error; any other `<error>` (collection, fixture setup) a test error; any other `<failure>` (including `pytest.raises` "DID NOT RAISE" and a crash such as `TypeError` from buggy base code) an assertion failure. [Historical draft; superseded 2026-12-12 per F10/TD-31: a failed call report with no exception metadata (e.g. XPASS(strict), `excinfo=None`) is `unknown`/`base_test_error`, never an assertion — see `docs/specs/phase-11.md` P11.U3.] pytest's probe walks the raised exception's displayed chain (`__cause__`, else `__context__` unless suppressed, and exception-group members); a unittest run that cannot load its probe (`python -I`/`-E` ignore `PYTHONPATH`, `-S` skips `site`) falls back to its runner stream's traceback exception lines, as before the probe.

`reason` is the first that applies: candidate `candidate_no_tests` (0 executed), `candidate_failed` (nonzero exit), `test_not_executed` (some `--test` file executed 0 cases); then base `base_import_error`, `base_syntax_error`, `base_no_tests` (0 executed, including a test skipped on the base), `base_test_error`, `base_passed` (exit 0), `base_failure_outside_tests` (the base failed only in files not named by `--test`). No reason: `PROVEN`.

### Results, receipt and exit codes

| Result | Exit | Output |
|---|---:|---|
| `PROVEN` | `0` | `{"ok": true, "receipt_path": ".lcb/prove_receipt.json", ...receipt}` |
| `UNPROVEN` | `3` | same shape, `ok: false`, `verdict: "UNPROVEN"`, `reason` from the list above; the receipt is written |
| usage | `2` | error envelope, no receipt: `missing_cmd`, `missing_target` (missing, symlinked or out-of-repo `--test`, or none), `not_a_test_path`, `unsupported_test_runner`, `invalid_base_ref`, `invalid_tmpdir` |
| policy | `3` | `verify_command_not_allowed` (`scripts/lib/policy.py:require_verify_command`, policy read like `verify` at `policy_ref(active scope)`), no receipt |
| state path | `3` | `invalid_path` when `.lcb` or `.lcb/prove_receipt.json` is a symlink, checked before anything runs; `scripts/lib/git_ops.py:write_state_file` re-checks |
| snapshot | `5` | `prove_snapshot_failed` (a git plumbing step failed), `missing_binary` (command not found) |

`.lcb/prove_receipt.json` is validated by `schemas/prove_receipt.schema.json` (`$id` `https://lcb.local/schemas/prove_receipt.schema.json`, draft 2020-12, `additionalProperties: false`): `schema_version` `"1.0"`, `verdict`, `reason` (enum above or `null`), `tree_hash`, `head_sha`, `base_ref`, `base_sha`, `base_tree`, `tests`, `cmd`, `runner` (`pytest | unittest`), `non_test_paths`, `base`, `candidate` (run objects or `null` for `no_non_test_change`), `started_at`, `finished_at`; `if verdict == "PROVEN"` then `reason` is `null` and both runs are objects. The receipt is informational in U3: `guard` does not read it (wiring it into `scope lock-tests` is a later unit; U3 does not touch `guard.py`).

### Docs

`README.md:9` `13 JSON schemas` -> `14`; `SUPPORT.md:59` `13` -> `14` subcommands with `prove-test` listed; `SUPPORT.md:60` `13` -> `14` files with `prove_receipt` listed; `tests/unit/test_git_ops.py` expected schema set gains `prove_receipt.schema.json`. Word deltas: `README.md` 0, `SUPPORT.md` +2, `scripts/lib/README.md` 0.

## Known limits (recorded, not fixed)

- A base failure caused by a missing attribute (`AttributeError`, `NameError`) counts as genuine: it can be a real crash bug, so U3 does not try to tell it from "the test calls something only the change adds".
- unittest output does not name files, so `executed_per_test` and `base_failure_outside_tests` are exact only for pytest.
- `scripts/lib/sandbox.py` hint regex (`_SUBCOMMANDS`) does not list `prove-test`; only a hint that names the bare subcommand would miss its prefix, and U3 emits none.

## Acceptance (`test_u3_prove_test.py`, 26 items)

- PROVEN: regression test with receipt bound to an independently computed tree hash, base tree content, counts (`base` 1 executed / 1 failure, `candidate` 1 executed), no worktree entry, unchanged index and status; changed `conftest.py` stays at the change; `--base-ref HEAD~1`; unittest runner.
- Planted negative controls (exit 3, exact `reason`, executed counts for both runs): `assert True` -> `base_passed`; import of a symbol the change adds -> `base_import_error`; base syntax error -> `base_syntax_error`; no test functions -> `candidate_no_tests`; skipped on the base -> `base_no_tests`; wrong expectation -> `candidate_failed`; command that never runs the named file -> `test_not_executed`; failure only in another file -> `base_failure_outside_tests`; only tests changed -> `no_non_test_change`; unittest import error -> `base_import_error`.
- Refusals: five usage errors (exit 2, no receipt); policy forbids / allows the command; `.lcb` symlink inside and outside the repo (`invalid_path`, target untouched).
- Surface and regression controls: `prove-test` in `--help`, `scripts/lcb.py` loop text unchanged, schema present and counted in `README.md` / `SUPPORT.md`; `validate --strict` passes and `verify` still refuses a zero-test run (passes on base); the file collects 26 items.

## Mutants (run on the prototype; all killed)

| ID | Mutation in `scripts/lib/prove_test.py` | Killing test(s) |
|---|---|---|
| U3-M1 | drop the import-error classification | `[import_of_new_symbol]`, `test_unittest_import_error_on_base_is_unproven` |
| U3-M2 | drop the syntax-error classification | `[syntax_error_on_base]` |
| U3-M3 | accept a base run that exits 0 | `[trivial_assert_true]` |
| U3-M4 | drop the per-`--test` executed check | `[named_test_not_run]` |
| U3-M5 | accept base failures outside the named files | `[failure_outside_named_test]` |
| U3-M6 | base snapshot without the test overlay | PROVEN tests |
| U3-M7 | keep non-test changes on the base | PROVEN tests |
| U3-M8 | write the receipt through a `.lcb` symlink | `test_lcb_symlink_is_never_written_through` |
| U3-M9 | count skipped tests as executed | `[skipped_on_base]` |
| U3-M10 | skip the policy check | `test_policy_verify_commands_bound_the_command[False]` |
| U3-M11 | bind the receipt to `HEAD^{tree}` | `test_regression_test_is_proven_and_receipt_binds_the_tree` |

## Evidence

Measured in standalone clones of `fdb0ca7` with P11.U0 applied, `.venv` pytest 9.2.0, short `TMPDIR`, disposable `HOME`, `-n 8`:

| Run | Collected | Failed | Passed |
|---|---:|---:|---:|
| base (no U3) | 26 | 24 | 2 |
| prototype | 26 | 0 | 26 |
| prototype with `CLAUDE_PROJECT_DIR` set to the main checkout | 26 | 0 | 26 |

The two base passes are the intended controls (`test_regression_control_strict_validation_and_empty_verify_oracle`, `test_this_file_collects_expected_count`); every base failure is an assertion, none a fixture error. Python 3.11 collects 26. `ruff check` is clean. On the prototype, `validate --strict --require-skills --builtin-collisions` reports 0 errors and 0 warnings, `doc_budgets["scripts/lib/README.md"]` stays at 8,264 words, `scripts/lib/guard.py` stays at 2,433 lines, `ruff check scripts tests` is clean, `lcb.py --help` lists 14 subcommands on Python 3.11, and one run of the frozen `tests/acceptance/phase10/test_u1_doc_ratchet.py`, `tests/acceptance/phase7/`, `tests/unit/test_git_ops.py`, `tests/unit/test_validate_pack.py` and `tests/unit/test_worktree.py` together with this file gives 217 passed, 0 failed, 0 skipped.
