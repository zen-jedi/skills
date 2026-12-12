# Phase 11 — active-scope invariant, polyglot triage and ground, brownfield test proof, honest host matrix, seven skills, multi-driver coordinator, and two new clean-room profiles

Status: **draft for owner review (Round 1)**, based on `6fa79f7` (`spec-frozen`, phases 0–10 merged), the owner decisions D1–D4 recorded in the last line of `docs/FOLLOWUPS.md` (2026-12-09), and the architecture outline `docs/drafts/phase-11-outline.md` (`fdb0ca7`). Repository line references identify code at `6fa79f7` unless stated otherwise; `docs/FOLLOWUPS.md` line numbers refer to `fdb0ca7`. Unit notes, prototype diffs and measured evidence live in `docs/drafts/phase11/`.

## Exit

Starting from `6fa79f7` plus the owner freeze unit `P11.U0`, the repository:

- keeps an active scope locked and refuses trivial or unexecuted oracles even in a repository without `.lcb-policy.json`, makes CI require every locked test in a locked file to execute, and hashes trees whose `.lcb/` was tracked and later ignored (`P11.U1`);
- matches literal `[id]` and `[...slug]` paths, recognises polyglot test layouts, measures single-package fan-in with an additive `door_kind`, and closes the `ground` re-export and link gaps (`P11.U2`);
- proves a brownfield test's strength with `lcb.py prove-test`: red on the base, green on the candidate, bound to `tree_hash` (`P11.U3`);
- verifies Antigravity, Claude Code and the headless OpenCode 2.4 HTTP driver as first-class hosts in a foreign repository and reports every other adapter `unverified` (`P11.U4`);
- ships seven orthogonal canonical skills and an evaluation harness that counts only real `lcb.py` subcommand calls (`P11.U5`);
- drives waves through OpenCode 2.4 HTTP, Claude CLI and Antigravity CLI behind one interface, with a deterministic stall detector, `max_open_waves` and per-wave `readonly_paths` (`P11.U6`);
- runs two more clean-room project profiles, `http-sqlite-v1` and `queue-worker-v1`, with per-profile observer pins that leave the `cli-json-v1` pin set byte-identical (`P11.U7`).

At exit all seven acceptance files in `tests/acceptance/phase11/` pass, `ruff check scripts tests` and `validate --strict --require-skills --builtin-collisions` report zero errors and warnings, every `scripts/**/*.py` stays stdlib-only, `scripts/lib/guard.py` has `+0` net lines (`2,433`), and `scripts/lib/README.md` stays `<= 8,265` words.

Dependency order: `U0` (owner) first. `U1` next. `U2` after `U1` (`triage.py`, `git_ops.py`). `U3` after `U1` (`worktree.py`). `U4` after `U0` for code and after `U3` for `README.md` and `SUPPORT.md`. `U5` after `U2`, `U3` and `U4`. `U6` after `U1`, `U2` (reads `triage._matches_glob`) and `U4`. `U7` after `U0` and `U4` (`pack.py`). A linear order that satisfies all of them is `U1, U2, U3, U4, U5, U6, U7`.

## Hard invariants for every unit

1. **Stdlib only.** Every `scripts/**/*.py` file imports only the Python 3 standard library and local `lib` modules (`tests/unit/test_git_ops.py:330`). Test-only dependencies stay in `requirements-dev.txt`.
2. **`scripts/lib/guard.py` adds `+0` net lines** and stays at `<= 2,433` lines (phase-1 limit `2,700`, `tests/acceptance/phase1/test_u1_shell_module.py:100`). New logic lives in flat sibling modules under `scripts/lib/` (`scope_rules.py`, `ground_links.py`, `prove_test.py`, `pack_validate.py`, `driver_adapters.py`). Nested subpackages are forbidden while `scripts/lib/pack.py` packs `lib_dir.glob("*.py")` and discovers CLI subcommands by AST (`scripts/lib/pack.py:1071`), `scripts/lib/project_cli.py:checker_paths` pins flat basenames, and `ground --citations` resolves `scripts/lib/<file>.py:<name>`.
3. **Moved symbols stay citable.** Every `[scripts/lib/<file>.py:<name>]` reference in `scripts/lib/README.md` and `README.md` must still resolve after a move (`tests/acceptance/phase7/test_u6_lib_readme.py:89`, `tests/acceptance/phase10/test_u1_doc_ratchet.py:459`). A unit that moves a cited symbol keeps a facade name in the old module.
4. **`scripts/lcb.py` keeps its registration loop byte-identical.** `tests/acceptance/phase10/test_u1_doc_ratchet.py:328` rewrites the exact text of the loop at `scripts/lcb.py:87` and expects AST discovery to come back empty. A new top-level subcommand is therefore a literal `subparsers.add_parser("<name>", ...)` inside the `register_subparsers` of a module already in that loop (`P11.U3` uses `scripts/lib/worktree.py`).
5. **Doc budgets.** `scripts/lib/README.md` has `8,264` words at `6fa79f7`; the frozen pin is `<= 8,265` (`tests/acceptance/phase10/test_u1_doc_ratchet.py:476`) under the `8,700`-word ceiling. Every Phase 11 edit to that file is **word-neutral**: a unit that adds words removes as many elsewhere, never from a limitation sentence (`not`, `never`, `do not`, `cannot`, `does not`) and never from a sentence a frozen test pins. The prototypes leave it at `8,264` words (`8,262` after `U1`). `README.md` and `SUPPORT.md` counts stay reconciled with `validate --strict` (`doc_schema_count_drift`, `doc_subcommand_drift`, `doc_skill_count_drift`, `doc_volatile_skill_metadata`, `doc_broken_citation`).
6. **Docs pass the CI ground step.** Every Markdown file a unit commits passes `ground --check-links` and the CI `ground --diff <range> --check-links` filter (`.github/workflows/ci.yml`, step `Ground docs and links`).
7. **Exit codes.** `0` success, `2` usage or invalid input, `3` policy refusal or failed proof, `4` `stop_for_human` (triage) or a stopped run, `5` infrastructure. Every refusal names one exact `code` (or `reason` for project observers); acceptance asserts codes, never prose.

