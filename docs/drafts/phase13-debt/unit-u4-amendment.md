# P13.U4 amendment — the installer check moves to its own module

Status: draft for the owner's review and freeze (2026-12-15). It amends the frozen section `### P13.U4` of
`docs/specs/phase-13-debt.md` (frozen at `52fece5`). It adds one acceptance file, staged as
`docs/drafts/phase13-debt/acceptance/test_u4_ci_install_module.py`, which the freeze moves to
`tests/acceptance/phase13/`. Freeze script: `docs/drafts/phase13-debt/freeze-p13-u4-amendment.sh`, run by the owner.
Line references are to `837ed86` (main after P13.U9) and to the parked branch `claude/p13-u4` at `4b0013a`.

## Why

The frozen "May touch" gives `scripts/lib/ci_guard.py` a budget of net `<= +90` lines for the preflight and a new
`_installer_problem(argv, root)`. The implementation on the parked branch is correct, but it needs net **+271** lines
(276 added, 5 deleted) in that file. The owner decided not to merge it over the cap and asked for a spec change instead
(2026-12-15). Merging U4 waits for that change.

### Measured evidence (`claude/p13-u4` at `4b0013a`)

- Unit commits: f919c06 (unit), 6617dcd, 4e53082, 4b0013a (three review fix rounds). Each round found real gaps in how
  an installer entry is recognised, and each gap was a way to run `pip install` without the isolated shape:
  - round 1: `-mpip`, `python -X dev -m pip`, a clustered `-Im`, `uv run` prefixes;
  - round 2: the hand-written walker accepted interpreter options CPython reads differently. This was fixed with a
    fail-closed walker that mirrors CPython's `Python/getopt.c` (short clusters, options that take a value, long
    options, `--`);
  - round 3: a hang on `--check-hash-based-pycs=VALUE`, and a `-` inside a short cluster hiding `-m pip`.
- Where the +271 lines are in `ci_guard.py` (lines 776-1030 at `4b0013a`):

  | Part | Lines |
  |---|---|
  | header comment + constants (pip/uv option tables, reason texts, target regex) | ~41 |
  | `_python_module` (the CPython interpreter-option walker) | 43 |
  | `_maybe_pip`, `_first_positional` (fail-closed "cannot tell" scans) | 38 |
  | `_installer_entry` (pip / `python -m pip` / uv shapes, `uv run` prefix) | 47 |
  | `_pip_shape`, `_subcommand_at`, `_installer_problem` (the supported-shape check, six reason codes) | 53 |
  | `_install_violation`, `_ci_install_violations` (violation dicts, message text) | 16 |
  | outside the block: imports, preflight in `_run_ci_commands`, `skipped` in `_evaluate_ci_policy` | ~16 |

- Tests on the branch: 232 passed on Python 3.14 and 3.11 (the U4 acceptance file, 26 tests, plus
  `tests/unit/test_ci_installer_entries.py` and the CI neighbours).
- Reviewer's floor: the `reviewer` subagent counted the essential lines function by function (2026-12-15) and puts a
  correct, fail-closed implementation of exactly this contract at about **130 net lines**. It keeps every reason
  code, all three uv forms, the `uv_run_command` prefix, pip's general options and the fail-closed scans for unknown
  options. The savings come from:
  - one spelling-to-canonical option map;
  - one `_subcommand` scan instead of three helpers;
  - merging `_installer_entry` into `_installer_problem`;
  - the exact CPython long-option rule replacing `_CANNOT_TELL`/`_maybe_pip`.

  Dropping the pip/uv option tables would save about 10 more lines, but then `pip -q show wheel` would be refused,
  which breaks the contract. After the move, about 8 lines stay in `ci_guard.py` and the module needs about
  8 lines of header.
- Measured move (2026-12-15, a throwaway tree, nothing committed): moving the block as is from `4b0013a` into
  `ci_install.py` gives a module of 269 lines and `ci_guard.py` net +11. The U4 acceptance file, this file (except
  the module cap), `tests/unit/test_ci_installer_entries.py` and `tests/unit/test_ci_policy.py` give 175 passed.
- One defect is still open on the branch, found in the same review: `_maybe_pip` only matches `-m` followed by a
  separate `pip` token. So `python -B-check-hash-based-pycs default -mpip install requests` (also `-Bmpip`,
  `-mpip.__main__`) still runs pip. The floor design fixes it. CPython's getopt reads the rest of a token after a `-`
  inside a short cluster as a long option. Only `check-hash-based-pycs` takes a value (the next token), and any other
  name makes Python exit. So the walker can be exact there, with no "cannot tell" branch. The fix-3 test then expects
  `missing_flags` instead of `not_isolated_mode` for `-I-B-check-hash-based-pycs default -m pip install requests`,
  which is what CPython does.

## Decision proposed

Move the installer check into a new stdlib module `scripts/lib/ci_install.py`, rather than raising the cap on
`ci_guard.py`:

- The check is a parser. It has its own grammar (CPython's interpreter options, pip's general options, uv's prefix)
  and no dependence on the rest of `ci_guard.py` beyond the preflight call. In its own module it can be read,
  reviewed and tested apart, as `interpreter_check.py` is for P13.U5.
- `ci_guard.py` (1015 lines on main since P13.U7, 985 before it) then grows only by the call site: net `<= +12`
  (measured +11, floor +8), with a hard cap of 1030 lines like `guard.py`'s. The cap was 1000 until the 2026-12-15
  rehearsal on main e3f1928 stopped on P13.U7's +30; the owner raised it to 1030 (1015 + 12, rounded up).
- The module cap of 200 lines is the reviewer's floor (about 130 plus the header) with about 40% headroom. The block
  as it is (269 lines) does not fit. Unparking U4 therefore includes the floor design, which also closes the open
  `-mpip` defect.
- Another option was to keep everything in `ci_guard.py` and raise the cap to the floor. That leaves a 1250-line
  `ci_guard.py` and a walker mixed in with the CI policy code. Not recommended.

## Amended contract text (replaces the "May touch" and "Acceptance" paragraphs of `### P13.U4`)

**May touch.** `scripts/lib/ci_guard.py` (only `_run_ci_commands`'s preflight, the `skipped` handling in
`_evaluate_ci_policy` and their imports; net `<= +12` lines, and the file stays `<= 1030` lines), new
`scripts/lib/ci_install.py` (stdlib only, `<= 200` lines; it exposes `ci_install_violations(policy, root)`
and `installer_problem(argv, root)`, and holds every helper of the installer check), `scripts/lib/junit.py` (only to
export the existing `_python_m_pytest_args`/`uv_run_command` helpers, no behaviour change),
`schemas/guard_result.schema.json` (the `skipped` enum), `adapters/github-actions/lcb-guard.yml` (comment only),
`adapters/README.md` and `SUPPORT.md` (one paragraph), `scripts/lib/README.md` (CI bullet, word-neutral within its
frozen pin), `docs/FOLLOWUPS.md` (resolve line 24), `docs/PROGRESS.md`, new
`tests/unit/test_ci_installer_entries.py`. Not touched: `scripts/lib/policy.py`, the workflow's `run:` blocks.

**Acceptance.** `tests/acceptance/phase13/test_u4_ci_self_install.py` (26 tests) and
`tests/acceptance/phase13/test_u4_ci_install_module.py` (8 tests: the module, its two entry points,
`ci_guard.py` delegating to it, and both line caps).

The rest of `### P13.U4` (Contract, Compatibility) is unchanged.

## The new acceptance file

`test_u4_ci_install_module.py` checks the shape, not the behaviour. The 26 behaviour tests stay as they are.

- `scripts/lib/ci_install.py` exists, imports only the standard library and `scripts.lib` modules, and stays within
  200 lines.
- It defines `ci_install_violations` and `installer_problem`.
- `installer_problem` refuses a sample installer entry (`pip install requests`) and accepts the supported shape. This
  is a smoke check that the entry point is the real one.
- `scripts/lib/ci_guard.py` stays within 1030 lines, and imports from `ci_install` (no second copy of the walker:
  `ci_guard.py` defines no function whose name starts with `_python_module`, `_installer` or `_pip_shape`).

Before the unit is implemented, the file is red on main for exactly the module checks (7 failed, 1 passed): the
`ci_guard.py` cap already holds (1015 lines). The freeze script checks this. On the measured move it gives 7 passed
and 1 failed (the 200-line module cap).

## Unparking the branch

After the freeze, the implementer rebases `claude/p13-u4` onto main. Unparking takes these steps:

1. Move the block at lines 776-1030 into `ci_install.py`.
2. Shrink it to the floor design (see the evidence above), which also fixes the `-mpip` defect.
3. Keep the preflight call in `ci_guard.py`.
4. Point `tests/unit/test_ci_installer_entries.py` at `ci_install`.
5. Retarget the branch's README citation of `_installer_problem` from `ci_guard.py` to `installer_problem` in
   `ci_install.py`, word-neutral. Frozen `phase7/test_u6_lib_readme.py` resolves every citation.

Then the usual loop runs: acceptance, Stop hook, review, PR, CI, merge.

## Open questions for the owner

1. The module cap: 200 lines (recommended; the floor design), or 280 (fits the current code moved as is, with the
   `-mpip` defect fixed on top, and no refactor)?
2. The module name `ci_install.py`, or keep the `ci_` prefix out (`install_check.py`)?
3. The `ci_guard.py` cap: 1030 total (main 1015 since P13.U7, the move needs +11). Should it also cover later units,
   or stay U4-specific (the `guard.py` cap of 2433 is shared by every unit)?
4. The review rounds found installer forms outside the contract's wording: `python -m pip.__pip-runner__ install x`,
   `python -m runpy pip install x`, `pip lock` (pip 25.1+), and `uv run <an option junit's uv table lacks> pip install
   x`. Keep them out of U4 and record them in FOLLOWUPS when U4 lands, or widen the contract now?
