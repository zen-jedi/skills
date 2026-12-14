# P13.U7 — A locked test that is a symlink also locks the file it points to

Status: **P13.U7** in `docs/specs/phase-13-debt.md` (unit id and spec file assigned at freeze, 2026-12-14). Repository line references are to `12e40f4`.

**Closes.** `docs/FOLLOWUPS.md` line 28 (P0.U7 re-review 2): "a locked file that is a symlink is checked by its link text and must run a test, but the target that supplies its tests is not locked, so a change can cut the target down to one trivial test".

**Dependencies.** None. It shares `scripts/lib/guard.py` with P13.U8 (different functions: P13.U7 touches `_evaluate_guard` and `_locked_files_changed_between`, P13.U8 touches `run_verification`). Land P13.U7 and P13.U8 in either order.

## Problem

A locked path's content is checked by its git tree entry only. For a symlink (mode `120000`) that entry is the link text, so the link is locked but its target is not:

- **CI.** `scripts/lib/ci_guard.py:_ci_policy_violations` (line 174) reports `locked_test_modified` only for a changed path that itself matches base `locked_tests`. A change to `suite/cases.py`, reached through the locked `tests/test_locked.py -> ../suite/cases.py`, matches nothing. `scripts/lib/ci_guard.py:_expected_locked_tests` (line 521) reads `git cat-file blob <base>:<link>`, which is the link text, so `ast` lists no tests; P0.U7's fallback and TD-16's dynamic inventory then accept whatever the run reports through the link.
- **Local guard.** `scripts/lib/guard.py:_evaluate_guard` (the `locked_scope_changed` loop at line 1008) resolves each *changed* path forward with `realpath_in_repo` and reports it when that path or its resolution matches `locked_test_paths`. The reverse direction (a changed file that a locked link *points to*) is never checked. `scripts/lib/guard.py:_locked_files_changed_between` (line 475) has the same gap, so `scope lock-tests --ref <commit that edited the target>` moves the locked base past the edit.
- **The weakened-test audit does not close it.** `scripts/lib/weakened_tests.py:audit_change` audits only `is_test_path` files and judges strength heuristically. Measured on `12e40f4`: a target named `suite/cases.py` cut to one `assert True` test, a test-named target `suite/test_impl.py` whose assertions are retuned to the broken code (same count and strength), a two-hop chain, and a symlinked locked directory all pass `guard --mode ci --run-verify` with exit `0` and `violations: []`. Local `guard` passes the cut target too.

## Contract

### 1. The locked link closure

For a commit `B` and a list of locked patterns, the **link closure** maps each repository path reached through a locked symlink to the locked link that reaches it:

- Start from each tree entry of `B` (`git ls-tree -r -z B`) whose mode is `120000` and which matches a locked pattern (`triage._matches_glob`, unchanged).
- Resolve its link text the way the OS would resolve it in a checkout of `B`: relative to the link's directory, POSIX `..` and `.` handled lexically, and every symlink met on the way (the final entry or a directory component) followed through `B`'s tree. At most 40 links per chain (Linux's `MAXSYMLINKS`).
- Every in-repository path met on the way joins the closure: each intermediate link entry and the final target. A final target that is a tree (a directory) covers that directory and every path below it.
- Read from `B`'s tree only, never from the working tree, so the change under review cannot shrink the closure.

A chain that leaves the repository, dangles, loops, exceeds 40 links or ends at a submodule is **unresolved**; its handling is owner decision 1 (the recommended contract is in that decision; the acceptance file below does not test it).

### 2. CI: `guard --mode ci`

With `B` = the base commit and the base policy's `locked_tests`, a changed path (`_ci_changed_paths`, unchanged) that is in the link closure and does not itself match `locked_tests` is reported as:

```json
{"code": "locked_test_modified", "path": "<changed path>", "via": "<locked link>",
 "message": "Locked test '<changed path>' changed since <ref>: it is the target of the locked symlink '<locked link>' (policy locked_tests: '<pattern>'). Next: restore it from the base commit (git checkout <base> -- <path>) and fix the code instead."}
```

- Exit `3`, as for any `locked_test_modified`. The code is the existing one (`docs/specs/phase-0.md` "New CI violation codes"); `via` is an additive key (`schemas/guard_result.schema.json` violations already allow additional properties). A path that matches `locked_tests` directly keeps today's violation with no `via` and is never reported twice.
- Approval handling (`apply_ci_approval`) treats it exactly like any other `locked_test_modified`.
- Unchanged: the run check (`_expected_locked_tests`, `_locked_test_violations`) and its result keys, the weakened-test audit (a test-named target may also show as `weakened_test`), `tests_executed`.

### 3. Local guard under an active scope

With `B` = the scope's `locked_tests_base_ref`, else its `base_ref` (the commit `_locked_files_changed_between` already uses) and `scope.locked_test_paths`:

- `guard` (every mode that runs `_evaluate_guard`: `cli`, `pre-commit`, `pre-push`, the stop hooks, and `ci` with a scope) reports a path in `locked_scope_changed` (working-tree or committed since `B`, unchanged) that is in the link closure as the violation of section 2 (`locked_test_modified`, `path`, `via`; message "Locked characterization/repro test modified through the locked symlink '<link>': '<path>'"). Exit `3`.
- `scope lock-tests --ref <sha>` refuses to move `locked_tests_base_ref` when a closure path differs between `B` and `<sha>`: exit `3` `scope_widening_blocked`, `details.changed_locked_files` lists it (with the directly locked files, sorted), `.lcb/scope.json` byte-identical. Same code and details key as today.
- An unborn `B` (scope `base_ref` `HEAD` before the first commit) has no tree, so the closure is empty (today's behaviour; see Known limits).
- The pretool hooks are owner decision 2 (not in the recommended contract).

## Compatibility

- Byte-identical: every result for a repository with no locked symlink (the closure is empty and no code path changes output); the run check; `tests_executed`; CI's `changed_files`, `test_audit` and approval payloads; local `out_of_scope`, cap and receipt checks.
- Only adds refusals. A repository whose locked symlink points at a file the change edits now exits `3` where it exited `0`.
- Frozen spec sentences amended (wording only; the behaviour is a strict narrowing):
  - `docs/specs/phase-0.md` P0.U7: "`locked_test_modified` for changed files matching base `locked_tests`;" becomes "`locked_test_modified` for changed files matching base `locked_tests`, or reached at the base through a symlink that matches them (`via` names the link);".
  - `docs/specs/phase-0.md` Shared contracts, policy file: "`locked_tests`: globs whose content must not change relative to the base commit in CI." gains "A locked symlink's content includes the in-repository files and directories it resolves to at the base."
- No frozen acceptance assertion changes. Checked against the symlink cases already pinned: `tests/unit/test_ci_policy.py::test_path_level_bypasses_are_violations[symlink-locked]` (the locked file replaced by a link: still `locked_test_modified` on the link) and `tests/unit/test_ci_policy.py::test_locked_file_with_unlistable_tests_is_still_checked[symlink]` (the run check, untouched) keep passing unchanged. No unit test needs editing.
- `scripts/lib/README.md` (8,263 words, frozen pin `<= 8,265`): no change recommended; if the CI bullet must mention `via`, keep it word-neutral.

## May touch

`scripts/lib/scope_rules.py` (new `locked_link_closure`), `scripts/lib/ci_guard.py` (`_ci_policy_violations`, `_evaluate_ci_policy` passes the closure), `scripts/lib/guard.py` (`_evaluate_guard` locked loop, `_locked_files_changed_between`), new `tests/unit/test_locked_link_closure.py`, `docs/FOLLOWUPS.md` (resolve line 28), `docs/PROGRESS.md`. Not touched: `scripts/lib/weakened_tests.py`, `scripts/lib/junit.py`, schemas, `scripts/lib/README.md`, `skills/`.

## Acceptance

`tests/acceptance/phase13/test_u7_locked_symlink_target.py` (staged at `docs/drafts/phase13-debt/acceptance/`), 12 items, every one a subprocess run of `lcb.py` on a synthetic repository whose locked `tests/test_locked.py` is a committed symlink:

| Test | Items | Kind |
|---|---:|---|
| `test_ci_refuses_an_edit_to_the_target_of_a_locked_symlink` | 2 | planted: non-test-named target cut to one trivial test; test-named target retuned with the same strength. Expects exit `3`, one `locked_test_modified` on the target with `via == "tests/test_locked.py"` and the link named in `message` |
| `test_ci_follows_a_chain_of_locked_links` | 2 | planted: two-hop chain, last file edited / middle link retargeted; `via` is the locked link |
| `test_ci_refuses_an_edit_under_a_locked_directory_link` | 1 | planted: `tests/shared -> ../shared` locked by name, a file under `shared/` retuned |
| `test_ci_clean_change_beside_a_locked_symlink_passes` | 1 | control: exit `0`, `violations == []`, `tests_executed == 2` |
| `test_ci_retargeted_link_is_still_locked_test_modified` | 1 | control (passes today): the link itself changed |
| `test_ci_unlocked_sibling_of_the_target_stays_editable` | 1 | control: `suite/helpers.py` beside the target stays free (no over-locking) |
| `test_local_guard_refuses_an_edit_to_the_target_of_a_locked_symlink` | 2 | planted: working-tree and committed edits under an active policy-less scope, after a passing `verify` (`tests_executed == 1`) |
| `test_local_guard_honest_change_beside_a_locked_symlink_passes` | 1 | control: exit `0` with `tests_executed == 2` |
| `test_lock_tests_cannot_move_the_base_past_a_target_edit` | 1 | planted: `scope_widening_blocked`, target in `details.changed_locked_files`, scope byte-identical |

## RED evidence

Run in a scratch copy of `12e40f4` (`tests/acceptance/phase13/`), Python 3.14.4 (`.venv`) and 3.11.18 (`/var/tmp/lcb-glm-py311`), identical outcome on both: **12 collected, 8 failed, 4 passed**; `ruff check` clean.

- Failing (missing behaviour, not test bugs): both `test_ci_refuses_an_edit_to_the_target_of_a_locked_symlink` cases, both `test_ci_follows_a_chain_of_locked_links` cases and `test_ci_refuses_an_edit_under_a_locked_directory_link` fail on `rc == 3` because CI returns exit `0` with `ok: true, violations: []`; both `test_local_guard_refuses_...` cases fail because `guard --mode cli` returns exit `0`, `violations: []` after a one-test `verify`; `test_lock_tests_cannot_move_the_base_past_a_target_edit` fails because `scope lock-tests` returns `ok: true` and moves `locked_tests_base_ref`.
- Passing today (the controls): clean CI change (`tests_executed == 2`), retargeted link, unlocked sibling, honest local change.
- Not runnable here: GREEN on an implementation (none exists yet; the implementing unit must show it, with a planted-failure run per CLAUDE.md).

## Known limits

- A link whose chain leaves the repository or dangles cannot have its content locked; owner decision 1 picks between a refusal and today's behaviour.
- The run check still enumerates a symlinked file's tests from the run (TD-16 dynamic ids and the ordinary-item inventory), not from the target's base blob: a conftest that silently drops one test is already caught that way (measured), so listing statically from the target is left out to keep `tests/unit/test_ci_policy.py` untouched.
- An unborn scope base (`base_ref: HEAD` before the first commit) has no tree to resolve links in, so locally the closure is empty until the scope is re-triaged with a commit.
- A hard link to a locked file is not a symlink and is not covered (FOLLOWUPS P0.U8 hard-link line).
- A target that is also a non-test source file (a link into `src/`) becomes locked for the whole scope; that is the literal meaning of locking the link, and the remedy is a narrower lock.

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. Unresolved locked links (dangling, outside the repository, loop, more than 40 links, submodule): (a) fail closed with the new violation `locked_test_link_unresolved` (exit `3`, `path` = the link, `details.reason` in `dangling | outside_repo | loop | too_many_links | submodule`), in CI; local `guard` reports the same code only in `cli` and the stop-hook modes, never in the pretool path. Not exercised by the acceptance file.
2. Pretool hooks: (b) not in this unit; `hook-*-pretool` does not deny writes to closure paths (stop hook, `pre-commit`, `pre-push` and CI report them); one FOLLOWUPS line records it.
3. Directory targets: (a) a locked link to a directory locks every path below the target.