## Shared contracts and command results

| Invocation | Success | Refusals and evidence |
|---|---|---|
| `triage ...` under an active scope (`P11.U1`) | Unchanged when the new run keeps `stop_for_human`, `allowed_paths` and `locked_test_paths` at least as strict. | While `.lcb/scope.json` or its record exists, with or without a policy: lifting `stop_for_human` exits `3` `scope_locked` and leaves the file byte-identical; dropping locked tests, raising `max_nontest_files`, changing `verification_cmd` or widening `allowed_paths` exits `3` `scope_widening_blocked`; `scope lock-tests` cannot move the base past an edited locked file. No scope and no policy: pass-through. |
| `guard` / `verify` under an active scope without a policy (`P11.U1`) | A receipt whose command executes the locked tests (or matches `scope.verification_cmd`) passes. | With no `scope.verification_cmd`, a receipt that ran zero tests or whose new `executed_test_files` misses a tracked locked test file is `stale_or_missing_verify_receipt` (exit `3`). A hand-edited scope with a bad `lane` or `max_nontest_files < 0` is exit `2` `invalid_scope`. `bash -c` / `sh -c` receipts pass both `guard` and `worktree land-check` (one matcher). |
| `guard --mode ci --run-verify` (`P11.U1`) | Exit `0` when every expected locked test in every locked file executed. | A locked test that `ast` lists but that did not execute (for example skipped by a `conftest.py` mark) is `locked_tests_not_run` with `not_executed_tests` (exit `3`). A locked test that only the run can see (a `TestCase` class with any name, a test made by assignment, a `--doctest-modules` item) that was reported but deselected is `locked_tests_not_run` with `missing_tests` (exit `3`); the probe's `pytest_deselected` hook supplies the ids, in a purely dynamic file and in a mixed one alike, and a run that shows nothing from a file `ast` cannot enumerate still needs one executed test from it. |
| `triage --targets`, `--allowed-paths`, `protected_paths`, `locked_tests` with `[id]`, `[...slug]`, `[]` (`P11.U2`) | Literal paths match themselves; bracket classes still match one character. | A missing bracket target stays exit `2` `missing_target`; a protected pattern never covers less than before. |
| `triage` JSON (`P11.U2`) | Additive `door_kind` (`two_way` or `one_way`), `entrypoint_fan_in.max_internal_importers`, `per_target[*].internal_importers` and `internal_importer_count`; `one_way` adds an Expand → Migrate → Contract step to `next_steps`. | `public_api_or_migration_seam` fires in a single package once a target has `>= 5` same-package importers (`INTERNAL_FAN_IN_SEAM_MIN`). |
| `ground --citations`, `--diff`, `--check-links` (`P11.U2`) | Follows a relative TS `export * from` one hop; treats `__init__.py` relative imports without `__all__` as re-exports; parses balanced parentheses and reference-style links; reads `path:N,M` as a `line_list` citation; a single `path:N-M` range stays `line_range`. | A broken reference definition gives exit `3` `missing_target`; an out-of-range line in a `line_list` still fails. |
| `prove-test --test PATH [--test PATH ...] [--base-ref REF] -- <cmd>` (`P11.U3`) | Exit `0` `PROVEN` with `.lcb/prove_receipt.json` (`schemas/prove_receipt.schema.json`). | Exit `3` `UNPROVEN` with one reason: `no_non_test_change`, `candidate_failed`, `candidate_no_tests`, `test_not_executed`, `base_passed`, `base_import_error`, `base_syntax_error`, `base_no_tests`, `base_test_error`, `base_failure_outside_tests`. Exit `2` `missing_cmd`, `missing_target`, `not_a_test_path`, `unsupported_test_runner`, `invalid_base_ref`, `invalid_tmpdir`. Exit `3` `invalid_path`, `verify_command_not_allowed`. Exit `5` `prove_snapshot_failed`, `missing_binary`. |
| `pack --target codex\|gemini\|opencode\|zcode\|all` (`P11.U4`) | With `--allow-unverified`: bundle and `pack_manifest.json` carry `verification_status: "unverified"`. | Without the flag: exit `3` `unverified_target`, nothing written. `bare`, `antigravity` and `claude` stay `probed`. |
| `validate --strict` skill rules (`P11.U4`) | Names match `^[a-z0-9]+(?:-[a-z0-9]+)*$`; descriptions `<= 245` characters. | Existing codes `invalid_skill_dir_name`, `skill_name_mismatch`, `description_exceeds_strict_limit`, `description_workflow_leak`. |
| `run start/drive/resume` with `driver`, `no_progress_rounds`, `max_open_waves`, `readonly_paths` (`P11.U6`) | Driven waves integrate only through `run resume --token` after host verification. | Exit `2` `invalid_run_plan`; exit `4` stop reason `no_progress`; exit `3` `max_open_waves_reached`, `readonly_path_modified`, `driver_unavailable`, `wrong_worker`. |
| `project init/check/accept --spec` with `profile: http-sqlite-v1 \| queue-worker-v1` (`P11.U7`) | Green or accepted when the pinned observer and driver confirm every claim. | Exit `5` `observer_pin_mismatch` or `missing_checker:<basename>` (including `missing_checker:driver.py`) before `init` creates a target or `accept` compares files; a dead or wrong subject is red, never exit `5`. |

### Disjoint and ordered `May touch` map

