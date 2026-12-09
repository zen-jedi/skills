# P11.U2 — literal `[id]` globs, polyglot `is_test_path`, single-package fan-in + `door_kind`, and `ground` gaps

Status: draft for owner review. Code sites below are at `fdb0ca7` (identical to `6fa79f7` for every file this unit touches).

## Closes

FOLLOWUPS lines 204 (comma line lists in `ground --diff`), 221 (`[id]` globs), 222 (polyglot test paths), 225 (TS `export * from`), 226 (`__init__.py` re-exports without `__all__`), 227 (reference-style links and `docs/foo(1).md`) and 228 (single-package fan-in), plus the additive `door_kind` field from `docs/drafts/phase-11-outline.md` (P11.U2, item 2).

## Dependencies and `May touch`

**Dependencies.** Ordered after `P11.U1`: both units edit `scripts/lib/triage.py` (U1: re-triage lock under an active scope; U2: glob, target and fan-in code, disjoint functions) and `scripts/lib/git_ops.py` (U1: `compute_tree_hash`; U2: `is_test_path` and `_TEST_DIR_SEGMENTS` only). `P11.U3` comes after U2 if it registers `prove-test` in `scripts/lib/sandbox.py` command sets.

**May touch.** `scripts/lib/triage.py`, `scripts/lib/git_ops.py` (`is_test_path` and its constants only), `scripts/lib/ground.py`, new `scripts/lib/ground_links.py`, `schemas/triage_result.schema.json`, `scripts/lib/sandbox.py` (only if a sandbox-specific change turns out necessary; the prototype needs none), `scripts/lib/weakened_tests.py` (only if needed; the prototype needs none), and additions to `tests/unit/test_triage.py`, `tests/unit/test_ground.py` and `tests/unit/test_git_ops.py` (no existing assertion changes; the `src/commands/test/run.ts -> False` row at `tests/unit/test_git_ops.py:185` stays).

**Not touched.** `scripts/lib/guard.py` (`0` lines: it imports `_matches_glob` from `triage.py`, see `scripts/lib/guard.py:100`, so the glob fix reaches every guard and hook check without editing it), `scripts/lcb.py`, `README.md`, `SUPPORT.md`, `scripts/lib/README.md` (word count unchanged at `8,264`; no README-cited name moves: `ground._extract_markdown_links` stays as a one-line facade and `_check_markdown_links`, `_extract_symbols_for_text`, `_parse_citation` and `_check_diff_drift` keep their names).

## Contract

### 1. Literal-safe globs (`triage._glob_to_regex`, `triage._matches_glob`, triage targets)

Code sites: `scripts/lib/triage.py:139` (`_glob_to_regex`), `scripts/lib/triage.py:180` (`_matches_glob`), `scripts/lib/triage.py:341` (target glob detection). Consumers that inherit the fix unchanged: `scripts/lib/guard.py:442` and the other `_matches_glob` calls in `guard.py`, `scripts/lib/policy.py:115`, `scripts/lib/sandbox.py:453` (`_expand_globs`).

- `_matches_glob(path, pattern)` returns `True` first when the normalized path equals the normalized pattern, before any regex is compiled.
- In `_glob_to_regex`, a bracket expression `[...]` matches **either its own literal text or one character of its class** (today it matches only the class). So `app/users/[id]/page.tsx` and `app/users/[id]/**` match the literal Next.js path, and the class reading (`app/users/i/page.tsx`) keeps matching as before: a protected or locked pattern never protects less than it did. `[!x]` and `[^x]` keep their negated-class meaning, `[[]id]` keeps working, and backslashes and `[` inside a class are escaped so no `FutureWarning`/`re.error` is possible.
- An empty `[]` and an unclosed `[` are literal text. `src/a[]b.ts` no longer raises `re.PatternError`; today that pattern in a policy makes every hook call deny with `LCB guard failed: PatternError` and makes `sandbox-profile` exit `1` `internal_error`.
- `triage --targets X`: when `X` (normalized) is a tracked or untracked repository file, it is a literal target, even if it contains `*?[`; only otherwise is it expanded as a glob. A bracket target that names no file keeps exit `2` `missing_target`.
- `sandbox-profile`: a matched path that contains `[` still gets no exact Claude Code rule (`_UNSAFE_RULE_PATH_RE`, `scripts/lib/sandbox.py:389`); it is now listed in the `glob_not_enforced_by_sandbox` warning's `unexpanded` list instead of being missed (today `expanded` names `app/users/i/page.tsx` and the literal page is not matched at all).
- Behaviour change (owner-visible): on `fdb0ca7` a policy `protected_paths: ["app/users/[id]/page.tsx"]` lets a write to `app/users/[id]/page.tsx` through (`permissionDecision: "allow"`) while blocking `app/users/i/page.tsx`. After U2 both are blocked. No refusal code changes.

