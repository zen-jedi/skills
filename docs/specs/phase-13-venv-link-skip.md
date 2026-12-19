# Phase 13 venv link skip — the venv-skip test runs on the repository path where the walk meets the directory

Status: **frozen** (2026-12-19). One debt unit, `P13.U14`, that closes
`docs/FOLLOWUPS.md` line 325 (line numbers as of `0c8b1f3`). It is numbered in
Phase 13 because the Stop hook and CI run only `P<n>.U<k>` units; it is not F11
work. The rules of `docs/specs/phase-13.md` and `CLAUDE.md` apply unchanged: one
unit per session; the unit is done when its acceptance file passes and the Stop
hook is clean; then one commit `feat(p13.u14): ...` that ticks its line in
`docs/PROGRESS.md` under `## Phase 13 venv link skip (docs/specs/phase-13-venv-link-skip.md)`.
It depends on the P13.U10 freeze (it amends that unit's frozen section in
`docs/specs/phase-13-debt.md`) and on the P13.U4 amendment freeze (that freeze
pins the whole-file blob of `docs/specs/phase-13-debt.md`, so this unit's
amendment of the same file must come after it); it is independent of P13.U13
and of the P13.U12 shell-words freeze, and its freeze may run before or after
the P13.U13 freeze (each amends a different section of
`docs/specs/phase-13-debt.md` by an old-text-occurs-exactly-once replacement).

The section below is normative. The full draft (problem with measurements, RED
evidence, known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u14/unit-u14.md`. The draft is background, not frozen:
where the draft and this file differ, this file decides, and the implementing
session never edits the draft. The frozen spec sentences this unit changes are
amended by the freeze commit and carry the unit id.

## Units

### P13.U14 — The venv-skip test runs on the repository path where the walk meets the directory

**Closes.** `docs/FOLLOWUPS.md` line 325 (P13.U10 review): since debt-w3 the
sourceless-bytecode walk follows directory symlinks, while the P13.U10 spec
says symlinks are never descended into and stops following a link whose target
holds a `pyvenv.cfg`; a link `src/pkg -> ../.venv/hidden` (ignored `.venv`,
planted `pyvenv.cfg` and `__init__.pyc`) is therefore not reported, and the
spec's "never asks git about ignored files" clashes with debt-w3's
`_ignored(root, unreadable)` call; both need a spec decision.

**Contract.** `ci_guard._sourceless_bytecode` (the sourceless-bytecode walk, run
by `verify` and CI) keeps debt-w3's protection and P13.U10's intent, and the
frozen P13.U10 text is amended to match the code it already runs:

- **The skip test runs on the repository path.** A directory `D` the walk meets
  at repository path `P` is skipped only when the P13.U10 four-condition test
  (`git_ops._venv_skippable`) holds **for `P`**, never for a path the walk
  reached only by resolving a symlink. A non-ignored in-tree link `src/pkg ->
  ../.venv/hidden` whose target is an ignored virtualenv (planted `pyvenv.cfg`
  and `__init__.pyc`) is therefore walked and its `.pyc` reported as
  `sourceless_bytecode` (verify exit `3` with `details.paths`, nothing runs; CI
  one violation per path), while an ignored virtualenv met by its own repository
  path is skipped exactly as today.
- **Unchanged.** The walk still follows in-tree directory symlinks
  (`followlinks=True`), still never walks a link that resolves outside the
  repository root (the link itself is reported, as debt-w3 introduced), still
  keeps the visited-realpath set against loops and double visits, and still
  calls `git_ops._ignored(root, unreadable)` for unreadable directories (the
  fail-closed unreadable-directory rule debt-w3 added). The out-of-tree
  virtualenv exemption stays: a link resolving outside the repository whose
  target holds a `pyvenv.cfg` is neither walked nor reported, whatever the
  target holds. The special-file walk `git_ops.unstorable_in_tree` still never
  follows links. No new reason code, no schema change; when nothing is refused,
  `verify`'s receipt and JSON and CI's result are byte-identical to today's.
- **Line budget.** `scripts/lib/ci_guard.py` is under the pending P13.U4
  amendment's cap (`<= 1030` lines, now 1015): this unit's changes in
  `ci_guard.py` must keep the file net `<= 0` lines, or the code moves to
  another module (`scripts/lib/git_ops.py` or a new one) — stated here so the
  implementing session cannot grow the file past the cap.

**Compatibility.** Byte-identical: every walk that refuses nothing, every
ignored virtualenv met by its own repository path, every link that leaves the
repository, every special-file walk decision. No frozen test is expected to
change; the only behaviour that changes is the link-to-ignored-venv case of
FOLLOWUPS line 325, which today hides the `.pyc`. Amends `docs/specs/phase-13-debt.md`
P13.U10 (the "never asks git about ignored files" and "Symlinks are never
descended into" sentences). Two existing unit tests pin the old skip and
change: `tests/unit/test_debt_w3.py:78`
(`test_a_pyc_through_a_venv_symlink_is_still_skipped`: the link to the
ignored `realvenv/` is itself not ignored, so it is walked; after the unit it
asserts `["link/lib/vendored.pyc"]`, not `[]`) and
`tests/unit/test_fresh_bytecode.py:295`
(`test_a_pyc_in_a_non_ignored_venv_reached_through_a_symlink_is_found_in_the_real_directory`:
the link is walked too; after the unit it asserts
`["link/lib/vendored.pyc", "realvenv/lib/vendored.pyc"]`, both paths, as
`tests/unit/test_debt_w3.py:59` already pins for an ordinary linked
directory, and its docstring drops "the link to it is not walked"). Every
other unit test is unchanged; `tests/unit/test_fresh_bytecode.py` also gains
new cases.

**May touch.** `scripts/lib/ci_guard.py` (only `_sourceless_bytecode` and its
import line; net `<= 0` lines in that file, or the moved code lives in
`scripts/lib/git_ops.py` or a new module), `scripts/lib/git_ops.py` (a shared
skip helper, if the code moves), `scripts/lib/README.md` (the
sourceless-bytecode sentence, word-neutral within its frozen pin),
`tests/unit/test_fresh_bytecode.py` (new cases, plus the one case at line
295 named above), `tests/unit/test_debt_w3.py` (only the case at line 78
named above), `docs/FOLLOWUPS.md`
(resolve line 325), `docs/PROGRESS.md`. Not touched: `guard.py`,
`git_ops.unstorable_in_tree`, `compute_tree_hash`, the schemas, `.gitignore`
handling anywhere else.

**Acceptance.** `tests/acceptance/phase13/test_u14_venv_link_skip.py` (8 tests).

Full detail: `docs/drafts/phase13-u14/unit-u14.md`.