| Unit | Dependencies | `May touch` | Shared files and declared order |
|---|---|---|---|
| `P11.U0` | — (owner) | `.claude/hooks/stop_check.py`, `scripts/lib/project_cli.py`, `tests/acceptance/phase9/p9_helpers.py`, `tests/acceptance/phase10/test_u3_p9_hardening.py`, `tests/scenarios/release_matrix/review_cells.py`, `docs/PROGRESS.md`, `docs/FOLLOWUPS.md` | `project_cli.py`: `U0 -> U7` |
| `P11.U1` | `U0` | `scripts/lib/scope_rules.py` (new), `scripts/lib/triage.py` (`_guarded_active_scope` only), `scripts/lib/guard.py` (net `<= 0`; prototype `-40`), `scripts/lib/worktree.py` (`_verify_worktree_receipt`), `scripts/lib/ci_guard.py` (`_locked_test_violations`), `scripts/lib/git_ops.py` (`compute_tree_hash` only), `schemas/verify_receipt.schema.json` (one optional property), `scripts/lib/README.md` (word-neutral), the changed unit tests listed in its contract, new `tests/unit/test_scope_rules.py` | `triage.py`, `git_ops.py`, `tests/unit/test_triage.py`: `U1 -> U2` (disjoint functions; U2 only adds tests); `worktree.py`: `U1 -> U3` |
| `P11.U2` | `U1` | `scripts/lib/triage.py`, `scripts/lib/git_ops.py` (`is_test_path` and its constants only), `scripts/lib/ground.py`, `scripts/lib/ground_links.py` (new), `schemas/triage_result.schema.json`, `scripts/lib/sandbox.py` and `scripts/lib/weakened_tests.py` (only if needed; the prototype needs neither), additions to `tests/unit/test_triage.py`, `tests/unit/test_ground.py`, `tests/unit/test_git_ops.py` | `tests/unit/test_git_ops.py`: `U2 -> U3` (U2 adds tests; U3 edits the expected schema set) |
| `P11.U3` | `U1` | `scripts/lib/prove_test.py` (new), `scripts/lib/worktree.py` (registration lines only), `schemas/prove_receipt.schema.json` (new), `README.md` (schema count line only), `SUPPORT.md` (schema and subcommand rows only), `tests/unit/test_git_ops.py` (expected schema set) | `README.md`, `SUPPORT.md`: `U3 -> U4 -> U5`, disjoint sections |
| `P11.U4` | `U0`; `U3` for docs | `adapters/antigravity/hooks.json`, `adapters/antigravity/README.md` (new), `adapters/opencode/README.md`, `adapters/gemini/README.md`, `adapters/zcode/README.md`, `adapters/README.md`, `scripts/lib/pack.py`, `scripts/lib/pack_validate.py` (new), `README.md` (pack examples only), `SUPPORT.md` (host-matrix status cells and its note 2 only), `tests/unit/test_validate_pack.py` and `tests/unit/test_adapter_parity.py` (only assertions pinning `probed` for `zcode`, `gemini`, `opencode`) | `pack.py`: `U4 -> U7` |
| `P11.U5` | `U2`, `U3`, `U4` | `skills/*/SKILL.md` (3 new, 4 edited), `README.md` (`## Skills` and the per-skill layout bullets only), `tests/scenarios/test_scenarios.yaml`, `tests/scenarios/tasks.json`, `tests/scenarios/run_eval.py`, `tests/unit/test_scenarios_yaml.py`, `tests/unit/test_eval_runner.py` | Last writer of `README.md` |
| `P11.U6` | `U1`, `U2`, `U4` | `scripts/lib/run.py`, `scripts/lib/coordinator.py`, `scripts/lib/driver_adapters.py` (new), `schemas/run.schema.json`, new or extended `tests/unit/test_run.py` / `tests/unit/test_driver_adapters.py` | Disjoint |
| `P11.U7` | `U0`, `U4` | `profiles/http-sqlite-v1/` (new), `profiles/queue-worker-v1/` (new), `scripts/lib/project_cli.py`, `scripts/lib/project_seed.py`, `scripts/lib/project.py` (one call site), `scripts/lib/release.py` (one call site), `scripts/lib/pack.py` (profile file list only), `schemas/project_spec.schema.json` (`profile` keyword only), new unit tests | After `U0` (`project_cli.py`) and `U4` (`pack.py`) |

No unit lists `scripts/lcb.py`. Only `U1` touches `scripts/lib/guard.py` (a net-negative move) and `scripts/lib/README.md` (a word-neutral citation move); every other unit's word delta there is `0`.

## Unit contracts

### P11.U0 — Owner freeze bundle (owner only)

**Closes.** `docs/FOLLOWUPS.md:200`, `:205`, `:208`, `:210`, `:213`, `:237`. **Applied by** the owner in the freeze commit (`docs/drafts/phase11/freeze-p11.sh`), never by an agent.

Already in `6fa79f7`, so not re-applied: the worker cap `min(os.cpu_count() or 1, 8)` with `LCB_STOP_PYTEST_WORKERS` at `.claude/hooks/stop_check.py:156` (`:200`), the `CLAUDE_PROJECT_DIR`-free `hook-claude-pretool` calls in `tests/acceptance/phase10/test_u3_p9_hardening.py:765` (commit `c1ddc45`, `:205`), and the `(?:\s|$)` help parsing at `tests/acceptance/phase10/test_u1_doc_ratchet.py:108` (commit `3ac5fc9`, `:213`).

Still required, staged under `docs/drafts/phase11/replacements/`:

1. **Stop hook interpreter (`:237`).** `.claude/hooks/stop_check.py` resolves `PY = str(ROOT / ".venv/bin/python")` when that file exists and `sys.executable` otherwise, and uses `PY` for `lcb.py validate`, the `xdist` probe and pytest. `ruff` resolution is unchanged. A Claude Code session started without the venv active no longer runs `tests/unit/test_ci_workflow.py::test_clean_change_passes_the_workflow` under the PEP 668 system Python.
2. **Alignment observer pins (`:208`), atomically in three files.** `scripts/lib/project_cli.py:checker_paths` adds `alignment` to the pinned modules and `ALIGNMENT_SCHEMA` (`schemas/alignment_review.schema.json`) to the pinned files: `12 -> 14` keys for `seed=False` (`project check`), `13 -> 15` for `seed=True` (`init`, `accept`). The frozen helpers `tests/acceptance/phase9/p9_helpers.py:Owner.pin` and the copy `_Owner.pin` in `tests/acceptance/phase10/test_u3_p9_hardening.py` add the same two files. Because the key set is closed (`P10.U3`), either half alone breaks the frozen suites, so all three land in one commit.
3. **Release-matrix separation (`:210`).** `tests/scenarios/release_matrix/review_cells.py:151` keeps scoring only `findings` as proposals and records `unverified_extra` in its own row field, so a matrix re-run after `P10.U7` counts model-only items without scoring them as replayed.