### 2. Polyglot `is_test_path` (`scripts/lib/git_ops.py:835`)

- Add `__mocks__` to the directory segments that mark a test path anywhere (`_TEST_DIR_SEGMENTS`, `scripts/lib/git_ops.py:43`).
- `test/` and `spec/` mark a test path only at a test root: the first path segment (`test/helper.js`, `spec/models/user_spec.rb`) or directly under a `src` segment (`src/test/java/FooTest.java`, `services/api/src/test/kotlin/ApiTest.kt`). `src/commands/test/run.ts` stays `False`, as do `src/spec_parser.py` and `docs/test-plan.md`.
- Add the file pattern `*.type-test.*` beside `*.spec.*` and `*.test.*`.
- Effect: such files land in `test_files`, not `nontest_files`, in `guard` output and no longer count against `max_nontest_files` (`nontest_file_cap_exceeded`). `weakened_tests.audit_change` (`scripts/lib/weakened_tests.py:652`) now also sees them; it only parses Python test functions, so non-Python files and mocks produce no violations (prototype: no frozen phase 8 / phase 10 audit test changes).

### 3. Single-package fan-in and `door_kind` (`scripts/lib/triage.py:1186`)

- `_analyze_packages_and_imports` records **same-package, non-test importer files** of each target (today same-package imports are dropped at `scripts/lib/triage.py:1186`, and same-package grep matches are skipped at `scripts/lib/triage.py:1232`). The grep-driven path parses only the files `git grep` already matched; the fallback path (no `git grep`) keeps today's skip, so internal fan-in is `0` there.
- New constant `INTERNAL_FAN_IN_SEAM_MIN = 5`. `entrypoint_fan_in` gains top-level `max_internal_importers` (int, always present); a target with `>= 5` internal importers gets a `per_target` entry with `is_entrypoint: true`, `internal_importers` (sorted paths) and `internal_importer_count`. Existing keys (`max_external_packages`, `external_packages`, `per_target[*].external_packages`, `external_package_count`) keep their meaning.
- `public_api_or_migration_seam` fires when `max_external_packages >= 2` (unchanged, `scripts/lib/triage.py:1990`) **or** the triage covers exactly one package and `max_internal_importers >= 5`. With `--allow-public-api` (legacy repos only) the stop is lifted as before.
- New top-level triage field `door_kind`: `"one_way"` when the change touches a migration or a public seam (whether or not `--allow-public-api` lifted the stop), else `"two_way"`. `schemas/triage_result.schema.json` adds `"door_kind": {"type": "string", "enum": ["two_way", "one_way"]}` (additive, not required, so earlier results stay valid).
- For `one_way`, `next_steps` gains one step (no backticked command, so the P10.U2 prefixing rule is unaffected) telling the agent to change the seam in three releasable steps: Expand, then Migrate, then Contract.
- Test importers never count (`is_test_path`), so six tests importing a module do not raise the seam.

### 4. `ground` re-exports, links and line lists (`scripts/lib/ground.py`, new `scripts/lib/ground_links.py`)

