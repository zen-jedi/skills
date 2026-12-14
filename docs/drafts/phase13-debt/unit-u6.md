# P13.U6 — lcb's git processes start from an allowlisted `GIT_*` environment

**Closes.** `docs/FOLLOWUPS.md` line 120 (P2.U2 review of 9567cbb: `run_git` and `approval.py`'s `verify-tag` keep a caller's `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_REPLACE_REF_BASE`). As a side effect it also closes line 119 (`GIT_NO_LAZY_FETCH` set with `setdefault`). Line references identify `12e40f4`.

**Dependencies.** None. Disjoint from P13.U4 (`ci_guard.py`) and P13.U5 (`sandbox.py`); only `scripts/lib/git_ops.py:run_git`, `scripts/lib/approval.py:_verify_signature` and the `pre-commit` entry of `scripts/lib/guard.py:_handle_guard` change.

## Problem

Every git process lcb starts inherits the caller's environment minus a short denylist:

- `scripts/lib/git_ops.py:run_git` (`git_ops.py:468`) copies `os.environ`, drops only `GIT_DIR`, `GIT_COMMON_DIR`, `GIT_WORK_TREE` (then sets them from `git_dirs`), sets `GIT_NO_LAZY_FETCH` with `setdefault`, applies `GIT_GRAFT_ENV` and removes `GIT_ENV_UNSET` (`GIT_SHALLOW_FILE`).
- `scripts/lib/approval.py:_verify_signature` (`approval.py:212`) drops `_GIT_ENV_DROP` (`GIT_DIR`, `GIT_WORK_TREE`, `GIT_CONFIG`, `GIT_SHALLOW_FILE`) and every `GIT_CONFIG_*`.
- `GIT_NO_REPLACE_OBJECTS=1` is put into `os.environ` by `scripts/lcb.py:main` and `scripts/lib/guard.py:_handle_guard`, not by `run_git`, so a library caller (`prove_test`, tests importing `git_ops`) does not get it.

Every other git variable reaches git: `GIT_INDEX_FILE`, `GIT_OBJECT_DIRECTORY`, `GIT_ALTERNATE_OBJECT_DIRECTORIES`, `GIT_NAMESPACE`, `GIT_REPLACE_REF_BASE`, `GIT_CONFIG_PARAMETERS`, `GIT_CONFIG_COUNT`/`GIT_CONFIG_KEY_<n>`/`GIT_CONFIG_VALUE_<n>`, `GIT_EXEC_PATH`, ... It matters only where whoever controls lcb's environment is not the human (the live check of 2026-12-03 found that env prefixes keep an excluded command sandboxed, so in Claude Code this is a non-sandbox harness, a wrapper, or a hook runner that forwards variables). Measured on `12e40f4` through the public CLI (draft acceptance file below):

- `GIT_OBJECT_DIRECTORY=<empty dir>` makes `HEAD`'s policy unreadable, and `guard --mode hook-zcode-pretool` then **allows** a `Write` to a `protected_paths` file that it denies without the variable. In `guard --mode ci` the same variable turns `protected_path_modified` (exit 3) into `invalid_base_ref` (exit 2).
- A forged `GIT_INDEX_FILE` (an index whose entry for an edited file carries the file's stat data and `HEAD`'s blob id) hides the edit: `guard --mode cli` under an active scope reports `changed_files: []` and no `out_of_scope`. The hidden-flag check (`guard.py:596`, `ls-files -v`) does not catch it, since the entry has no flag.
- `GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.excludesFile GIT_CONFIG_VALUE_0=<file with "*">` (or the same through `GIT_CONFIG_PARAMETERS`) hides a new out-of-scope file from `guard --mode cli`. `unsafe_git_config` reads only the repository's local and worktree config, never these.

## Contract

### 1. The environment of every git process lcb starts

`run_git` builds the child environment as follows, in this order:

1. Every variable of `os.environ` whose name does **not** start with `GIT_`, unchanged.
2. From `os.environ`, only the `GIT_*` variables in `git_ops.GIT_ENV_ALLOW`:
   - `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM`: config *file locations* with the same authority as `~/.gitconfig`, which every lcb git call already reads. Frozen `tests/acceptance/phase9/test_u2_project_spec.py::test_approval_key_must_be_distinct_from_visible_commit_key[global]` needs `GIT_CONFIG_GLOBAL` (lcb must see a planted global `user.signingkey` to refuse), and every acceptance helper sets `GIT_CONFIG_NOSYSTEM=1`.
   - `GIT_CEILING_DIRECTORIES`: it can only stop discovery earlier.
   - `GIT_TRACE`: frozen `tests/acceptance/phase7/test_u2_one_policy_read_per_listing.py` and `tests/acceptance/phase12/test_u3_shard_graph_budget.py` count lcb's git calls through it.
   - `GIT_AUTHOR_NAME`, `GIT_AUTHOR_EMAIL`, `GIT_AUTHOR_DATE`, `GIT_COMMITTER_NAME`, `GIT_COMMITTER_EMAIL`, `GIT_COMMITTER_DATE`: identity only; they change no object lcb reads.
3. `GIT_INDEX_FILE` from `os.environ` **only** in `guard --mode pre-commit` (section 2).
4. lcb's own values, over anything above: `GIT_DIR`, `GIT_COMMON_DIR`, `GIT_WORK_TREE` from `git_dirs` (unchanged rule: unless `env` names `GIT_DIR`), `GIT_NO_LAZY_FETCH=1` (now forced, not `setdefault`), `GIT_NO_REPLACE_OBJECTS=1` (now set by `run_git` itself).
5. The caller's explicit `env=` argument (lcb's own internal uses: `GIT_INDEX_FILE` of a temporary index in `git_ops.compute_tree_hash`, `build.py`, `project.py`, `prove_test.py`; `GIT_DIR`/`GIT_WORK_TREE`/`GIT_DEFAULT_REF_FORMAT` in `project.py`; `GIT_DIR`/`GIT_COMMON_DIR` in `run.py`; the `LCB` identity in `run.py`).
6. `GIT_GRAFT_ENV` set last and `GIT_ENV_UNSET` removed, exactly as today.

`approval.py:_verify_signature` builds its `git verify-tag` environment the same way, but with the stricter allowlist it already has: no `GIT_CONFIG_*` at all (so neither `GIT_CONFIG_GLOBAL` nor `GIT_CONFIG_NOSYSTEM`), no `GIT_INDEX_FILE` exception; it keeps `GIT_TRACE` and `GIT_CEILING_DIRECTORIES`, then forces `GIT_NO_LAZY_FETCH=1`, `GIT_NO_REPLACE_OBJECTS=1` and `GIT_GRAFT_ENV` as today. `project_spec.valid_ref` already runs git with `env={"LC_ALL": "C"}` and is unchanged.

Observable result: the verdict of every `guard` mode, `triage`, `scope`, `verify`, `sandbox-profile` and `ci` with any non-allowlisted `GIT_*` variable set in lcb's environment equals the verdict without it. No new reason code, no new exit code, no new output field.

### 2. `pre-commit` keeps git's hook contract

Git hands its hooks the index it is about to commit: `GIT_INDEX_FILE=<git-dir>/index.lock` for `git commit -a`, `<git-dir>/next-index-<pid>.lock` for `git commit -- <paths>`, `.git/index` (relative) otherwise (measured with git 2.53). `guard --mode pre-commit` (snapshot `index`, `guard.py:1027`) must audit that index, so in that mode only, the caller's `GIT_INDEX_FILE` is passed to every `run_git` call (relative values resolve against the repository top level, as git's own `-C <repo>` does today). Measured: `git commit -a` that weakens a test is refused with `weakened_test` today; with the variable dropped, the same commit goes through. That control is in the acceptance file.

### 3. What does not change