**Evidence.** In a clone of `6fa79f7` with the five replacements applied (`5 files, +25 / −9`): `tests/acceptance/phase9`, `tests/acceptance/phase10`, `tests/unit` and `tests/scenarios` gave `1,436 passed, 0 failed` with `CLAUDE_PROJECT_DIR` exported. Atomicity controls on `phase9/test_u3_cli_observer.py` + `phase10/test_u3_p9_hardening.py`: only `project_cli.py` replaced → `59 failed, 16 passed`; only the two helpers replaced → `59 failed, 16 passed`. With a `.venv` present, the hook started by `/usr/bin/python3` resolves `PY` to `.venv/bin/python`; without one it falls back to `sys.executable`. The hook's pre-existing unused `importlib.util` import is left untouched (`.claude/` is outside `ruff check scripts tests`).

### P11.U1 — Active-scope invariant, CI conftest partial-skip, `compute_tree_hash`

**Closes.** Owner decision D1 and `docs/FOLLOWUPS.md:215`, `:218`, `:219`, `:223`, `:224`, `:238`.

An active scope is binding with or without a committed `.lcb-policy.json`. While `.lcb/scope.json` or its record exists, a writing `triage` cannot lift `stop_for_human` (exit `3` `scope_locked`, file byte-identical) and cannot drop locked tests, raise `max_nontest_files`, change `verification_cmd` or widen `allowed_paths` (exit `3` `scope_widening_blocked`); `scope lock-tests` cannot move the locked base past an edited locked file. A repository with no scope and no policy stays pass-through, so `tests/acceptance/phase0/test_u11_scope_tamper.py:82`, `tests/acceptance/phase8/test_u2_host_receipt.py:582` and `tests/acceptance/phase10/test_u6_host_review_replay.py:115` keep passing. Under an active scope with no `verification_cmd`, `guard` accepts a receipt only if it executed at least one test and its new `executed_test_files` (an optional property in `schemas/verify_receipt.schema.json`) covers every tracked locked test file; otherwise `stale_or_missing_verify_receipt`. This closes `verify -- true`, a new trivial test file, and `-k`, `--deselect` or `--ignore` of the locked test, with or without a policy. The new flat `scripts/lib/scope_rules.py` holds `validate_scope` (adding the `lane` enum and `max_nontest_files >= 0` from `schemas/scope.schema.json`; exit `2` `invalid_scope`), one `commands_match` that unwraps `bash -c` / `sh -c` for both `guard` and `worktree land-check` (`_verify_worktree_receipt` drops its token comparison), and the re-triage lock; `guard.py` shrinks from `2,433` to `2,393` lines in the prototype. In CI, `_locked_test_violations` (`scripts/lib/ci_guard.py:361`) requires every locked test that `ast` lists to execute, not just one: a skipped one is `locked_tests_not_run` with `not_executed_tests`. TD-16 extends the same rule to tests only the run can see: the probe plugin also records every node id pytest deselected after collection (`pytest_deselected`), so a locked file whose tests static analysis cannot enumerate (a `unittest.TestCase` class with any name, a test made by assignment, a `--doctest-modules` doctest item, imported or inherited tests) is checked test-by-test from the ids the runs reported or deselected — in a purely dynamic file and in a mixed file with declared tests next to them — while a run that shows nothing from such a file still needs one executed test from it (fail closed for unprovable enumeration). Selection itself stays allowed: a full run, several filtered `-k` runs, explicit node ids such as `FILE::module.function` doctest ids or split commands that together cover every locked test all pass, because the results are unioned over `ci_commands`. `compute_tree_hash` (`scripts/lib/git_ops.py:789`) decides the `.lcb` exclude with `git check-ignore --no-index`, so a `.lcb/` committed once and later ignored hashes correctly in all 13 ignore layouts. `scripts/lib/README.md` moves the `commands_match` citation word-neutrally (`8,264 -> 8,262` words).

**Acceptance.** `test_u1_scope_ci_and_tree_hash.py`. See `docs/drafts/phase11/unit-u1.md` and `docs/drafts/phase11/p11u1-prototype.diff`.

### P11.U2 — Literal `[id]` globs, polyglot `is_test_path`, single-package fan-in with `door_kind`, `ground` gaps

**Closes.** `docs/FOLLOWUPS.md:204`, `:221`, `:222`, `:225`, `:226`, `:227`, `:228`.

`triage._matches_glob` (`scripts/lib/triage.py:180`) returns true on an exact normalized match before compiling a regex. In `_glob_to_regex` a bracket expression matches its own literal text or one character of its class, and `[]` or an unclosed `[` is literal. So `app/users/[id]/page.tsx`, `app/users/[id]/**`, `[...slug]` and `src/a[]b.ts` work in allowed, protected and locked paths, and a protected pattern never covers less than before. `guard.py` already imports `_matches_glob` from `triage.py` and is untouched. A `triage --targets` value naming an existing file is literal; a missing bracket target stays exit `2` `missing_target`. `git_ops.is_test_path` adds `__mocks__/` anywhere, `test/` and `spec/` as the first segment or directly under `src/`, and `*.type-test.*`; `src/commands/test/run.ts` stays non-test (`tests/unit/test_git_ops.py:185`). Triage counts same-package non-test importers (`scripts/lib/triage.py:1186` skipped them); `public_api_or_migration_seam` fires in a single package at `>= 5` (`INTERNAL_FAN_IN_SEAM_MIN`). The additive `door_kind` is `one_way` for any seam or migration, even when `--allow-public-api` lifts the stop, and `one_way` adds an Expand → Migrate → Contract step. `ground` follows a relative TS `export * from` one hop without recursion, treats relative imports in an `__init__.py` without `__all__` as re-exports in `--citations` and on both sides of `--diff`, and the new `ground_links.py` parses balanced parentheses and reference definitions. `path:N,M` is a `line_list` citation with every item bounds-checked; a single `path:N-M` range stays `line_range`. `_extract_markdown_links` stays in `ground.py` as a one-line wrapper, so no README citation moves.