- **TS `export * from './x'`, one hop, cycle-safe.** `_extract_symbols_for_text` (`scripts/lib/ground.py:1720`) takes an optional reader (`repo-relative path -> text | None`) and the file's repo-relative path. For each relative `export * from` it resolves `./x` (`""`, `.ts`, `.tsx`, `.d.ts`, `.mts`, `.cts`, `.js`, `.jsx`, `.mjs`, `.cjs`, then `x/index.*`) and adds that file's own exports (`star_reexport` kind, line of the `export *` statement) without following that file's own `export *`. A 2-hop chain (`top.ts -> index.ts -> store.ts`) therefore still gives `symbol_not_found`, and `a.ts <-> b.ts` cannot loop. `export * as ns from` keeps its `namespace_reexport` handling (`scripts/lib/ground.py:1506`). The reader is the working tree for `--citations`, the base commit and the head (or working tree) for `--diff` exports, and the cached head text for doc citations inside `--diff`.
- **Python `__init__.py` without `__all__`.** In a file named `__init__.py` with no `__all__`, every relative `from .x import Name` (level `>= 1`) with a public name becomes an exported `reexport` symbol (`scripts/lib/ground.py:318`). Absolute imports (`from os import path`) are not re-exports. With `__all__`, today's rule (`__all__` decides) is unchanged.
- **`--diff` removals.** Because both sides use the reader, moving `Store` from `index.ts` into `store.ts` behind `export * from './store'` (or from `pkg/__init__.py` into `pkg/store.py` behind `from .store import Store`) is no longer listed in `diff_drift.removed_or_renamed_symbols`; a real rename behind the barrel still is.
- **Markdown links** move to `ground_links.extract_markdown_links`; `ground._extract_markdown_links` (`scripts/lib/ground.py:2462`) becomes a facade. Inline destinations keep balanced parentheses (`docs/foo(1).md`, today cut to `docs/foo(1`); reference definitions `[label]: target` (and `<target>`) outside fences and inline code are checked like inline links, so a broken `[g][ref]` / `[ref]: docs/missing.md` gives `--check-links` exit `3` with `reason: "missing_target"`. Reference uses without a definition are plain text (CommonMark) and are not reported. URLs stay skipped.
- **Line lists.** A citation spec of comma-separated lines or ranges (`path:10,20`, `path:1,2-3`, `L` prefixes allowed) is a line citation of kind `"line_list"` with `line = min` and `end_line = max`; every item is bounds-checked, and one out-of-range item gives `exists: false`, `reason: "line_out_of_bounds (1..N)"` (exit `3`). Single lines and `N-M` ranges keep kinds `"line"`/`"line_range"` (`_LINE_RANGE_RE`, `scripts/lib/ground.py:36`). This closes FOLLOWUPS line 204: `ground --diff` no longer reports `symbol_not_found` for a backticked mention of `scripts/lib/review.py` lines 76, 258 and 394 written as one comma list (prototype: both FOLLOWUPS examples ground as `line_list`). Bracketed citations (`bracket_cite_re`, `scripts/lib/ground.py:2193`) are unchanged.

No new CLI subcommand, flag, exit code or error code. New JSON: triage `door_kind`, `entrypoint_fan_in.max_internal_importers`, `per_target[*].internal_importers` / `internal_importer_count`; ground citation kind `"line_list"` and symbol kind `"star_reexport"`.

## Acceptance

`docs/drafts/acceptance/phase11/test_u2_globs_tests_fanin_ground.py` (45 items). Planted negative controls: a literal pattern naming a sibling file still leaves the edited page `out_of_scope`; a bracket target naming a missing file stays exit `2` `missing_target`; `src/commands/test/run.ts` still burns the cap (`nontest_file_cap_exceeded`, `nontest_count == 2`); four importers, or six importers that are all tests, do not raise the seam; a broken reference link, an out-of-range line list, a 2-hop `export *` chain, an absolute import in `__init__.py`, and a real rename behind a barrel all still fail. The cap test asserts the exact `test_count == 5`. Regression controls that also pass on base: `app/**`, `[[]id]`, missing bracket target, nested `test` dir, below-threshold and test-only fan-in, 2-hop/absolute-import misses, real rename, dead inline link.

## Mutants (prototype `p11u2-prototype.diff`)

| ID | Mutation | Collected / failed | Killing test(s) (measured) |
|---|---|---:|---|
| `U2-M1` | bracket expression back to class-only in `_glob_to_regex` | 45 / 1 | `test_bracket_literal_allowed_paths_admit_the_edit[literal_dir_glob]` |
| `U2-M1b` | drop the exact-equality fast path in `_matches_glob` | 45 / 0 | equivalent while the literal alternative of `U2-M1` stands (two layers on purpose: the fast path also covers patterns `_glob_to_regex` cannot express) |
| `U2-M2` | empty `[]` read as a class again | 45 / 1 | `test_empty_bracket_pattern_no_longer_crashes_every_hook` |
| `U2-M3` | drop the `src/test` root rule in `is_test_path` | 45 / 3 | both `src/test` rows of `test_is_test_path_polyglot_layouts`, `test_polyglot_test_files_do_not_burn_the_nontest_cap` |
| `U2-M4` | count test files as internal importers | 45 / 1 | `test_planted_low_or_test_only_fan_in_does_not_raise_the_seam[tests_only]` |
| `U2-M5` | `door_kind` always `two_way` | 45 / 4 | both `test_single_package_internal_fan_in_raises_seam_and_one_way_door` cases, `test_allow_public_api_lifts_the_stop_but_keeps_one_way_door`, `test_door_kind_two_way_below_threshold_and_one_way_for_migrations` |
| `U2-M6` | no `export *` reader on the `--diff` head side | 45 / 1 | `test_ground_diff_moving_a_symbol_behind_a_barrel_is_not_removal[ts]` |
| `U2-M7` | ignore reference definitions | 45 / 2 | `test_planted_broken_reference_link_fails_check_links`, `test_reference_links_and_balanced_parens_are_checked` |
| `U2-M8` | skip bounds checks on line lists | 45 / 1 | `test_planted_out_of_range_line_list_still_fails` |
| `U2-M9` | treat absolute imports in `__init__.py` as re-exports | 45 / 1 | `test_planted_star_export_misses_still_fail` |
| `U2-M10` | internal fan-in threshold `5 -> 4` | 45 / 2 | `test_planted_low_or_test_only_fan_in_does_not_raise_the_seam[below_threshold]`, `test_door_kind_two_way_below_threshold_and_one_way_for_migrations` |

