# P13.U17 — The interpreter probe runs without the crash-hook variables; the sourceless-bytecode sentence is reworded

Status: draft for the owner's review and freeze (2026-12-16). Two amendments of frozen text, in one unit: the
`interpreter_check` probe environment (amending P13.U5's frozen section in `docs/specs/phase-13-debt.md` and the comment above
`git_ops.CRASH_HOOK_ENV` in `scripts/lib/git_ops.py`) and the `docs/specs/phase-7.md:203` wording (amending P7.U4's frozen section).
Acceptance file staged as `docs/drafts/phase13-u17/acceptance/test_u17_probe_crash_hook_env.py` (becomes
`tests/acceptance/phase13/test_u17_probe_crash_hook_env.py`); freeze script `docs/drafts/phase13-u17/freeze-p13-u17-amendment.sh`.
Repository line references are to `f305711` (origin/main; `interpreter_check.py` is 139 lines there).

**Closes.** Two `docs/FOLLOWUPS.md` lines:

- line ~338 (2026-12-15 debt-w11): "`interpreter_check._check_probe` starts the probed `python3` with the caller's environment, so
  `LCB_CRASH_AT`/`LCB_TEST_HOOKS` reach it (harmless: only lcb reads them); the frozen P13.U5 text (docs/specs/phase-13-debt.md:123-124)
  says the probe runs with the caller's environment, so dropping the two variables there needs a spec amendment first."
- line ~332 (2026-12-15 debt-w9): "`docs/specs/phase-7.md:203` (frozen) says `ci_guard._sourceless_bytecode` returns each path as
  `git_ops._display_path` shows it; since debt-w9 it returns raw names and both reports (`sourceless_error`, `sourceless_violations`)
  render them with `_display_path`, so every observable output that sentence leads to is unchanged. Reword it at the next spec
  amendment. Also noted: `sourceless_error` deduplicates display names, so a non-UTF-8 `a<0xff>.pyc` beside a file literally named
  `a\xff.pyc` is listed once in verify (CI lists both)."

**Dependencies.** After the P13.U5 freeze (amends its frozen section) and after the P13.U4 amendment freeze
(`freeze-p13-u4-amendment.sh` pins the whole-file blob of `docs/specs/phase-13-debt.md`, so any later edit of that file must come after
it). Independent of the P13.U13 freeze (that draft also amends P13.U5's section — the item-3 head and the module line cap — so if both
freeze, the later freeze's old text must match the file as the earlier freeze left it; the two drafts amend different sentences of the
same section, and each freeze script checks its own old text occurs exactly once, so the order is the owner's. Review round 1 fixed the
composition in both orders: this unit's cap anchor copies U13's exact post-freeze spelling (newline included), U13's freeze script
gained the mirror either-spelling edit, and the amended sentence carries both raises — `<= 145` after P13.U13, `<= 150` after P13.U13
and P13.U17 — so neither order aborts and the combined cap covers 139+6+3=148). Independent of P13.U16, P13.U18 and the
P13.U12 shell-words freeze (no shared file).

## Amendment 1 — the probe runs with the caller's environment minus `CRASH_HOOK_ENV`

### Problem (measured on `f305711`)

`interpreter_check._check_probe` (`scripts/lib/interpreter_check.py:73`) starts the probed `python3` with
`subprocess.run([...])` and no `env=` argument, so the child inherits lcb's own environment — the caller's environment, exactly as the
frozen P13.U5 contract item 4 states (`docs/specs/phase-13-debt.md:123-124`: "Otherwise lcb probes it once: `<python3> -S -c <fixed
code>`, 10 s timeout, the caller's environment, working directory `/`"). `LCB_CRASH_AT` and `LCB_TEST_HOOKS` therefore reach a process
that is not lcb's own. The debt-w11 contract states once, in the comment above `git_ops.CRASH_HOOK_ENV`
(`scripts/lib/git_ops.py:355-376`), which children see the two variables and by which route; the probe is listed in its last bullet as
"the caller's environment, so the child does see them ... a known gap (docs/FOLLOWUPS.md) that only an interpreter reading these names
could notice".

Measured (scratch repo, `sandbox-profile --harness claude` as a subprocess, the found `python3` a shell-script stand-in that records
`env` output before printing a benign probe literal): with `LCB_CRASH_AT=verify-before-receipt` and `LCB_TEST_HOOKS=1` in the caller's
environment, the stand-in's record holds both names; every other variable, `PYTHONPATH` included, is there too; the profile is printed
(exit 0) and `.lcb/` is created as usual.

### Contract

1. **The probe environment.** `_check_probe` starts the probed interpreter with `env=without_crash_hook(dict(os.environ))` — the
   caller's environment minus `git_ops.CRASH_HOOK_ENV` (`LCB_CRASH_AT`, `LCB_TEST_HOOKS`), through `git_ops.without_crash_hook`, the
   same helper every other non-lcb child-starting site named in the `CRASH_HOOK_ENV` comment uses. Nothing else about the probe
   changes: the argv (`<python3> -S -c <fixed code>`), the 10 s timeout and the working directory `/` stay as frozen; every other
   variable, `PYTHONPATH` included, still reaches the child, so the prefixes, site dirs and `.pth` lines the probe reports are read
   under exactly the environment the check reasoned about.
2. **The import.** `interpreter_check.py` imports `without_crash_hook` from `.git_ops` (the package-relative form the other
   `scripts/lib` modules use). `git_ops` imports nothing from `interpreter_check`, so no cycle is created.
3. **The frozen sentence amended.** `docs/specs/phase-13-debt.md` P13.U5, contract item 4:
   "Otherwise lcb probes it once: `<python3> -S -c <fixed code>`, 10 s timeout,
   the caller's environment, working directory `/`."
   becomes
   "Otherwise lcb probes it once: `<python3> -S -c <fixed code>`, 10 s timeout,
   the caller's environment minus `git_ops.CRASH_HOOK_ENV` (P13.U17; the crash-hook
   variables are lcb's own test hook and no business of the probed interpreter),
   working directory `/`."
4. **The line cap raised just enough.** Measured on a throwaway copy (nothing committed): the change is
   `from .git_ops import without_crash_hook` (one import line plus one blank) and the `env=` argument split over two lines — 139 →
   **142** lines. The frozen cap `<= 140` (`docs/specs/phase-13-debt.md:159`) becomes **`<= 145` for this unit alone** (the same
   5-line headroom P13.U13's draft chose for its one step: 3 measured + headroom). If P13.U13 also lands, its ~6 lines and this
   unit's 3 give 139+6+3 = 148, which exceeds 145, so the amended May touch sentence carries **both** spellings:
   "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 140` lines)"
   becomes
   "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,
   `<= 150` after P13.U13 and P13.U17)"
   The freeze script's cap edit accepts the pre-U13 spelling (`<= 140` lines) or the post-U13 one — U13's freeze writes
   "`<= 145` lines after\nP13.U13)" with a newline (its `freeze-p13-path-entries.sh:122-123`), and this unit's second anchor copies
   that exact spelling, newline included; the mirror edit added to U13's freeze script (review round 1) lets that freeze accept
   this unit's already-amended text, so the two freezes compose in either order. The acceptance file's cap test pins **150**, the
   combined spelling, so it holds whichever order the owner freezes in.