**Owner-visible behaviour change.** On `6fa79f7` a policy `protected_paths: ["app/users/[id]/page.tsx"]` lets a write to that literal path through while it blocks `app/users/i/page.tsx`; after `U2` both are denied (fail-closed widening only).

**Acceptance.** `test_u2_globs_tests_fanin_ground.py`. See `docs/drafts/phase11/unit-u2.md` and `docs/drafts/phase11/p11u2-prototype.diff`.

### P11.U3 — Brownfield test-strength proof (`lcb.py prove-test`)

**Closes.** The report gap between greenfield `P9.U4` positive RED and static `weakened_tests.py` (outline P11.U3); it complements `P11.U1`, which closes `docs/FOLLOWUPS.md:219` at receipt level.

`prove-test --test PATH [--test PATH ...] [--base-ref REF] -- <pytest | python -m unittest cmd>` lives in the new flat `scripts/lib/prove_test.py` and is registered by a literal `add_parser("prove-test")` in `scripts/lib/worktree.py:register_subparsers` (invariant 4). The candidate is the working tree's content tree (`git_ops.compute_tree_hash`). The base is `--base-ref`'s tree (default `HEAD`) with every changed test path and each `--test` file taken from the candidate. Both are materialised with `read-tree` and `checkout-index` into a private index and a temporary directory outside the repository: no hook runs, no `git worktree` entry is made, and the repository index is never written (a deliberate refinement of the outline's "temporary worktree"; see Decisions). pytest results come from an lcb-owned JUnit report; unittest results from its summary lines, fail-closed. `PROVEN` (exit `0`) requires the candidate to exit `0` with each `--test` file executed at least once, and the base to fail with an assertion failure inside a named file and no import, syntax, collection or setup error. Anything else is `UNPROVEN` (exit `3`) with one reason from the table above. The symlink-refusing `.lcb/prove_receipt.json` binds `tree_hash`, `base_sha`, `base_tree`, the command, and both runs' `tests_executed`, `failures`, `errors` and `executed_per_test`. With a policy, the command must match a `verify_commands` prefix (`verify_command_not_allowed`). `README.md` and `SUPPORT.md` move to `14` schemas and `14` subcommands; `sandbox.py` needs no change (`verify` is not in its command sets either).

**Acceptance.** `test_u3_prove_test.py`. See `docs/drafts/phase11/unit-u3.md` and `docs/drafts/phase11/p11u3-prototype.diff`.

### P11.U4 — First-class Antigravity, Claude and headless OpenCode 2.4; an honest `pack.py`

**Closes.** `docs/FOLLOWUPS.md:229`, `:230`, `:231`, `:233`, `:234`, `:239`; owner decision D4.

Both `adapters/antigravity/hooks.json` commands become one POSIX `sh` chain, staged unchanged by `pack --target antigravity`: run `$LCB_ROOT/scripts/lcb.py guard --mode hook-pretool|hook-stop` when `LCB_ROOT` is set (a set `LCB_ROOT` without `scripts/lcb.py` fails closed); otherwise the workspace's `./scripts/lcb.py`; if neither exists, print `{"decision":"deny"}` or `{"decision":"continue"}` naming `LCB_ROOT` with a `Next:` step, never falling back to `$PLUGIN_ROOT`. The packed Antigravity and Claude bundles therefore enforce in a foreign repository without `scripts/`. `_UNVERIFIED_TARGETS` (`scripts/lib/pack.py:92`) becomes `{codex, gemini, opencode, zcode, all}`: without `--allow-unverified` those targets exit `3` `unverified_target`; with it both the payload and `pack_manifest.json` say `verification_status: "unverified"`. `bare`, `antigravity` and `claude` stay `probed`, and every bundle still ships the unchanged `scripts/lib/opencode.py`. The adapter READMEs and `SUPPORT.md` state the honest status (the OpenCode README separates the verified 2.4.3 HTTP client from the 1.19.3 V1 plugin; the Gemini README states there is no `AfterAgent` stop hook and the `BeforeTool` short-circuit), and every documented `pack` command runs as written. Skill rules move to the new flat `scripts/lib/pack_validate.py`, with `pack.py` re-importing the old private names: `_KEBAB_RE` (`scripts/lib/pack.py:31`) becomes `^[a-z0-9]+(?:-[a-z0-9]+)*$`, `_DESC_STRICT_LEN` (`scripts/lib/pack.py:33`) becomes `245`, and `_WORKFLOW_LEAK_RE` (`scripts/lib/pack.py:56`) fires on `after running` only when a comma and an imperative verb follow in the same sentence.

**Acceptance.** `test_u4_host_conformance_and_pack.py`. See `docs/drafts/phase11/unit-u4.md` and `docs/drafts/phase11/p11u4-prototype.diff`.

### P11.U5 — Seven orthogonal canonical skills and an honest `run_eval.py`

**Closes.** `docs/FOLLOWUPS.md:207`, `:235`, `:236`; owner decision D3.

`skills/` holds exactly seven lifecycle skills: `lcb-spec-plan` (new), `lcb-triage-gate`, `lcb-greenfield-build` (new), `lcb-characterize-refactor`, `lcb-state-audit`, `lcb-deep-review` (new, read-only) and `lcb-harness-ratchet`, following the trigger and `Do NOT use for` matrix in section 2 of the outline. Each `SKILL.md` is `<= 45` lines and `<= 400` body words and within its `max_words` in `tests/scenarios/test_scenarios.yaml`; its name matches the `P11.U4` kebab rule; its description is `<= 245` characters, starts with `Use when` and carries a distinct `Do NOT use for` filter; it keeps the four-step CLI resolution order and has no `_ANCHOR_HARDCODES_RE` match (`tests/unit/test_scenarios_yaml.py:190`). Every lcb subcommand, action and long flag a skill names exists in `lcb.py --help`. Minimum anchors: `project spec-check` (spec-plan), `triage` (triage-gate), `project init` and `project accept` (greenfield-build), `scope lock-tests` and `prove-test` (characterize-refactor), `goldfish pack --no-scope` and `prove-test` (state-audit; fixes `skills/lcb-state-audit/SKILL.md:26`), `review` and `ground` (deep-review), `ground` (harness-ratchet). `lcb-deep-review` never names `git commit`, `git push`, `git add`, `scope lock-tests`, `worktree create`, `run start`, `project init` or `project build`, and routes model-only claims to `unverified_extra`. `README.md` `## Skills` lists all seven and `validate --strict` reports `skills_checked: 7` with `0` warnings. `test_scenarios.yaml` gives each skill `>= 2` positive and `>= 2` negative triggers including one cross-boundary trap; `tasks.json` covers each skill at least twice with `>= 4` null negatives; `tests/unit/test_scenarios_yaml.py:169` expects `7`. In `tests/scenarios/run_eval.py`, `lcb_subcommands(cmd_line)` counts only shlex-parsed `lcb.py <subcommand>` argv (not `ls`, `find`, `grep`, `echo` or `--help`), and `t1_cross_package_importers(text)` requires a count bound to an importer noun (a year, `#237` or a bare number fails). Discovery scores every canonical skill and reports `exact_single_skill_match`. No adapter file changes: every adapter points at `skills/` as a whole (`tests/unit/test_adapter_parity.py:29`). The outline's `goldfish align-pack` does not exist; `lcb-spec-plan` uses `project align-pack --spec` and `goldfish pack --spec`.

**Acceptance.** `test_u5_seven_skills_and_eval.py` (offline; the discovery test fakes `run_eval.run_cmd`, `prepare_clean_workspace` and `cleanup_workspace`, the only seam without a model). See `docs/drafts/phase11/unit-u5.md` and `docs/drafts/phase11/p11u5-prototype.diff`.

### P11.U6 — Multi-driver worktree coordinator, stall detector, `max_open_waves`, per-wave `readonly_paths`

**Closes.** `docs/specs/phase-9.md:213` (multi-driver swarm, first step) and the outline's stagnation and read-only wave requirements.

The new flat `scripts/lib/driver_adapters.py` gives one `start` / `poll` / `cancel` interface over three drivers. `opencode-http` wraps `coordinator._receive` unchanged. `claude-cli` and `antigravity-cli` run the plan's `driver.command` argv in the run's worktree, with the prompt on stdin and `LCB_WAVE_TOKEN` / `LCB_WAVE_BASE` in the environment; at the `--wait-seconds` deadline the process group is killed (`wait_timeout`). Driven waves reuse the manual protocol: one commit on `integrated_sha` carrying the `LCB-Wave` trailer, then `verify`, then integration only through `run resume --token`, which does Bubblewrap host verification and compare-and-swap writes to `refs/worktree/lcb-runs/<id>`. Plan fields are additive in `schemas/run.schema.json`: `driver` (build mode only, never with `opencode`), `no_progress_rounds >= 1`, `max_open_waves >= 1`, per-task `readonly_paths`; bad values exit `2` `invalid_run_plan`. When the last N attempts fail with one failure identity (an empty diff, or the same failing committed tree with the same exit code and test count), the run stops with `no_progress` (exit `4`) before its attempt budget ends and the journal is kept. A claim beyond `max_open_waves` open claims across linked worktrees (an unreadable checkpoint counts as open) exits `3` `max_open_waves_reached` with no claim and an unchanged journal. A wave commit changing a `readonly_paths` match (rename detection off) exits `3` `readonly_path_modified` before any verification runs, journal unchanged. A manual worker on a driven run exits `3` `wrong_worker`; a missing driver binary exits `3` `driver_unavailable`. `guard.py`, `host_verify.py`, `opencode.py` and `build.py` are untouched.

**Acceptance.** `test_u6_driver_coordinator.py` (fake `claude` / `antigravity` executables and a loopback fake OpenCode server; 3 Bubblewrap-dependent cases skip with a reason when `bwrap` cannot create a namespace). See `docs/drafts/phase11/unit-u6.md` and `docs/drafts/phase11/p11u6-prototype.diff`.

### P11.U7 — Clean-room `http-sqlite-v1` and `queue-worker-v1` profiles

**Closes.** `docs/specs/phase-9.md:214` (from one `cli-json-v1` topology to three).

The spec `profile` keyword in `schemas/project_spec.schema.json` becomes the enum `cli-json-v1 | http-sqlite-v1 | queue-worker-v1`; claims, waves and steps keep their v2 shape, but a service step's `argv` is handed to a pinned in-namespace driver, `python3 -I -S -B /profile/driver.py /snapshot/<entry> <argv>`. The `http-sqlite-v1` driver starts `<entry> serve <port>` on loopback, waits for `GET /health` 200, sends one request, prints `{"status","body"}` and SIGKILLs the service, so every later step sees only committed SQLite state; a `schema` step reports `user_version` and tables. The `queue-worker-v1` driver delivers `{"id","payload"}` to `<entry> work` and requires `{"ack":ID}`, after which the worker blocks until `{"confirmed":ID}`; `crash-on-ack` kills the worker at the ack, `cli` runs queries, and a repeated `ID` is a redelivery. **Pins are per profile:** `cli-json-v1` keeps `observer-pins.json` and its exact `15` / `14`-key set from `P11.U0`, byte-identical in behaviour, so the frozen `Owner.pin` helpers need no further change. Each service profile reads `observer-pins.<profile>.json` from the authority repository with its own closed `16` / `15`-key set (the shared checker modules plus that profile's `observer.py` and `driver.py`). Missing, stray or mismatched pins exit `5` `observer_pin_mismatch` or `missing_checker:<basename>`, checked before `init` creates a target or `accept` compares files. Only the pinned driver bytes are bound into the namespace. Driver bounds (20 s ready or ack, 10 s per exchange) make a dead subject red; the 60 s outer observer deadline is infrastructure (exit `5`), never red, which avoids the fixed 5 s timeout flake class (`docs/FOLLOWUPS.md:200`, `profiles/cli-json-v1/observer.py:14`). Generated public tests vendor the driver as protected `tests/lcb_profile_driver.py`; `cli-json-v1` generated tests stay byte-identical (the `P10.U3` SHA-256 pins pass on the prototype).

