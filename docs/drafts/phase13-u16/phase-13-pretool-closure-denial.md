# Phase 13 pretool closure denial — the pretool hooks deny writes to locked-link closure paths

Status: **frozen** (2026-12-15). One debt unit, `P13.U16`, that closes
`docs/FOLLOWUPS.md` line 330 (line numbers as of `8f3a687`). It is numbered
in Phase 13 because the Stop hook and CI run only `P<n>.U<k>` units; it is
not F11 work. The rules of `docs/specs/phase-13.md` and `CLAUDE.md` apply
unchanged: one unit per session; the unit is done when its acceptance file
passes and the Stop hook is clean; then one commit
`feat(p13.u16): ...` that ticks its line in `docs/PROGRESS.md` under
`## Phase 13 pretool closure denial (docs/specs/phase-13-pretool-closure-denial.md)`.
It amends P13.U7's frozen section in `docs/specs/phase-13-debt.md` (the "Not
in this unit" item that deferred the pretool denial — P13.U7 owner decision 2
chose "(b) not in this unit", which deferred the denial to a later unit
rather than rejecting it), so it depends on the P13.U7 freeze and on the
P13.U4 amendment freeze (that freeze pins the whole-file blob of
`docs/specs/phase-13-debt.md`, so this unit's amendment of the same file must
come after it). It is independent of P13.U15 (disjoint files: P13.U16
touches `scripts/lib/guard.py`, P13.U15 touches `scripts/lib/shell_guard.py`
and `scripts/lib/triage.py`), and its freeze may run before or after the
P13.U15 freeze (each amends a different section of
`docs/specs/phase-13-debt.md` by an old-text-occurs-exactly-once
replacement).