5. **The `CRASH_HOOK_ENV` comment updated.** `scripts/lib/git_ops.py:374-376`, the last bullet of the route list, moves the probe from
   "the caller's environment, so the child does see them" to the `without_crash_hook` route:
   "- The caller's environment, so the child does see them: lcb starting itself (`coordinator`'s bounded
   `verify` runs, `host_verify.driven_host_verification`'s `host_verify_child.py`), deliberately, so a crash
   point such as `verify-before-receipt` fires in the child lcb; and `interpreter_check._check_probe`'s probed
   interpreter, a known gap (docs/FOLLOWUPS.md) that only an interpreter reading these names could notice."
   becomes
   "- The caller's environment, so the child does see them: lcb starting itself (`coordinator`'s bounded
   `verify` runs, `host_verify.driven_host_verification`'s `host_verify_child.py`), deliberately, so a crash
   point such as `verify-before-receipt` fires in the child lcb.
   - Through `without_crash_hook` since P13.U17: `interpreter_check._check_probe`'s probed interpreter (the
   crash-hook variables are lcb's own test hook and no business of the probed interpreter; every other
   variable, `PYTHONPATH` included, still reaches it)."
   `git_ops.py` has no line cap; the edit adds two lines.

### Compatibility

- **By construction:** every refusal source and its order (`pythonhome`, `pythonpath`, `path`, `realpath`, `probe_failed`, `prefix`,
  `site_packages`, `user_site`, `pth`), the probe's argv, timeout and working directory, the refusal message and `Next:` hint, the
  accepted profile and `excludedCommands` — the two variables are read by no interpreter, so no observable output changes except the
  child's environment itself.