**Acceptance.** `test_u7_http_and_queue_profiles.py` (needs `bwrap`, `ssh-keygen`; Bubblewrap-dependent cases skip with a reason only when `bwrap --unshare-all` fails). See `docs/drafts/phase11/unit-u7.md` and `docs/drafts/phase11/p11u7-prototype.diff`.

## Evidence for the whole phase

Measured 9 December 2026 in standalone clones of `fdb0ca7` with the `P11.U0` replacements applied, the draft acceptance files copied to `tests/acceptance/phase11/`, the repo's `.venv` (Python 3.14, `pytest`, `ruff`) and a short `TMPDIR`. Every file also ran with `CLAUDE_PROJECT_DIR` exported (no change) and collects the same count on Python 3.11. Each prototype was built independently on that base; stacking them in the declared order is the first check of each implementation session.

| Unit | Collected | Base failed | Base passed | Prototype passed | Mutants killed | Prototype size |
|---|---:|---:|---:|---:|---:|---:|
| U1 | 48 | 26 | 22 | 48 | 11 / 11 | +248 / −135 |
| U2 | 45 | 28 | 17 | 45 | 10 / 11 (`U2-M1b` equivalent) | +244 / −54 |
| U3 | 26 | 24 | 2 | 26 | 11 / 11 | +389 / −3 |
| U4 | 23 | 12 | 11 | 23 | 10 / 10 | +319 / −275 |
| U5 | 60 | 39 | 21 | 60 | 13 / 13 | +308 / −43 |
| U6 | 30 | 16 | 14 | 30 | 9 / 9 | +430 / −25 |
| U7 | 21 | 17 | 4 | 21 | 9 / 9 | +477 / −27 |

