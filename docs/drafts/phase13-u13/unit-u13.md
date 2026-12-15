# P13.U13 — The interpreter check refuses an empty or relative `PATH` entry

Status: draft for the owner's review and freeze (2026-12-15). Spec section staged as
`docs/drafts/phase13-u13/phase-13-path-entries.md` (becomes `docs/specs/phase-13-path-entries.md`); acceptance
file staged as `docs/drafts/phase13-u13/acceptance/test_u13_path_entries.py` (becomes
`tests/acceptance/phase13/test_u13_path_entries.py`); freeze script `docs/drafts/phase13-u13/freeze-p13-path-entries.sh`.
Repository line references are to `0c8b1f3` (origin/main).

**Closes.** `docs/FOLLOWUPS.md` line 324 (2026-12-14 P13.U5 review): "a relative or empty `PATH` entry (e.g.
`PATH=.:/usr/bin`) passes the interpreter check when the repository has no `./python3` yet, but the session later
resolves `python3` against the agent's cwd, so a planted `./python3` would run unsandboxed; refusing relative `PATH`
entries needs a spec change (same reasoning as relative `PYTHONPATH` entries)."

**Dependencies.** After the P13.U5 freeze (the unit amends P13.U5's frozen section in `docs/specs/phase-13-debt.md`
and its sentence in `docs/specs/phase-1.md`) and after the P13.U4 amendment freeze
(`docs/drafts/phase13-debt/freeze-p13-u4-amendment.sh` pins the whole-file blob of `docs/specs/phase-13-debt.md`, so
any later edit of that file — this unit's amendment included — must come after it). Independent of P13.U14 and of the
P13.U12 shell-words freeze; the U13 and U14 freeze scripts amend different sections of `docs/specs/phase-13-debt.md`
by old-text-occurs-exactly-once replacements, so they can run in either order.

## Problem (measured on `0c8b1f3`)

`scripts/lib/interpreter_check.py:check` (139 lines) refuses a relative or empty `PYTHONPATH` entry
(`interpreter_check.py:106-110`): a relative entry is resolved against the command's working directory, which lcb
cannot know. `PATH` gets no such rule. `shutil.which("python3")` (`interpreter_check.py:112`) searches `PATH` from
lcb's own cwd and stops at the first entry that holds a `python3`, so:

- `PATH=.:/usr/bin` in a repository with no `./python3` yet: `shutil.which` skips `.` (nothing there) and finds
  `/usr/bin/python3`; every later check passes (`path`, `realpath`, the probe); the profile is printed, exit `0`.
- `PATH=/usr/bin:` and `PATH=::/usr/bin`: an empty entry means the cwd for the search, same result.

But the *session* resolves `python3` (and every other command) against its own working directory — in Claude Code
usually the repository — with the full `PATH`, before the entry that resolves `python3` and after it. An agent that
can write the repository can therefore plant `./python3` after the profile is printed and have the excluded,
unsandboxed command run it. The window is exactly the one P13.U5 closed for `PYTHONPATH`: the check's environment is
a stand-in for the session's, and a path the check cannot evaluate (where does `.` point at session time?) must be
refused, not guessed.

Measured (scratch repository with a committed policy, `sandbox-profile --harness claude` as a subprocess, only `PATH`
varied; the `python3` stand-in is a shell script that records each start):

| `PATH` | Today (`0c8b1f3`) |
|---|---|
| `.:<safe-bin>:/usr/bin:/bin` (no `./python3`) | exit `0`, profile printed, stand-in probed |
| `<safe-bin>:/usr/bin:/bin:` (trailing empty) | exit `0`, profile printed |
| `::<safe-bin>:/usr/bin` (inner empties) | exit `0`, profile printed |
| `<safe-bin>:tools/bin:/usr/bin` (relative after the resolving entry) | exit `0`, profile printed |
| `../outside-bin:<safe-bin>:/usr/bin` (relative, points outside the repo) | exit `0`, profile printed |
| `<safe-bin>:/usr/bin:/bin` (all absolute) | exit `0`, profile printed (correct) |
| `<repo>:<safe-bin>:/usr/bin` with a real `<repo>/python3` (all-absolute, in-repo first) | exit `3`, `source: path` (P13.U5, correct) |

The unit test `tests/unit/test_interpreter_check.py:320`
`test_a_relative_path_entry_resolves_against_lcb_cwd` pins an accepted profile for a `PATH` whose first entry is
relative (`_path_with(Path(rel))` puts it first, and it is the entry that resolves `python3`): under this contract
that run refuses with `path_relative`, so the test's pinned behaviour changes (see Compatibility).

## Contract

The normative text is the staged spec section (`phase-13-path-entries.md`, P13.U13). In short:

1. **One step, before any interpreter is started.** `interpreter_check.check` gains, after the `PYTHONHOME` and
   `PYTHONPATH` steps and before `shutil.which("python3")` is consulted: `PATH` set and non-empty, and any of its
   `os.pathsep`-separated entries empty or not `os.path.isabs` — the first such entry refuses with source
   `path_relative`, `details.path` the entry text (empty for an empty entry), `details.python3` `null`. No interpreter
   is started, not even the probe: the step runs first, like the `PYTHONPATH` rule.
2. **Every entry, wherever it sits.** The rule holds for entries before and after the entry that resolves `python3`
   (owner decision 1): the session resolves every command against its cwd, not only `python3`, and only the entry
   that resolves `python3` for *lcb's* cwd is known to the check. A relative entry that names a directory outside
   the repository (`../outside-bin`) is refused too: where it points depends on the session's cwd, which lcb cannot
   know (the same reasoning as a relative `PYTHONPATH` entry).
3. **Same refusal shape as P13.U5.** Exit `3`, `code: interpreter_inside_repo`, the existing message and `Next:`
   hint (it already says "start Claude Code (and run `sandbox-profile`) with a `PATH` whose `python3` is outside the
   repository (for example `/usr/bin` first ...)"). No new reason code, no schema change: `source` is a `details`
   field, and `path_relative` joins `pythonhome`, `pythonpath`, `path`, `realpath`, `probe_failed`, `prefix`,
   `site_packages`, `user_site`, `pth`.
4. **Byte-identical for an all-absolute `PATH`.** The step refuses nothing, and every other source keeps its
   meaning: a `python3` inside the repository found through an all-absolute `PATH` still refuses with `path`
   (unresolved) or `realpath`; a relative `PYTHONPATH` entry still refuses with `pythonpath`; `PATH` unset or empty
   keeps today's behaviour (no refusal from this step; `shutil.which` then uses `os.defpath`).
5. **Line budget.** `scripts/lib/interpreter_check.py` stays `<= 145` lines (139 today; the step is about six), `<= 150` if P13.U17 landed first.

## Compatibility

- **By construction:** every successful `sandbox-profile` output, every existing refusal and its order
  (`lcb_inside_repo`, `unsafe_lcb_path`, `unsafe_repo_path`, `missing_policy` still win; `pythonhome` and `pythonpath`
  still win over the new step), every hint prefix (`lcb_prefix`), `excludedCommands`.
- **Frozen corpora that stay green with no assertion change:** every frozen acceptance file that runs
  `sandbox-profile` (phases 1, 2, 4, 6, 7, 8, 10, 11, 13) runs it with an all-absolute `PATH` (the test process's own
  or a stand-in directory), so none is affected.
- **Unit test whose pinned behaviour changes:** `tests/unit/test_interpreter_check.py:320`
  `test_a_relative_path_entry_resolves_against_lcb_cwd` builds `PATH` with `_path_with(Path(rel))`, so its first
  entry is relative and is the entry that resolves `python3`; it asserts an accepted profile (`rc == 0`, the stand-in
  probed). Under this contract that run refuses with `path_relative` before `shutil.which` runs, under either owner
  option (the relative entry is first, i.e. before the resolving one). After the unit it must assert the refusal:
  exit `3`, `code: interpreter_inside_repo`, `details.source == "path_relative"`, `details.path == rel`,
  `details.python3 is None`, and that the stand-in was never started. The probe-side fact it meant to pin (lcb
  resolves a relative entry against its own cwd) is no longer reachable through `check` (any relative entry now
  refuses before `shutil.which`), so the "never started" assertion replaces it and no further case is needed. The
  implementing session lists it in the commit body; CLAUDE.md's rule ("existing tests in `tests/unit/` may change
  only where the unit's contract changes the behavior they pin") applies: this contract changes exactly that pinned
  behaviour.
- **Intended narrowing:** a `PATH` with any relative or empty entry now refuses `sandbox-profile`. That is the
  refused environment, as with `PYTHONPATH=.`: developers who run the frozen suite with `PATH=.:$PATH` will see the
  `sandbox-profile` tests refuse.
- **Frozen spec sentences amended** (the freeze script applies them, each old text exactly once at `0c8b1f3`):
  1. `docs/specs/phase-13-debt.md` P13.U5, the head of contract item 3:
     "3. `python3` resolved with `shutil.which("python3")`. Not found: no further"
     becomes
     "3. `PATH` set and non-empty, and any of its `os.pathsep`-separated entries
     empty or relative: source `path_relative` (P13.U13; the session resolves
     commands against its own working directory, which lcb cannot know — the same
     rule as a relative `PYTHONPATH` entry). Then `python3` resolved with
     `shutil.which("python3")`. Not found: no further"
  2. `docs/specs/phase-13-debt.md` P13.U5, May touch:
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 140` lines)"
     becomes
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,
     `<= 150` after P13.U13 and P13.U17)" (the combined spelling the freeze writes, `CAP_NEW`; it also accepts
     P13.U17's already-amended text as the identity edit)
  3. `docs/specs/phase-1.md` P1.U3 Contract, the `interpreter_inside_repo` sentence:
     "(a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5)."
     becomes
     "(a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5), and so
     does a relative or empty `PATH` entry, wherever it sits (P13.U13)."
  No other frozen sentence changes: P13.U5's order (the new step sits between items 2 and 3, before any interpreter
  is started), its refusal shape and its `Next:` hint stay as frozen; phase-2's live-check item stays true.

## May touch

`scripts/lib/interpreter_check.py` (the one step; `<= 145` lines, `<= 150` if P13.U17 landed first), `tests/unit/test_interpreter_check.py` (new cases,
plus the one existing test at line 320 named under Compatibility), `docs/FOLLOWUPS.md` (resolve line 324), `docs/PROGRESS.md`. Not touched: `scripts/lib/sandbox.py`,
`lcb_prefix`, `EXCLUDED_SUBCOMMANDS`, any hook mode, `docs/specs/phase-13-debt.md` (amended only by the freeze
script).

## Acceptance

`tests/acceptance/phase13/test_u13_path_entries.py`, 9 items, all through `sandbox-profile --harness claude` as a
subprocess on per-test synthetic repositories (a committed policy; built with `p13_helpers`, so no caller
`LCB_*`/`GIT_*`/`CLAUDE_*` variable reaches lcb), varying only the lcb process's `PATH`. The `python3` stand-ins are
shell scripts that record each start, so a test can tell whether lcb started one.

| Test | Kind | Checks |
|---|---|---|
| `test_refuses_a_leading_relative_entry_with_no_python3_there_yet` | RED | `PATH=.:<safe>:/usr/bin:/bin`, no `./python3`: exit `3`, `source: path_relative`, `details.path == "."`, `details.python3 is None`, no `.lcb/`, stand-in never started |
| `test_refuses_a_trailing_empty_entry` | RED | `PATH=<safe>:/usr/bin:/bin:`: `source: path_relative`, `details.path == ""` |
| `test_refuses_an_inner_empty_entry` | RED | `PATH=::<safe>:/usr/bin`: `source: path_relative`, `details.path == ""` |
| `test_refuses_a_relative_entry_after_the_one_that_resolves_python3` | RED | `PATH=<safe>:tools/bin:/usr/bin`: `source: path_relative`, `details.path == "tools/bin"`, stand-in never started |
| `test_refuses_a_relative_entry_that_names_a_directory_outside_the_repo` | RED | `PATH=../outside-bin:<safe>:/usr/bin`: `source: path_relative`, `details.path == "../outside-bin"` |
| `test_an_all_absolute_path_prints_todays_profile` | control | plain run vs stand-in run: same `settings`, `excludedCommands` exact, stand-in probed |
| `test_an_absolute_in_repo_directory_first_still_refuses_as_path` | control | all-absolute `PATH`, `<repo>` first with a real `<repo>/python3`: `source: path` (P13.U5 unchanged), never started |
| `test_an_unset_path_is_not_refused` | control | `PATH` unset: exit `0`, profile printed (owner decision 3) |
| `test_a_relative_pythonpath_entry_still_refuses_as_pythonpath` | control | all-absolute `PATH` + `PYTHONPATH=src`: `source: pythonpath`, `details.path == "src"` |

## Evidence (RED on `0c8b1f3`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not
committed), `TMPDIR=/var/tmp/lcb-glm-tmp/d13a HOME=/var/tmp/lcb-glm-tmp/d13a .venv/bin/python3 -m pytest -q -p
no:cacheprovider tests/acceptance/phase13/test_u13_path_entries.py` (CPython 3.14):

- **`5 failed, 4 passed in 36.77s`.** The 5 failures are exactly the planted items above; every one fails on its
  first assertion with `AssertionError: {'ok': True, 'settings': {...}, 'warnings': []}` / `assert 0 == 3` — today's
  `sandbox-profile` prints the profile. The 4 passes are the controls (all-absolute `PATH`, absolute in-repo
  directory first, `PATH` unset, relative `PYTHONPATH`).
- The same run under `--junitxml` confirms no error and no other failure kind: 5 failures, each
  `AssertionError: {'ok': True, ...}`.
- Python 3.11 was not run for this draft (the check is version-independent stdlib; the owner's freeze gate runs the
  suite on both).

## Known limits

- **The check still uses `sandbox-profile`'s own environment** as the stand-in for the session's (P13.U5's known
  limit, unchanged): a session started from another shell with a different `PATH` is not seen.
- **A `PATH` entry that is absolute but agent-writable** (an in-repo virtualenv is caught by `path`/`realpath`; a
  user-writable `~/.local/bin` is not) stays undetected, as in P13.U5.
- **`PATH` unset or empty** is not refused by this step: `shutil.which` then searches `os.defpath` (`/usr/bin:/bin`),
  which is absolute; the session's own `PATH` is the stand-in problem P13.U5 already records.
- **The unit test `tests/unit/test_interpreter_check.py:320`** (`test_a_relative_path_entry_resolves_against_lcb_cwd`)
  changes as described under Compatibility: its `PATH` starts with the relative entry, so the run now refuses. The
  probe-side fact it meant to pin (lcb resolves a relative entry against its own cwd) is no longer observable through
  `check`; the rewritten test's "stand-in never started" assertion takes its place.

## Owner decisions

1. **Which entries the rule covers.** *Recommended: every entry, wherever it sits* (before or after the one that
   resolves `python3`), because the session resolves every command against its cwd, not only `python3`, and lcb
   cannot know the session's cwd. The alternative — only the entries up to the one that resolves `python3` — leaves
   `PATH=/usr/bin:tools/bin` passing, so a planted `./python2` or any other unsandboxed resolution stays possible;
   it does not keep `tests/unit/test_interpreter_check.py:320` green either (that test's relative entry is first,
   i.e. before the resolving one). The draft's acceptance file implements the recommendation; the RED item
   `test_refuses_a_relative_entry_after_the_one_that_resolves_python3` is the one to drop if the owner chooses the
   alternative.
2. **The `source` name.** *Recommended: `path_relative`* (parallel to `pythonpath`'s rule and name; `path` stays the
   in-repo-interpreter source). Alternatives: `relative_path`, `path_entry`.
3. **`PATH` unset or empty.** *Recommended: no refusal from this step* (unchanged behaviour; `os.defpath` is
   absolute, and P13.U5's stand-in limit already covers a session with a different `PATH`).