- **Unit tests:** `tests/unit/test_interpreter_check.py` runs `_profile` with an environment stripped of every `LCB_*` name
  (`test_interpreter_check.py:52`), so no existing test sets either variable for the probe; the file needs no change. The implementing
  session adds one case beside them (the probe child sees neither variable).
- **`tests/unit/test_debt_w2.py`** counts `LCB_*` variables that reach a `tsc` child, not the probe; unaffected.

## Amendment 2 — the sourceless-bytecode sentence is reworded (wording only)

### Problem

`docs/specs/phase-7.md:203` (frozen, P7.U4) says: "**A path that is not UTF-8 is shown, not printed raw.** `ci_guard._sourceless_bytecode`
returns each path as `git_ops._display_path` shows it." Since debt-w9 the function returns raw repo-relative names
(`ci_guard.py:191`: `return sorted(found)  # raw names: the reports classify them raw and render them with _display_path`) and both
reports render them with `_display_path` (`git_ops.sourceless_error` at `git_ops.py:854`, `git_ops.sourceless_violations` at
`git_ops.py:884`). Every observable output that sentence leads to is unchanged — the frozen acceptance tests
`tests/acceptance/phase7/test_u4_invalid_unicode.py::test_verify_reports_sourceless_bytecode_with_a_non_utf8_name_as_one_json_object`,
`...::test_ci_reports_sourceless_bytecode_with_a_non_utf8_name_as_one_json_object` and `...::test_a_utf8_bytecode_name_is_reported_as_it_is`
pin the outputs — so this is a wording-only amendment with **no acceptance test** (the existing frozen tests are the evidence).

### Contract

The sentence is reworded to describe the observable output only, with no change to it:

"- **A path that is not UTF-8 is shown, not printed raw.** `ci_guard._sourceless_bytecode` returns each path as `git_ops._display_path` shows it. So"
becomes
"- **A path that is not UTF-8 is shown, not printed raw.** `ci_guard._sourceless_bytecode` returns each repo-relative path as it is, and both reports (`sourceless_error` for `verify`, `sourceless_violations` for CI) render each path through `git_ops._display_path` (P13.U17, wording only; the outputs are unchanged). So"

The rest of the bullet (the `verify`/CI outputs, the UTF-8 name rule) is unchanged, and it stays true byte for byte.

### The `sourceless_error` deduplication — left open

The same FOLLOWUPS line notes that `sourceless_error` deduplicates display names (`git_ops.py:854`:
`paths = sorted({_display_path(rel) for rel in raw})`), so a non-UTF-8 `a<0xff>.pyc` beside a file literally named `a\xff.pyc` is
listed once in `verify` (CI lists both, `git_ops.py:878`). This unit does **not** change it: the deduplication exists so a non-UTF-8
name cannot break the JSON output, and the collision needs two files whose display names coincide — one of them non-UTF-8. Listed as
open question 3 with a recommendation to leave it (one `details.paths` entry fewer in a two-file collision; the refusal still names
the path family and both files are refused).

## May touch

`scripts/lib/interpreter_check.py` (the `env=` argument and the import; `<= 145` lines, `<= 150` if P13.U13 landed first), `scripts/lib/git_ops.py` (only the comment
above `CRASH_HOOK_ENV`; no code change), `tests/unit/test_interpreter_check.py` (new cases beside the existing probe tests),
`docs/FOLLOWUPS.md` (resolve lines ~332 and ~338), `docs/PROGRESS.md`. Not touched: `scripts/lib/sandbox.py`, `scripts/lib/ci_guard.py`,
`scripts/lib/git_ops.py`'s code, `docs/specs/phase-13-debt.md` and `docs/specs/phase-7.md` (amended only by the freeze script).

## Acceptance

`tests/acceptance/phase13/test_u17_probe_crash_hook_env.py`, 4 items, all through `sandbox-profile --harness claude` as a subprocess on
a synthetic repo whose found `python3` is a stand-in that records its start-up environment and prints a benign probe literal:

| Test | Kind | Checks |
|---|---|---|
| `test_the_probe_child_sees_neither_crash_hook_variable` | RED | caller sets both variables; the stand-in's record holds neither |
| `test_every_other_variable_still_reaches_the_probe` | control | `PYTHONPATH` and an unrelated variable reach the stand-in unchanged, with the two crash-hook variables set in the caller (the crash-hook half is test 1's; this control passes before the unit too — review round 1) |
| `test_the_profile_is_printed_as_today` | control | exit 0, `ok: true`, `excludedCommands` non-empty, with both variables set |
| `test_interpreter_check_stays_within_its_line_cap` | control | the module stays `<= 150` lines (139 today; 150 is the combined spelling, so the test holds whether or not P13.U13 also lands) |

The wording amendment adds no acceptance test: the three frozen phase-7 tests named above are the evidence (they pass before and after,
byte for byte).

## Evidence (RED on `f305711`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not committed),
`TMPDIR=/var/tmp/lcb-glm-tmp/d3 HOME=/var/tmp/lcb-glm-tmp/d3 .venv/bin/python3 -m pytest -q -p no:cacheprovider
--basetemp=/var/tmp/lcb-glm-tmp/d3/bt17b tests/acceptance/phase13/test_u17_probe_crash_hook_env.py` (CPython 3.14):

- **`1 failed, 3 passed`.** The 1 failure is the planted item: `test_the_probe_child_sees_neither_crash_hook_variable` fails with
  `AssertionError: the probe child inherited LCB_CRASH_AT` — today the probe child inherits both variables. The 3 passes are the
  controls: `test_every_other_variable_still_reaches_the_probe` (a control since review round 1 — its crash-hook assertion moved to
  test 1, so it passes before the unit exactly as after), the profile printed as today, and the 150-line cap, which holds at 139.
- With the measured change applied to a throwaway copy of `interpreter_check.py` (the import plus the `env=` argument, 139 → 142
  lines, nothing else): **`4 passed`** — the acceptance file is consistent with the contract.
- Python 3.11 was not run for this draft (the change is stdlib `subprocess`/`os.environ`; the owner's freeze gate runs the suite on
  both).

## Known limits

- **The probe still runs with the caller's environment in every other respect** (P13.U5's stand-in limit, unchanged): a session
  started from another shell with a different environment is not seen.
- **Only the two crash-hook names are dropped.** Any other `LCB_*` variable the caller exports (for example `LCB_STOP_PYTEST_WORKERS`)
  still reaches the probe child, as it reaches every other child lcb starts with the caller's environment; the debt-w11 comment names
  the routes, and this unit moves exactly one site between them.

## Owner decisions

1. **The route.** *Recommended: `without_crash_hook(dict(os.environ))`* — the same helper the comment above `CRASH_HOOK_ENV` names for
   every other non-lcb child, so the comment's route list stays one rule per site. The alternative — a fresh allow-listed environment
   like `findings._ENV` — would drop `PYTHONPATH` (and every other variable) from the probe, changing what the probe reports for a
   venv interpreter that needs `PYTHONHOME`/`PYTHONPATH` to find its site dirs.
2. **The cap.** *Recommended: `<= 145`* (3 measured lines + the same headroom P13.U13's draft chose). The alternative — `<= 143`, the
   measured count plus one — leaves no room for a one-line fix and invites the next amendment.
3. **The `sourceless_error` deduplication.** *Recommended: leave it* (the collision needs a non-UTF-8 name beside a file literally
   named with its display text; both files are refused either way, and only `details.paths` loses one entry in `verify`). The
   alternative — deduplicating raw names and rendering after — changes the frozen `details.paths` content for that collision and needs
   its own acceptance test; say the word and it becomes a third amendment in a later unit.
4. **The P13.U4 amendment's whole-file blob pin.** `freeze-p13-u4-amendment.sh:45` and `:89-91` pin the whole-file blob of
   `docs/specs/phase-13-debt.md` (it checks the file's exact content before its own edits), so this unit's freeze — which edits the
   same file — must run after it, and so must every later amendment of that file. *Recommended: freeze this unit after the U4
   amendment* (the preflight gate below already enforces it: it refuses to run unless `docs/specs/phase-13-debt.md` mentions
   `ci_install.py`, which only the U4 amendment's edit adds). The alternative — relaxing U4's blob pin to exact-anchor checks like
   this unit's and U13's — uncouples the later amendments from that freeze's order but rewrites a frozen script's checking rule,
   which is the owner's call, not the drafter's.