Every base failure is an assertion on the new contract, not a fixture or collection error; every base pass is a declared regression control (each unit note lists them). Every file ends with `test_this_file_collects_expected_count`, which pins its own collected total. Frozen suites re-run on each prototype:
- U2: phase0, 1, 2, 7, 8, phase10 U1/U2/U4 and `tests/unit` (`1,825` items) pass.
- U3: phase10 U1, phase7, `test_git_ops.py`, `test_validate_pack.py`, `test_worktree.py` (`217` passed).
- U4: phase1, phase5, phase10 U1, phase7 U6 and five unit files (`348` passed).
- U5: `ruff`, `validate --strict` (`skills_checked: 7`); the full `tests/` run on the U5 prototype did not complete because `/tmp` ran out of inodes and is **open** before freeze (Human check 1).
- U6: phase5, 6, 8, phase9 U5, `tests/unit/test_run.py` (`752` passed).
- U7: phase9, phase10 U1/U3/U5/U7 and three unit files (`372` passed, `1` timeout under load that passes alone).

`guard.py` stayed at `2,433` lines (U1: `2,393`) and `scripts/lib/README.md` at `8,264` words (U1: `8,262`) on every prototype.
- U1: the full suite on its prototype (`2,636` passed, `0` failed).

**Reproduction.** For each unit: clone the repo, apply the five files from `docs/drafts/phase11/replacements/` to their targets, put the acceptance files in `tests/acceptance/phase11/` (before the freeze they are the draft acceptance directory), run the unit's file (base), apply `docs/drafts/phase11/p11uN-prototype.diff`, run it again plus the frozen suites listed in its note. Keep `TMPDIR` short (`<= 20` characters) and run the seven units one at a time: seven clones in parallel exhausted the `/tmp` inodes on the 32-core host.

## Frozen tests phase 11 replaces

Only `P11.U0` touches frozen files, all in the freeze commit (one `spec-frozen` tag move):

- `.claude/hooks/stop_check.py` (staged at `docs/drafts/phase11/replacements/claude-hooks/stop_check.py`): `PY` resolution, used in three places.
- `tests/acceptance/phase9/p9_helpers.py` (staged at `docs/drafts/phase11/replacements/phase9/p9_helpers.py`): `Owner.pin` adds `alignment.py` and `schemas/alignment_review.schema.json`.
- `tests/acceptance/phase10/test_u3_p9_hardening.py` (staged at `docs/drafts/phase11/replacements/phase10/test_u3_p9_hardening.py`): `_Owner.pin` adds the same two files.

Non-frozen files in the same commit: `scripts/lib/project_cli.py` (`docs/drafts/phase11/replacements/scripts-lib/project_cli.py`) and `tests/scenarios/release_matrix/review_cells.py` (`docs/drafts/phase11/replacements/release_matrix/review_cells.py`). No unit `P11.U1`..`P11.U7` needs a frozen-test replacement; every fork reported no frozen test blocking its contract.

## Freeze layout (`P11.U0` and owner freeze actions)

`docs/drafts/phase11/freeze-p11.sh` does all of this in one commit on `claude/p11-draft`, with guard checks (branch, clean tree, untouched frozen paths, the exact blob of every target and every staged replacement), and supports `LCB_REHEARSAL=1` (no tag move), `LCB_REPO`, `LCB_PY` (default `.venv/bin/python3`), `LCB_BRANCH` and `LCB_WORKERS`:

1. Copy the five staged replacements to their targets.
2. `git mv` this draft spec to `docs/specs/phase-11.md` and the draft acceptance directory to `tests/acceptance/phase11/`.
3. Append the unticked Phase 11 lines to `docs/PROGRESS.md` and one `P11.U0` line to `docs/FOLLOWUPS.md`.
4. Before committing, run the Stop hook's gates: `ruff check scripts tests`, `validate --strict --require-skills --builtin-collisions`, pytest on every non-acceptance test directory plus `tests/acceptance/phase0`..`phase10`, and `--collect-only` on `tests/acceptance/phase11`.
5. Commit, move `spec-frozen` locally to the freeze commit (skipped in rehearsal), and run `printf '{}' | python3 .claude/hooks/stop_check.py` with `CLAUDE_PROJECT_DIR` set.