- Commands lcb runs for the human (`verify_commands`, `ci_commands`, `prove-test` commands, `run drive` verifiers) are not git processes lcb starts; their environments are unchanged (`without_graft_env`, `ci_guard`'s own drops, `prove_test._GIT_LOCATION_ENV`). FOLLOWUPS line 118 (`verify` passes on `GIT_NO_REPLACE_OBJECTS=1`) stays open.
- `scripts/lcb.py:main` and `guard._handle_guard` still put `GIT_NO_REPLACE_OBJECTS=1` into `os.environ` (byte-identical), so those commands' children see what they see today.
- The `-c` safety arguments (`GIT_SAFETY_ARGS`), `check_commondir`, `check_shallow`, `system_binary` lookup, `unsafe_git_config` and its allowlist are unchanged.

## Compatibility

Byte-identical: every JSON output, exit code and reason code when no non-allowlisted `GIT_*` variable is set; the signature of `run_git`; `GIT_GRAFT_ENV`/`GIT_ENV_UNSET`; every frozen acceptance test (none sets a non-allowlisted `GIT_*` variable for an lcb process other than the `GIT_INDEX_FILE`/`GIT_DIR`/`GIT_WORK_TREE` that `p0_helpers.clean_env` and the phase-10 helpers *remove*; checked by grep over `tests/acceptance`).

Frozen spec sentences amended:

- `docs/specs/phase-3.md` ("Reconciling with phase 2", `run_git` list): "`GIT_NO_LAZY_FETCH`." becomes "`GIT_NO_LAZY_FETCH=1`, forced over the caller's value; and, before all of these, the caller's `GIT_*` variables are dropped except `git_ops.GIT_ENV_ALLOW` (P13.U6; `GIT_INDEX_FILE` passes only in `guard --mode pre-commit`)."
- `docs/specs/phase-3.md` ("What lcb reads from git"): "`scripts/lcb.py` sets `GIT_NO_REPLACE_OBJECTS=1` for every command, so a replace ref changes neither a run's checkpoint nor a reviewed snapshot." becomes "`scripts/lcb.py` sets `GIT_NO_REPLACE_OBJECTS=1` for every command, and `run_git` and `approval.py` set it on every git process they start, so a replace ref changes neither a run's checkpoint nor a reviewed snapshot, whoever calls `run_git`."
- `docs/specs/phase-2.md` ("Deliberately not in phase 2"): "`GIT_CONFIG_GLOBAL`/`GIT_CONFIG_COUNT` prefixes not yet tried live" gains "; `GIT_CONFIG_COUNT`/`GIT_CONFIG_PARAMETERS` no longer reach lcb's git (P13.U6), `GIT_CONFIG_GLOBAL` still does by design".

The `run_git` docstring sentence "An ambient value (e.g. from a parent git hook) is never used." becomes true for every `GIT_*` variable outside the allowlist.

## May touch

`scripts/lib/git_ops.py` (`run_git`, new `GIT_ENV_ALLOW` and one helper that builds the base environment; net lines `<= +25`), `scripts/lib/approval.py` (`_verify_signature`, `_GIT_ENV_DROP`), `scripts/lib/guard.py` (`_handle_guard`: enable the `pre-commit` index exception only), `scripts/lib/README.md` (one sentence in the git-safety bullet, word-neutral within its frozen pin), `docs/FOLLOWUPS.md` (resolve lines 119 and 120), `tests/unit/test_git_ops.py`, `tests/unit/test_approval.py` (new cases only), new `tests/unit/test_git_env_allowlist.py`. Not touched: `scripts/lcb.py`, `ci_guard.py`, `prove_test.py`, `sandbox.py`.

## Acceptance

`tests/acceptance/phase13/test_u6_git_env_allowlist.py` (staged at `docs/drafts/phase13-debt/acceptance/`), 7 items:

| Item | Checks |
|---|---|
| `test_object_directory_cannot_turn_a_protected_write_into_allow` | pretool `Write` to `migrations/001.sql` with `GIT_OBJECT_DIRECTORY=<empty>` gives the same `deny` and reason as without |
| `test_object_directory_cannot_change_the_ci_verdict` | `guard --mode ci --base-ref` on a committed protected change: same exit `3` and codes with the variable |
| `test_a_forged_index_cannot_hide_an_out_of_scope_edit` | forged stat-matched `GIT_INDEX_FILE` (the test first proves plain git is fooled): `guard --mode cli` codes and `changed_files` equal the plain run (`out_of_scope`, `migrations/001.sql`) |
| `test_command_line_config_from_the_environment_cannot_hide_an_untracked_file[GIT_CONFIG_COUNT\|GIT_CONFIG_PARAMETERS]` | an excludes-everything file through env config: same codes and `changed_files` (`src/extra.py`) |
| `test_pre_commit_still_judges_the_index_git_is_committing` (control) | real pre-commit hook, `git commit -a` weakening a test: refused with `weakened_test`, `HEAD` unchanged |
| `test_git_trace_still_reaches_lcb_git` (control) | `GIT_TRACE` from the caller still writes git's trace |

## RED evidence

Measured on 2026-12-14 in a scratch copy of the clone at `12e40f4` (`.venv`, Python 3.14, git 2.53), test file copied to `tests/acceptance/phase13/`:

- `5 failed, 2 passed in 27.27s`. The two controls pass. The five failures are the missing behavior, not test bugs:
  - `test_object_directory_cannot_turn_a_protected_write_into_allow`: `GIT_OBJECT_DIRECTORY changed the decision: ('allow', '')` (`'allow' != 'deny'`).
  - `test_object_directory_cannot_change_the_ci_verdict`: `{'code': 'invalid_base_ref', 'exit_code': 2, ...}`, `(2, []) != (3, ['protected_path_modified'])`.
  - `test_a_forged_index_cannot_hide_an_out_of_scope_edit`: `(['stale_or_missing_verify_receipt'], []) != (['out_of_scope', 'stale_or_missing_verify_receipt'], ['migrations/001.sql'])`.
  - both `test_command_line_config_from_the_environment_cannot_hide_an_untracked_file` cases: `(['stale_or_missing_verify_receipt'], []) != (['out_of_scope', 'stale_or_missing_verify_receipt'], ['src/extra.py'])`.
- Python 3.11 (`/var/tmp/lcb-glm-py311/bin/python`): the same 5 failures with the same messages, the same 2 passes.
- Prototype check (throwaway, not part of the draft): `run_git` building its environment as in section 1 (allowlist above, `GIT_NO_LAZY_FETCH`/`GIT_NO_REPLACE_OBJECTS` forced), a module flag set by `_handle_guard` for `pre-commit`, and `_verify_signature` dropping every `GIT_*` but `GIT_TRACE`/`GIT_CEILING_DIRECTORIES`: the draft file 7/7 green, and these frozen and unit files stayed green (164 passed): phase7 `test_u2_one_policy_read_per_listing.py`, phase2 `test_u2_grafts_shallow.py`, phase0 `test_u6_approval.py`, `test_u7_ci.py`, `test_u11_scope_tamper.py`, phase11 `test_u3_prove_test.py`, phase12 `test_u3_shard_graph_budget.py`, phase9 `test_approval_key_must_be_distinct_from_visible_commit_key` (all three places), `tests/unit/test_approval.py`, `tests/unit/test_grafts_shallow.py`. A second batch also stayed green (421 passed): `tests/unit/test_sandbox.py` (it pins `GIT_NO_LAZY_FETCH=1` in `run_git`'s environment), `tests/unit/test_git_ops.py`, phase8 `test_u3_weakened_test.py`, phase6 `test_u2_trusted_refs.py`. The full suite was not run (out of scope for a draft); the implementer runs it.

## Known limits

- `GIT_CONFIG_GLOBAL`/`GIT_CONFIG_SYSTEM` stay honoured, so a caller that controls lcb's environment can still point git at a config file with `core.excludesFile`, `core.attributesFile` or `status.*` and hide changes the same way the dropped `GIT_CONFIG_COUNT` did. Dropping them breaks the frozen phase-9 test (owner decision 1).
- `pre-commit` honours whatever `GIT_INDEX_FILE` its caller passes. Git sets it for real hooks; a caller that runs `guard --mode pre-commit` by hand with a forged index fools only that hand-run check, not the commit (git commits the index it was given, which is what the guard audited).
- Only git processes change. A `verify_commands`/`ci_commands` entry still runs with the caller's `GIT_*` (what `git` inside the tests sees is the project's business; `prove_test` already drops `_GIT_LOCATION_ENV` for its snapshot).
- `GIT_NAMESPACE` and `GIT_REPLACE_REF_BASE` showed no effect on any CLI verdict at `12e40f4` (namespaces do not apply to `HEAD` or plain ref reads; `GIT_NO_REPLACE_OBJECTS=1` is already set by `lcb.py`); they are dropped for uniformity, and the acceptance file does not pin them.
- New variables a future git adds are dropped by default; a future *useful* one (for example a new trace variable) needs an allowlist change.

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. Config-location variables: (a) allow `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM` in `run_git`; allowing only `GIT_CONFIG_NOSYSTEM` (option c) is a follow-up phase that also amends the phase-9 test.
2. `GIT_INDEX_FILE` in `pre-commit`: (a) honour any value, in `guard --mode pre-commit` only.
3. Allowlist breadth for diagnostics: (a) `GIT_TRACE` only.
4. Identity variables: (a) allow `GIT_AUTHOR_*` / `GIT_COMMITTER_*` (the six listed in Contract section 1).
