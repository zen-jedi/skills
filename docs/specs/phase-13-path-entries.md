# Phase 13 PATH entries — the interpreter check refuses an empty or relative `PATH` entry

Status: **frozen** (2026-12-15). One debt unit, `P13.U13`, that closes
`docs/FOLLOWUPS.md` line 324 (line numbers as of `0c8b1f3`). It is numbered in
Phase 13 because the Stop hook and CI run only `P<n>.U<k>` units; it is not F11
work. The rules of `docs/specs/phase-13.md` and `CLAUDE.md` apply unchanged: one
unit per session; the unit is done when its acceptance file passes and the Stop
hook is clean; then one commit `feat(p13.u13): ...` that ticks its line in
`docs/PROGRESS.md` under `## Phase 13 PATH entries (docs/specs/phase-13-path-entries.md)`.
It depends on the P13.U5 freeze (it amends that unit's frozen section in
`docs/specs/phase-13-debt.md`) and on the P13.U4 amendment freeze (that freeze
pins the whole-file blob of `docs/specs/phase-13-debt.md`, so this unit's
amendment of the same file must come after it); it is independent of P13.U14
and of the P13.U12 shell-words freeze, and its freeze may run before or after
the P13.U14 freeze (each amends a different section of
`docs/specs/phase-13-debt.md` by an old-text-occurs-exactly-once replacement).

The section below is normative. The full draft (problem with measurements, RED
evidence, known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u13/unit-u13.md`. The draft is background, not frozen:
where the draft and this file differ, this file decides, and the implementing
session never edits the draft. The frozen spec sentences this unit changes are
amended by the freeze commit and carry the unit id.

## Units

### P13.U13 — The interpreter check refuses an empty or relative `PATH` entry

**Closes.** `docs/FOLLOWUPS.md` line 324 (P13.U5 review): a relative or empty
`PATH` entry (e.g. `PATH=.:/usr/bin`) passes the interpreter check when the
repository has no `./python3` yet, but the session later resolves `python3`
against the agent's cwd, so a planted `./python3` would run unsandboxed.

**Contract.** `scripts/lib/interpreter_check.py:check` gains one step, run after
the `PYTHONHOME` and `PYTHONPATH` steps and before `shutil.which("python3")` is
consulted, so no interpreter is started (not even the probe) when it refuses:

- `PATH` set and non-empty, and any of its `os.pathsep`-separated entries is
  empty or relative (not `os.path.isabs`): the first such entry refuses with
  source `path_relative`, `details.path` the entry text itself (empty for an
  empty entry), `details.python3` `null`. This is the same rule P13.U5 applies
  to relative `PYTHONPATH` entries, and it holds wherever the entry sits: before
  or after the entry that resolves `python3`, because the session resolves every
  command (`python3` included) against its own working directory, which lcb
  cannot know. `PATH` unset or empty keeps today's behaviour (no refusal from
  this step).

A refusal is exit `3`, `interpreter_inside_repo`, with the existing message and
`Next:` hint of P13.U5 (the hint already tells the user to start Claude Code
with a `PATH` whose `python3` is outside the repository); no new reason code, no
schema change. When every `PATH` entry is absolute, the check's decision, the
profile and every other source are byte-identical to today's: in particular a
`python3` found inside the repository through an all-absolute `PATH` still
refuses with `path`/`realpath` (P13.U5), and a relative `PYTHONPATH` entry still
refuses with `pythonpath`. `scripts/lib/interpreter_check.py` stays `<= 145`
lines (`<= 150` if P13.U17 landed first).

**Compatibility.** Byte-identical: every successful `sandbox-profile` output,
every existing refusal and its order, every hint prefix (`lcb_prefix`),
`excludedCommands`. No frozen test is expected to change; running the suite with
a relative or empty `PATH` entry (for example `PATH=.:$PATH`) makes the
`sandbox-profile` tests refuse, which is the refused environment. Amends
`docs/specs/phase-13-debt.md` P13.U5 (the item-3 head and the module line cap)
and `docs/specs/phase-1.md` P1.U3 Contract (the `interpreter_inside_repo`
sentence). One existing unit test changes:
`tests/unit/test_interpreter_check.py:320`
`test_a_relative_path_entry_resolves_against_lcb_cwd` (its `PATH` starts with
the relative entry, so its accepted profile becomes a `path_relative`
refusal; after the unit it asserts that refusal and that the stand-in was
never started, which replaces the probe-side fact it meant to pin: that fact
is no longer reachable through `check`, so no further case is needed);
every other case in that file is unchanged, and the file gains new cases.

**May touch.** `scripts/lib/interpreter_check.py` (the one step; `<= 145`
lines, `<= 150` if P13.U17 landed first), `tests/unit/test_interpreter_check.py` (new cases, plus the one
existing test named under Compatibility, whose pinned behaviour this contract
changes), `docs/FOLLOWUPS.md` (resolve line 324), `docs/PROGRESS.md`. Not
touched:
`scripts/lib/sandbox.py`, `lcb_prefix`, `EXCLUDED_SUBCOMMANDS`, any hook mode.

**Acceptance.** `tests/acceptance/phase13/test_u13_path_entries.py` (9 tests).

Full detail: `docs/drafts/phase13-u13/unit-u13.md`.