Unit notes, prototype diffs, the outline and the staged replacements stay in `docs/drafts/phase11/`. The owner moves `spec-frozen` on `origin` after the merge.

## Deliberately not in phase 11

| Deferred work | Proposed destination and reason |
|---|---|
| `--profile regulated-agent` (LinkML, SHACL/SPARQL/Ontop, Cedar/SymCC, RDFox, PROV-O), a mutable `.lcb/charter.json`, SaaS database branching, JVM/CPG tools, automatic `PostToolUse` on cheap models, the `plan-brief` HTML generator | Rejected for the stdlib core (outline section 4). |
| Mandatory `.lcb-policy.json` (removing the policy-less, scope-less pass-through) | A later phase by owner decision D1. |
| Cross-OS sandboxes (macOS, containers outside Linux `bwrap`) | Phase 12 (multi-host distribution). |
| Polyglot call graphs for Go, Rust, Java and SQL; 500–5,000-file sharded review clusters | Phase 12+. Phase 11 closes only the polyglot gaps the audit reproduced. |
| Working interactive adapters for Gemini (`AfterAgent`), Codex, ZCode and the OpenCode 2.x plugin | Their own units after Phase 11; `P11.U4` marks them `unverified`. |
| Remaining shell-guard bypasses and chained `.lcb` reads (`docs/FOLLOWUPS.md:216`, `:217`, `:220`) | Phase 12: each needs `shell_guard.py` work on the guard's decision path. |
| `pack._unquote_yaml_scalar` `#` handling (`docs/FOLLOWUPS.md:232`) | Phase 12 with a YAML-subset conformance table; no shipped skill is affected. |

## Human checks for the exit

1. **Freeze rehearsal on a quiet host.** Rehearsed once (`LCB_REHEARSAL=1`, `LCB_PY` set to the real venv): `2,588 passed, 0 failed` on the frozen state, `253` Phase 11 items collected, `ground --diff --check-links` clean on the freeze commit. Still open: the full `tests/` with `-n 8` on the U5 prototype, which the drafting run could not finish.
2. **Stop hook without the venv active.** After the freeze, start Claude Code from a shell where `python3` is the system Python and confirm the Stop hook passes (`test_ci_workflow.py` no longer hits PEP 668).
3. **Antigravity live.** In a real `agy` session in a foreign repository, confirm the hook chain runs through a POSIX shell and blocks a protected write, and that `agy plugin validate --strict` accepts `${LCB_ROOT:-}` (not verifiable offline).
4. **Live skill discovery.** Run `tests/scenarios/run_eval.py --discovery` on all seven skills: `100%` positive recall, `>= 85%` exact single-skill match, `0%` negative false positives.
5. **Profiles.** Build one small HTTP + SQLite service and one queue worker with `project init/check/accept --spec`; confirm a restart-losing service and a double-applying worker are red, not infrastructure errors.

## Decisions (owner)

Recorded 9 December 2026 (last line of `docs/FOLLOWUPS.md`); rationale in `docs/drafts/phase-11-outline.md`.

1. **D1 — active-scope invariant.** Enforce the active-scope lock and the non-trivial oracle rule whenever `.lcb/scope.json` is active, even without `.lcb-policy.json`; scope-less, policy-less repositories stay pass-through.
2. **D2 — one pre-Phase-11 `spec-frozen` bundle (`P11.U0`).** Stop hook `.venv` interpreter and 8-worker cap, `CLAUDE_PROJECT_DIR` cleanup, the Python 3.11 help wrap, `alignment.py` observer pins, `review_cells.py` `unverified_extra`. Three of the five were already in `6fa79f7`; the freeze applies the rest.
3. **D3 — seven orthogonal canonical skills**, flat `scripts/lib/*.py` modules and pluggable `profiles/`.
4. **D4 — first-class hosts:** Antigravity, Claude Code and the headless OpenCode 2.4 HTTP driver; everything else `unverified`.

### Open points for this round (drafting deviations from the outline)

- **O1 (`P11.U3`).** Snapshots use `read-tree` + `checkout-index` into a private index outside the repository instead of `git worktree add` (no hooks, no `.git/worktrees` entry, no `foreign_git_dir`).
- **O2 (`P11.U7`).** Dependencies are `U0` and `U4` (`pack.py`), not `U3` and `U6`; pins live in per-profile `observer-pins.<profile>.json` files so the `cli-json-v1` set and the frozen `Owner.pin` helpers stay untouched.
- **O3 (`P11.U2`).** A bracket path in `protected_paths` now also protects its literal file (fail-closed widening).
- **O4 (`P11.U6`).** `max_open_waves` counts open claims across all linked worktrees; an unreadable checkpoint counts as open.
- **O5 (`P11.U5`).** `goldfish align-pack` in the outline does not exist; the skill uses `project align-pack --spec` and `goldfish pack --spec`.
- **O6 (`P11.U1`).** `compute_tree_hash` keeps the `.lcb` exclude and decides it with `git check-ignore --no-index` instead of the outline's `git add -A` + `git rm --cached` (dropping the exclude broke a frozen phase6 test); the `scripts/lib/README.md` citation moves from `guard.py:_commands_match` to `scope_rules.py:commands_match` because `ground` cannot resolve an import alias; and `scope lock-tests` without a policy may no longer move the base past an edited locked test (otherwise D1 could be undone).
- **O7 (`P11.U1`).** D1 reverses legacy behaviour pinned by 8 existing tests in `tests/unit/test_scope_lock.py`, `test_scope_fields.py`, `test_approval.py`, `test_triage.py` and `test_verify_guard.py`; each keeps its assertions and now asserts the refusal followed by the way out (listed in `docs/drafts/phase11/unit-u1.md`).