10 of 11 mutants killed on real assertions (no fixture errors); `U2-M1b` is an equivalent mutant on this prototype.

## Evidence

Measured on 9 December 2026 in standalone clones of `fdb0ca7` with the four `P11.U0` replacements applied (`scripts/lib/project_cli.py`, `tests/acceptance/phase9/p9_helpers.py`, `tests/acceptance/phase10/test_u3_p9_hardening.py`, `tests/scenarios/release_matrix/review_cells.py`), the acceptance file copied to `tests/acceptance/phase11/`, repo `.venv` (`pytest 9.2.0`, `ruff 0.17.6`), disposable `HOME`, short `TMPDIR`.

| Run | Collected | Failed | Passed |
|---|---:|---:|---:|
| Base (`fdb0ca7` + U0), Python 3.14 | 45 | 28 | 17 |
| Base, again with `CLAUDE_PROJECT_DIR` set to the main checkout | 45 | 28 | 17 |
| Prototype (`p11u2-prototype.diff`), Python 3.14 | 45 | 0 | 45 |
| Prototype, with `CLAUDE_PROJECT_DIR` set | 45 | 0 | 45 |
| Prototype, Python 3.11 (collection and run) | 45 | 0 | 45 |

All 28 base failures are `AssertionError`s on the contract (no fixture errors, no skips, no network: the schema check resolves `$ref` from `schemas/` through a local registry). The 17 base passes are the declared regression controls plus `src/commands/test/run.ts`, `src/spec_parser.py`, `docs/test-plan.md`, `tests/unit/...` and `src/app.py` rows of the `is_test_path` table.

Prototype: 5 files, `+244 / -54` (`schemas/triage_result.schema.json`, `scripts/lib/git_ops.py`, `scripts/lib/ground.py`, new `scripts/lib/ground_links.py`, `scripts/lib/triage.py`); `scripts/lib/guard.py` unchanged at `2,433` lines; `ruff check scripts tests` clean; `validate --strict --require-skills --builtin-collisions` exit `0` (`0` errors, `0` warnings, `scripts/lib/README.md` `8,264` words). `ground --check-links` over every Markdown file in the clone (maintained docs, `docs/specs`, `docs/drafts`) reports the same `121` links and the same failures on base and prototype, so the reference-definition parser finds no new definitions in today's docs. Both FOLLOWUPS line 204 examples (`scripts/lib/review.py` lines 76, 258 and 394; `scripts/lib/ci_guard.py` lines 219, 237 and 342) ground as `line_list` on the prototype and as `symbol_not_found` on base.

Frozen and unit regression on the prototype, with `CLAUDE_PROJECT_DIR` set: `tests/acceptance/phase0`, `phase1`, `phase2`, `phase7`, `phase8`, `phase10/test_u1_doc_ratchet.py`, `phase10/test_u2_plan_lane.py`, `phase10/test_u4_audit_and_axioms.py` and `tests/unit`: `1,825` items, all passed. (The first `-n 8` run hit `ENOSPC` on the shared `/tmp` while other prototype clones ran, giving `11 failed, 318 errors`, every error `OSError: [Errno 28]`; the 16 affected files were rerun on a quiet disk: `308 passed` and `386 passed`, `0` failed.)

Not prototype-verified: nothing in the acceptance file; `scripts/lib/sandbox.py` and `scripts/lib/weakened_tests.py` needed no change, and no frozen test outside the list above was run against the prototype.
