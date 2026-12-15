# P13.U16 — The pretool hooks deny writes to locked-link closure paths

Status: draft for the owner's review and freeze (2026-12-15). Spec section staged as
`docs/drafts/phase13-u16/phase-13-pretool-closure-denial.md` (becomes `docs/specs/phase-13-pretool-closure-denial.md`); acceptance
file staged as `docs/drafts/phase13-u16/acceptance/test_u16_pretool_closure_denial.py` (becomes
`tests/acceptance/phase13/test_u16_pretool_closure_denial.py`); freeze script
`docs/drafts/phase13-u16/freeze-p13-pretool-closure-denial.sh`.
Repository line references are to `8f3a687` (origin/main).

**Closes.** `docs/FOLLOWUPS.md` line 330 (2026-12-14 P13.U7): "the pretool hooks do not deny writes to paths reached through a locked symlink
(the link closure); the stop hook, `pre-commit`, `pre-push` and CI report them as `locked_test_modified` with `via`. Left out of P13.U7 by owner
decision 2; denying closure writes in `hook-*-pretool` needs the closure read from the locked base per call."

**Dependencies.** After the P13.U7 freeze (the unit amends P13.U7's frozen section in `docs/specs/phase-13-debt.md` — its "Not in this unit" item
and owner decision 2 in `docs/drafts/phase13-debt/unit-u7.md`, which chose "(b) not in this unit" and so *deferred* the pretool denial to a later
unit rather than rejecting it) and after the P13.U4 amendment freeze (`docs/drafts/phase13-debt/freeze-p13-u4-amendment.sh` pins the whole-file
blob of `docs/specs/phase-13-debt.md`, so any later edit of that file — this unit's amendment included — must come after it). Independent of
P13.U15 (disjoint files: this unit touches `scripts/lib/guard.py`, P13.U15 touches `scripts/lib/shell_guard.py` and `scripts/lib/triage.py`); the
U15 and U16 freeze scripts amend different sections of `docs/specs/phase-13-debt.md` (P13.U9's and P13.U7's) by old-text-occurs-exactly-once
replacements, so they can run in either order. Also independent of the P13.U12 shell-words freeze (that draft does not touch
`_check_proposed_write` or the pretool handlers' write paths).

## Problem (measured on `8f3a687`)

P13.U7 made every mode that runs `_evaluate_guard` (`cli`, `pre-commit`, `pre-push`, the stop hooks, `ci` with a scope) report a changed path in
the locked link closure as `locked_test_modified` with `via` (guard.py:1038, `link_closure_violations`). The pretool path does not:
`_check_proposed_write` (guard.py:1248) checks the policy's protected paths, the scope's direct `locked_test_paths` match (guard.py:1333-1339),
`allowed_paths` (guard.py:1352) and the nontest cap — never the closure. So an agent can rewrite or delete the target of a locked symlink through
any write tool, and the denial arrives only at the stop hook, after the edit is on disk.

Measured (scratch repo, `tests/test_locked.py -> ../suite/cases.py` committed, `triage --targets src/app.py --allowed-paths src/** suite/** --locked-tests
tests/test_locked.py`, then `guard --mode hook-zcode-pretool` as a subprocess):

| Tool call | Today (`8f3a687`) |
|---|---|
| `Write suite/cases.py` | **allow** |
| `Edit suite/cases.py` | **allow** |
| `Bash rm suite/cases.py` | **allow** |
| `Bash mv src/app.py suite/cases.py` (a rename into a closure path) | **allow** |
| `Write tests/test_locked.py` (the link's own path) | **allow** — `_resolve_hook_target_rel` resolves through the link to `suite/cases.py`, so the direct `locked_test_paths` match never sees the link's own text (the stop hook still reports the link path after the fact: `_collect_working_changes` lists it unresolved) |
| `guard --mode cli` after editing `suite/cases.py` | `locked_test_modified`, `path: suite/cases.py`, `via: tests/test_locked.py` (the stop-hook side already works) |

Every pretool mode has the same gap because they all route writes through `_check_proposed_write` (the write tools of `_handle_hook_pretool`
guard.py:1577, `_handle_hook_zcode_pretool` guard.py:1712, `_handle_hook_opencode_pretool` guard.py:1930/1946; the patch and multiedit target
checks; and every write target `_check_run_command` hands it from a shell tool — `rm`, `mv` and redirects included).

## Contract

The normative text is the staged spec section (`phase-13-pretool-closure-denial.md`, P13.U16). In short:

1. **The denial.** A write, rename or removal whose target is in the link closure of the active scope is denied by every pretool mode and by the
   shell guard's write checks, exactly as a direct `locked_test_paths` match is denied today. The closure is `scope_rules.locked_link_closure`
   (P13.U7, unchanged) computed from the locked base `B` — the scope's `locked_tests_base_ref`, else its `base_ref`, resolved exactly as
   `link_closure_violations` resolves it (guard.py:833-841: `resolve_audit_base`, a range keeps its antecedent, an unresolvable scope base falls
   back to the caller's audit base, an unborn base has no tree and an empty closure) — and read from `B`'s tree only, never the working tree, so
   the change under review cannot shrink it.
2. **Where it sits.** The check runs in `_check_proposed_write`, after the direct `locked_test_paths` match (guard.py:1333-1339) and before the
   `allowed_paths` check (guard.py:1352): a path that matches `locked_test_paths` directly keeps today's denial and reason byte for byte; a path
   reached only through the link gets the closure denial. Because every pretool write path routes through `_check_proposed_write`, one insertion
   covers the write tools, the patch and multiedit targets, and the shell targets (`rm`, `mv`, redirects) alike.
3. **The reason.** *Recommended (owner decision 2):* the existing "Blocked modification to locked test path: '<rel>'" text and `Next:` hint,
   extended to name the link: "Blocked modification to locked test path: '<rel>' (reached through the locked symlink '<link>')" — so the denial
   reads exactly like the direct one plus the `via` information, and no new reason code or schema change is needed. The alternative — the stop
   hook's message shape ("Locked characterization/repro test modified through the locked symlink '<link>': '<rel>'") — is listed in owner decision 2.
4. **The cost bound.** At most one closure computation per hook call. The pretool handler computes the closure once (from `B`, with
   `scope.locked_test_paths`) and passes it down with the scope (one keyword on `_check_proposed_write`, threaded through `_check_run_command`
   exactly as `check_write` is today), or caches it for the call; a scope with no locked patterns skips the computation entirely (the same early
   return `link_closure_violations` makes at scope_rules.py:833-835). No cache is written to disk (owner decision 3): the closure is computed per
   invocation from `B`'s tree — one `git ls-tree -r -z B` plus one batched `git cat-file` per hook call, the same reads the stop hook already
   makes when it evaluates the same scope.
5. **Unresolved locked links stay out.** A locked link whose chain cannot be resolved (dangling, outside the repository, a loop, more than 40
   links, a submodule) contributes no closure paths and is never reported by the pretool path (P13.U7 owner decision 1, unchanged:
   `UNRESOLVED_LINK_MODES` at scope_rules.py:768 lists no pretool mode). The stop hook and CI keep reporting `locked_test_link_unresolved` there.
6. **Byte-identical for repositories with no locked symlinks.** A scope with no `locked_test_paths`, or whose locked base holds no symlink
   matching them, computes an empty closure: every allow and every deny, with its exact reason text, is byte-identical. A scope whose locked
   patterns match only regular files keeps today's decisions too.
7. **Line budget.** `scripts/lib/guard.py` is 2415 lines against the frozen cap of 2433 (pinned by
   `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py:433` and `tests/acceptance/phase11/test_u4_host_conformance_and_pack.py:328`):
   18 lines of headroom. The check itself is about six; the plumbing (computing the closure once per call and threading it) may not fit. If it
   does not, the plumbing moves to another module — `scripts/lib/scope_rules.py`, next to `locked_link_closure` (a `pretool_closure(root, scope,
   fallback_sha)` helper), or a new one — and `guard.py` only calls it. Stated in May touch so the implementing session cannot grow the file
   past the cap.

## Compatibility

- **By construction:** every pretool decision for a repository with no locked symlink; every pretool decision for a scope with no locked
  patterns; the stop hook, `pre-commit`, `pre-push` and CI results (their closure reporting is already frozen and `_evaluate_guard` is not
  touched); `locked_test_link_unresolved` reporting (never in the pretool path, before and after); the direct `locked_test_paths` denial and its
  reason text; the `allowed_paths` and nontest-cap denials and their order.
- **The only behaviour that changes** is the pretool decision for a write/rename/removal whose target is a closure path: today allowed (measured
  above), after P13.U16 denied. That is the intended narrowing; the stop hook already reports the same edit after the fact, so no frozen
  end-to-end result changes — only the timing of the denial.
- **Frozen acceptance files:** `tests/acceptance/phase13/test_u7_locked_symlink_target.py` drives CI (`guard --mode ci`) and the local `guard`,
  never a pretool mode, so no assertion changes. No other frozen acceptance file writes to a closure path through a pretool mode.
- **Unit tests whose pinned behaviour changes:** none flips. `tests/unit/test_locked_link_closure.py:236`
  (`test_pretool_never_reports_locked_test_link_unresolved`) builds a *dangling* locked link and pretool-writes `src/app.py` (allowed, in scope)
  and `suite/missing.py` (allowed: the dangling link contributes no closure paths), so both decisions are unchanged under the unresolved-links
  rule; the test's assertion (`"locked_test_link_unresolved" not in ...`, decision in `allow|continue|deny`) still holds. The implementing session
  adds the resolved-link denial case beside it. CLAUDE.md's rule ("existing tests may change only where the unit's contract changes the behavior
  they pin") is met: no existing test pins an allowed pretool write to a *resolved* closure path.
- **Frozen spec sentences amended** (the freeze script applies them, each old text exactly once at `8f3a687`):
  1. `docs/specs/phase-13-debt.md` P13.U7, the "Not in this unit" item:
     "- **Not in this unit.** The pretool hooks do not deny writes to closure paths
     (the stop hook, `pre-commit`, `pre-push` and CI report them); one
     `docs/FOLLOWUPS.md` line records it."
     becomes
     "- **Not in this unit.** ~~The pretool hooks do not deny writes to closure
     paths (the stop hook, `pre-commit`, `pre-push` and CI report them); one
     `docs/FOLLOWUPS.md` line records it.~~ (P13.U7 owner decision 2 deferred
     this, it did not reject it; P13.U16 closes it: the pretool hooks and the
     shell guard's write checks deny a write, rename or removal whose target
     is in the closure read from the locked base per call, at most one closure
     computation per hook call, with the unresolved links still out of the
     pretool path.)"
  No other frozen sentence changes: P13.U7's closure definition, its CI and local-guard reporting, its `scope lock-tests` rule and its
  compatibility clause stay as frozen; P13.U9's section is untouched (P13.U15 amends it, independently).

## May touch

`scripts/lib/guard.py` (`_check_proposed_write` and the pretool handlers' closure plumbing; the file stays `<= 2433` lines, or the plumbing lives
in another module and `guard.py` only calls it), `scripts/lib/scope_rules.py` (a `pretool_closure`-style helper next to `locked_link_closure`, if
the plumbing moves; `locked_link_closure` and `link_closure_violations` themselves unchanged), `scripts/lib/shell_guard.py` (only receiving the
precomputed closure, if at all: `_check_run_command` and the `WriteCheck` protocol may grow one keyword), `tests/unit/test_locked_link_closure.py`
(new cases beside the pretool test at ~236), `docs/FOLLOWUPS.md` (resolve line 330), `docs/PROGRESS.md`. Not touched:
`scope_rules.locked_link_closure`, `link_closure_violations`, `_evaluate_guard`, `scripts/lib/ci_guard.py`, the schemas,
`docs/specs/phase-13-debt.md` (amended only by the freeze script).

## Acceptance

`tests/acceptance/phase13/test_u16_pretool_closure_denial.py`, 9 items, all through the public `lcb.py` CLI as subprocesses on synthetic repos
built with `p13_helpers`, whose locked `tests/test_locked.py` is a committed symlink to `../suite/cases.py` (the P13.U7 fixture shape):

| Test | Kind | Checks |
|---|---|---|
| `test_pretool_denies_a_write_to_a_closure_path` | RED | `Write suite/cases.py` via `hook-zcode-pretool`: deny, reason names the locked test path and the link |
| `test_pretool_denies_an_edit_and_a_removal_of_a_closure_path` | RED | `Edit` and `Bash rm suite/cases.py`: both deny with the closure reason |
| `test_pretool_denies_a_rename_into_a_closure_path` | RED | `Bash mv src/app.py suite/cases.py`: deny (the rename's destination is a closure path) |
| `test_every_pretool_mode_denies_a_closure_write` | RED | the same write through `hook-pretool` and `hook-claude-pretool`: deny (the zcode mode is covered above) |
| `test_a_write_to_a_regular_locked_file_keeps_today_s_denial` | control | a scope whose locked path is a regular file: `Write tests/test_locked.py` denies with today's direct-match reason (no link named) |
| `test_an_unlocked_sibling_stays_writable` | control | `Write suite/helpers.py`: allow (no over-locking) |
| `test_a_repo_with_no_locked_symlinks_keeps_byte_identical_decisions` | control | the same repo shape with the link a regular file and `--locked-tests tests/test_locked.py`: `Write suite/cases.py` allowed exactly as today (the closure is empty) |
| `test_a_scope_with_no_locked_patterns_skips_the_closure` | control | triage without `--locked-tests`: `Write suite/cases.py` allowed (in `allowed_paths`), no closure computation |
| `test_the_stop_hook_still_reports_the_closure_edit` | control | after a working-tree edit to `suite/cases.py`, `guard --mode cli` reports `locked_test_modified` with `via` (P13.U7 unchanged) |

## Evidence (RED on `8f3a687`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not committed),
`TMPDIR=/var/tmp/lcb-glm-tmp/d2 HOME=/var/tmp/lcb-glm-tmp/d2 .venv/bin/python3 -m pytest -q -p no:cacheprovider
tests/acceptance/phase13/test_u16_pretool_closure_denial.py` (CPython 3.14):

- **`4 failed, 5 passed in 5.88s`.** The 4 failures are exactly the planted items above; every one fails on its first assertion with
  `AssertionError: assert 'allow' == 'deny'` — today's pretool hooks allow the closure write (the plain `hook-pretool` mode's failure reads
  `AssertionError: ('hook-pretool', '') assert 'allow' == 'deny'`: its allow payload is `{"decision": "allow"}`). The 5 passes are the
  controls (the regular locked file's direct denial, the unlocked sibling, the no-symlink repo, the no-locked-patterns scope, the stop-hook
  `via` report).
- The same run under `--junitxml` confirms no error and no other failure kind.
- Python 3.11 was not run for this draft (the changes are stdlib git reads; the owner's freeze gate runs the suite on both).

## Known limits

- **The denial is still per-tool-call.** A write the guard cannot see (a tool whose target extraction misses it, a script the shell guard cannot
  parse) still reaches the stop hook, which reports it after the fact — P13.U7's reporting stays the backstop.
- **An unresolved locked link contributes no closure paths** (P13.U7 owner decision 1): a dangling or looping locked link's target is not denied
  by the pretool path; the stop hook and CI report `locked_test_link_unresolved` there.
- **A write to the locked link's own path still resolves through the link** (`_resolve_hook_target_rel` → `realpath_in_repo`), so the direct
  `locked_test_paths` match never sees the link's own text in the pretool path; after P13.U16 such a write is denied by the closure check (the
  link's target is a closure path), but a *removal* of the link (`rm tests/test_locked.py`) names a path whose resolution is the target — the
  closure check covers it too, while the direct-match wording does not describe it. The stop hook reports the link's own path unresolved
  (`_collect_working_changes` lists it from git), so the after-the-fact backstop is unchanged.
- **The closure is read from the locked base `B` only**, so a symlink *created after* `B` (an unlocked link planted later) is not in the closure;
  the direct `locked_test_paths` match and the stop hook's working-tree diff still see the paths it names.
- **One closure computation per hook call** costs one `git ls-tree` and one batched `git cat-file` on every pretool call under a scope with locked
  patterns — the same reads the stop hook makes once per stop. No disk cache is written (owner decision 3), so a stale cache can never widen the
  denial set.

## Owner decisions

1. **Where the check sits.** *Recommended: in `_check_proposed_write`, after the direct locked match and before `allowed_paths`* (the contract
   above): one insertion covers every pretool write path (write tools, patch and multiedit targets, shell targets), and the ordering keeps the
   direct match's reason byte-identical. The alternative — checking in each handler before `_check_proposed_write` — duplicates the check across
   five handlers and misses the shell path.
2. **The reason text.** *Recommended: the existing direct-match text extended with the link*: "Blocked modification to locked test path: '<rel>'
   (reached through the locked symlink '<link>')" with the existing `Next:` hint — parallel to how the stop hook's violation adds `via` to the
   same code, and no new reason code or schema change. Alternatives: the stop hook's message shape verbatim, or a new reason code
   (`locked_test_closure_write`), which would need a schema change and a new denial family for one text difference.
3. **The cache.** *Recommended: no disk cache — compute per invocation from `B`'s tree*, bounded at one `git ls-tree` plus one batched
   `git cat-file` per hook call (the same reads the stop hook already makes). The alternative — a cache keyed by `B`'s sha under the gitignored
   state dir (`.lcb/`) — saves the two git reads per call but adds a writable cache inside the repository the agent could plant or race, and a
   stale entry after a base move would have to be invalidated by exactly the sha key that makes it redundant.
4. **The `guard.py` budget.** *Recommended: keep the file `<= 2433` lines, moving the plumbing to `scope_rules.py` (or a new module) if it does
   not fit in the 18 lines of headroom* — the cap is pinned by two frozen acceptance assertions and the P13.U4 amendment discussion already
   treats it as shared. The alternative — raising the cap — is a spec change touching two frozen acceptance files and is not worth it for one
   helper.