The section below is normative. The full draft (problem with measurements, RED
evidence, known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u16/unit-u16.md`. The draft is background, not frozen:
where the draft and this file differ, this file decides, and the implementing
session never edits the draft. The frozen spec sentences this unit changes are
amended by the freeze commit and carry the unit id.

## Units

### P13.U16 — The pretool hooks deny writes to locked-link closure paths

**Closes.** `docs/FOLLOWUPS.md` line 330 (2026-12-14 P13.U7): the pretool
hooks do not deny writes to paths reached through a locked symlink (the link
closure); the stop hook, `pre-commit`, `pre-push` and CI report them as
`locked_test_modified` with `via`. Left out of P13.U7 by owner decision 2;
denying closure writes in `hook-*-pretool` needs the closure read from the
locked base per call.

**Contract.**

- **The denial.** `hook-*-pretool` (every pretool mode: `hook-pretool`,
  `hook-claude-pretool`, `hook-codex-pretool`, `hook-zcode-pretool`,
  `hook-opencode-pretool`, `hook-gemini-pretool`) and the shell guard's write
  checks deny a write, rename or removal whose target is in the link closure
  of the active scope, exactly as they deny a write to a path that matches
  `locked_test_paths` today: the same "Blocked modification to locked test
  path: '<rel>'" reason text and `Next:` hint, extended to name the link
  ("... reached through the locked symlink '<link>'"), or the same reason
  code the stop hook's closure violation uses (owner decision 2). The
  closure is the one `scope_rules.locked_link_closure` computes (P13.U7,
  unchanged): read from the locked base `B` (the scope's
  `locked_tests_base_ref`, else its `base_ref`, resolved exactly as
  `link_closure_violations` resolves it) and its tree only, never from the
  working tree, so the change under review cannot shrink it.
- **Where it sits.** The check runs in `guard._check_proposed_write` (the
  one function every pretool write path routes through: the write tools of
  `_handle_hook_pretool`, `_handle_hook_zcode_pretool` and
  `_handle_hook_opencode_pretool`, the patch and multiedit target checks,
  and every write target `_check_run_command` hands it from a shell tool),
  after the direct `locked_test_paths` match and before the
  `allowed_paths` check, so a path that matches `locked_test_paths` directly
  keeps today's denial and reason. `_evaluate_guard`'s closure reporting
  (the stop hook, `pre-commit`, `pre-push`, CI) is unchanged: it already
  reports `locked_test_modified` with `via`.
- **The cost bound.** At most one closure computation per hook call: the
  pretool handler computes the closure once (from `B`, with
  `scope.locked_test_paths`) and passes it down with the scope, or caches it
  for the call; a repository with no locked test patterns skips the
  computation entirely (the same early return `link_closure_violations`
  makes). No cache is written to disk (owner decision 3): the closure is
  computed per invocation from `B`'s tree, which costs one `git ls-tree` and
  one batched `git cat-file` per hook call, the same reads the stop hook
  already makes.
- **Unresolved locked links stay out.** A locked link whose chain cannot be
  resolved (dangling, outside the repository, a loop, more than 40 links, a
  submodule) is **not** reported by the pretool path (P13.U7 owner decision
  1, unchanged): the pretool hooks deny direct writes only, and an
  unresolved link contributes no closure paths. The stop hook and CI keep
  reporting `locked_test_link_unresolved` there.
- **Byte-identical for repositories with no locked symlinks.** A scope with
  no `locked_test_paths`, or whose locked base `B` holds no symlink matching
  them, computes an empty closure and changes no decision: every allow and
  every deny, with its exact reason text, is byte-identical. A scope whose
  locked patterns match only regular files keeps today's decisions too (the
  closure holds no paths).
- **Line budget.** `scripts/lib/guard.py` is 2415 lines against the frozen
  cap of 2433 (`tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py:433`
  and `test_u4_host_conformance_and_pack.py:328`): the check and the
  plumbing must keep the file **`<= 2433`** lines, or the closure plumbing
  moves to another module (`scripts/lib/scope_rules.py`, next to
  `locked_link_closure`, or a new one) and `guard.py` only calls it — stated
  in May touch so the implementing session cannot grow the file past the
  cap.

**Compatibility.** Byte-identical: every pretool decision for a repository
with no locked symlink (the closure is empty and no reason text changes);
every pretool decision for a scope with no locked patterns; the stop hook,
`pre-commit`, `pre-push` and CI results (their closure reporting is already
frozen); `locked_test_link_unresolved` reporting (never in the pretool
path). Intended narrowing, measured on `8f3a687` and planted in the
acceptance file: a pretool write, rename or removal whose target is a
closure path is now denied (today allowed, and the stop hook reports it
after the fact). Existing unit tests whose pinned behaviour changes, named
with file:line in the draft: `tests/unit/test_locked_link_closure.py:236`
(`test_pretool_never_reports_locked_test_link_unresolved` — its pretool runs
target `src/app.py` and `suite/missing.py` with a *dangling* locked link, so
they stay allowed under the unresolved-links rule; the test itself is
unchanged, and the draft plants the resolved-link denial beside it). No
frozen acceptance assertion changes
(`tests/acceptance/phase13/test_u7_locked_symlink_target.py` drives CI and
the local `guard`, never a pretool mode). Amends `docs/specs/phase-13-debt.md`
P13.U7 (the "Not in this unit" item).

**May touch.** `scripts/lib/guard.py` (`_check_proposed_write` and the
pretool handlers' closure plumbing; `<= 2433` lines, or the plumbing lives
in another module), `scripts/lib/scope_rules.py` (a helper that computes the
closure for a scope, if the plumbing moves; `locked_link_closure` itself
unchanged), `scripts/lib/shell_guard.py` (only what it needs to receive the
precomputed closure, if at all; the `_check_run_command` signature is
allowed to grow one keyword), `tests/unit/test_locked_link_closure.py` (new
cases beside the pretool test at ~236), `docs/FOLLOWUPS.md` (resolve line
330), `docs/PROGRESS.md`. Not touched:
`scope_rules.locked_link_closure`, `link_closure_violations`,
`_evaluate_guard`, `scripts/lib/ci_guard.py`, the schemas,
`docs/specs/phase-13-debt.md` (amended only by the freeze script).

**Acceptance.** `tests/acceptance/phase13/test_u16_pretool_closure_denial.py` (9 tests).

Full detail: `docs/drafts/phase13-u16/unit-u16.md`.
