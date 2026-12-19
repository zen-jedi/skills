# Phase 13 probe crash-hook environment — the interpreter probe runs without the crash-hook variables

Status: **frozen** (2026-12-19). One debt unit, `P13.U17`, that closes `docs/FOLLOWUPS.md` lines ~332
and ~338 (line numbers as of `f305711`). It is numbered in Phase 13 because the Stop hook and CI
run only `P<n>.U<k>` units; it is not F11 work. The rules of `docs/specs/phase-13.md` and
`CLAUDE.md` apply unchanged: one unit per session; the unit is done when its acceptance file passes
and the Stop hook is clean; then one commit `feat(p13.u17): ...` that ticks its line in
`docs/PROGRESS.md` under `## Phase 13 probe crash-hook environment
(docs/specs/phase-13-probe-crash-hook-env.md)`. It amends P13.U5's frozen section in
`docs/specs/phase-13-debt.md` (the probe-environment sentence and the module line cap) and P7.U4's
frozen section in `docs/specs/phase-7.md` (the sourceless-bytecode sentence), so it depends on the
P13.U5 freeze and on the P13.U4 amendment freeze (that freeze pins the whole-file blob of
`docs/specs/phase-13-debt.md`, so this unit's amendment of the same file must come after it). It is
independent of P13.U16, P13.U18 and the P13.U12 shell-words freeze; it composes with the P13.U13
freeze in either order (each amends a different sentence of P13.U5's section; the cap edit accepts
the pre- or post-U13 spelling, and U13's freeze script carries the mirror edit for this unit's
already-amended text).

The section below is normative. The full draft (problem with measurements, RED evidence, known
limits, the open questions and the owner's answers) is `docs/drafts/phase13-u17/unit-u17.md`. The
draft is background, not frozen: where the draft and this file differ, this file decides, and the
implementing session never edits the draft. The frozen spec sentences this unit changes are amended
by the freeze commit and carry the unit id.

## Units

### P13.U17 — The interpreter probe runs without the crash-hook variables; the sourceless-bytecode sentence is reworded

**Closes.** `docs/FOLLOWUPS.md` line ~338 (2026-12-15 debt-w11): `interpreter_check._check_probe`
starts the probed `python3` with the caller's environment, so `LCB_CRASH_AT`/`LCB_TEST_HOOKS` reach
it; the frozen P13.U5 text says the probe runs with the caller's environment, so dropping the two
variables there needs a spec amendment first. And line ~332 (2026-12-15 debt-w9):
`docs/specs/phase-7.md:203` says `ci_guard._sourceless_bytecode` returns each path as
`git_ops._display_path` shows it; since debt-w9 it returns raw names and both reports render them
with `_display_path`, so every observable output that sentence leads to is unchanged.

**Contract.**

- **The probe environment.** `interpreter_check._check_probe` starts the probed interpreter with
  `env=without_crash_hook(dict(os.environ))` — the caller's environment minus
  `git_ops.CRASH_HOOK_ENV` (`LCB_CRASH_AT`, `LCB_TEST_HOOKS`), through `git_ops.without_crash_hook`,
  the same helper every other non-lcb child-starting site named in the `CRASH_HOOK_ENV` comment
  uses. Nothing else about the probe changes: the argv (`<python3> -S -c <fixed code>`), the 10 s
  timeout and the working directory `/` stay as frozen; every other variable, `PYTHONPATH`
  included, still reaches the child, so the prefixes, site dirs and `.pth` lines the probe reports
  are read under exactly the environment the check reasoned about. The comment above
  `git_ops.CRASH_HOOK_ENV` moves the probe from the "caller's environment" route to the
  `without_crash_hook` route (a comment-only change in `git_ops.py`; no code there changes).
- **The line cap.** `scripts/lib/interpreter_check.py` stays **`<= 145`** lines for this unit alone
  (139 on `f305711`; the measured change is 3 lines: the package-relative import of
  `without_crash_hook` and the `env=` argument), **`<= 150`** if P13.U13 lands too (its ~6 lines and
  this unit's 3 give 148; the amended May touch sentence carries both spellings, and the acceptance
  file's cap test pins the combined 150 so it holds in either freeze order).
- **The sourceless-bytecode sentence** of `docs/specs/phase-7.md` P7.U4 is reworded to describe the
  observable output only, with no change to it: `ci_guard._sourceless_bytecode` returns each
  repo-relative path as it is, and both reports (`sourceless_error` for `verify`,
  `sourceless_violations` for CI) render each path through `git_ops._display_path`. Wording only:
  the existing frozen acceptance tests
  (`tests/acceptance/phase7/test_u4_invalid_unicode.py`, the three sourceless-bytecode tests) are
  the evidence, so this unit adds no acceptance test for it. The `sourceless_error` display-name
  deduplication noted on the same FOLLOWUPS line is unchanged (owner decision 3).

**Compatibility.** Byte-identical: every refusal source and its order, the probe's argv, timeout
and working directory, the refusal message and `Next:` hint, the accepted profile and
`excludedCommands`, every `verify`/CI sourceless-bytecode output — the two variables are read by no
interpreter, so no observable output changes except the probe child's environment itself. No
existing test changes (`tests/unit/test_interpreter_check.py` strips every `LCB_*` name from the
profile environment, so no existing test sets either variable for the probe); the file gains new
cases. Amends `docs/specs/phase-13-debt.md` P13.U5 (the item-4 probe-environment sentence and the
module line cap) and `docs/specs/phase-7.md` P7.U4 (the sourceless-bytecode sentence).

**May touch.** `scripts/lib/interpreter_check.py` (the `env=` argument and the import; `<= 145`
lines, `<= 150` if P13.U13 landed first), `scripts/lib/git_ops.py` (only the comment above `CRASH_HOOK_ENV`), new cases in
`tests/unit/test_interpreter_check.py`, `docs/FOLLOWUPS.md` (resolve lines ~332 and ~338),
`docs/PROGRESS.md`. Not touched: `scripts/lib/sandbox.py`, `scripts/lib/ci_guard.py`,
`git_ops.py`'s code, the schemas.

**Acceptance.** `tests/acceptance/phase13/test_u17_probe_crash_hook_env.py` (4 tests: the probe
child sees neither crash-hook variable — the one RED item; every other variable, `PYTHONPATH`
included, still reaches it (a control: its crash-hook half is the RED test's); the profile is
printed as today; the line cap, pinned at the combined 150).

Full detail: `docs/drafts/phase13-u17/unit-u17.md`.
