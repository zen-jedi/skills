# P13.U14 — The venv-skip test runs on the repository path where the walk meets the directory

Status: draft for the owner's review and freeze (2026-12-15). Spec section staged as
`docs/drafts/phase13-u14/phase-13-venv-link-skip.md` (becomes `docs/specs/phase-13-venv-link-skip.md`); acceptance
file staged as `docs/drafts/phase13-u14/acceptance/test_u14_venv_link_skip.py` (becomes
`tests/acceptance/phase13/test_u14_venv_link_skip.py`); freeze script
`docs/drafts/phase13-u14/freeze-p13-venv-link-skip.sh`. Repository line references are to `0c8b1f3` (origin/main).

**Closes.** `docs/FOLLOWUPS.md` line 325 (2026-12-14 P13.U10 review): "since debt-w3 the sourceless-bytecode walk
follows directory symlinks, while the P13.U10 spec says symlinks are never descended into and stops following a link
whose target holds a `pyvenv.cfg`; a link `src/pkg -> ../.venv/hidden` (ignored `.venv`, planted `pyvenv.cfg` and
`__init__.pyc`) is therefore not reported, and the spec's 'never asks git about ignored files' clashes with debt-w3's
`_ignored(root, unreadable)` call; both need a spec decision."

**Dependencies.** After the P13.U10 freeze (the unit amends P13.U10's frozen section in `docs/specs/phase-13-debt.md`)
and after the P13.U4 amendment freeze (`docs/drafts/phase13-debt/freeze-p13-u4-amendment.sh` pins the whole-file blob
of `docs/specs/phase-13-debt.md`, so any later edit of that file — this unit's amendment included — must come after
it). Independent of P13.U13 and of the P13.U12 shell-words freeze; the U13 and U14 freeze scripts amend different
sections of `docs/specs/phase-13-debt.md` by old-text-occurs-exactly-once replacements, so they can run in either
order.

## Problem (measured on `0c8b1f3`)

`ci_guard._sourceless_bytecode` (`scripts/lib/ci_guard.py:130-191`) is the sourceless-bytecode walk `verify` and CI
run. Two histories meet in it:

- **P13.U10** (frozen) made a directory holding a `pyvenv.cfg` skippable only through
  `git_ops._venv_skippable(root, rel)` — ignored by a trusted source, nothing tracked under it — and froze the
  sentences "Symlinks are never descended into" and, for this walk, "apart from the skip decision, never asks git
  about ignored files".
- **debt-w3** (merged after that freeze) made the walk follow in-tree directory symlinks (`followlinks=True`, a
  visited-realpath set, links that leave the repository reported instead of walked) so bytecode planted behind a link
  is found, and call `git_ops._ignored(root, unreadable)` for unreadable directories (fail closed).

The code that reconciles them today (`ci_guard.py:170-190`) never runs `_venv_skippable` for a symlink:
the link branch (`ci_guard.py:175-178`) skips **any** in-tree link whose target holds a `pyvenv.cfg`, ignored or
not, and the leaving-link branch (`ci_guard.py:165-169`) likewise exempts an out-of-tree target that holds one.
So the walk descends into no virtualenv behind a link, however the target is ignored, and the P13.U10 sentences
are false in two ways:

1. **The link case.** `src/pkg -> ../.venv/hidden` with `.venv/` in a tracked `.gitignore`, a planted
   `pyvenv.cfg` and `__init__.pyc` in `.venv/hidden/`: the walk meets `src/pkg` (a symlink), and the link branch
   skips it outright because the target holds a `pyvenv.cfg` — `_venv_skippable` is never asked, so it does not
   matter that `src/pkg` itself is not ignored. The `.pyc` is not reported; `verify` runs its command. Measured:
   exit `0`, receipt written. (The frozen sentence "Symlinks are never descended into" is what stopped P13.U10 from
   even describing this case; debt-w3 then made the walk follow links but kept the blanket venv-behind-a-link
   exemption.)
2. **The git sentence.** debt-w3's `_ignored(root, unreadable)` call means the walk *does* ask git about ignored
   files (unreadable directories), so the frozen "apart from the skip decision, never asks git about ignored files"
   clashes with the code that already runs.

The special-file walk (`git_ops.unstorable_in_tree`, `git_ops.py:851-880`) still never follows links
(`os.walk` without `followlinks`), so it is untouched by this unit.

## Contract

The normative text is the staged spec section (`phase-13-venv-link-skip.md`, P13.U14). In short:

1. **The skip test runs on the repository path.** A directory `D` the walk meets at repository path `P` is skipped
   only when `git_ops._venv_skippable(root, P)` holds — never for a path the walk reached only by resolving a
   symlink. Concretely, the walk's skip decision for a symlinked directory is taken at the link's repository path
   (`src/pkg`), not at the resolved target (`.venv/hidden`): a non-ignored link to an ignored virtualenv is walked,
   and a `.pyc` behind it is reported as `sourceless_bytecode` (verify exit `3` with `details.paths`, nothing runs;
   CI one violation per path) at the repository path behind the link (`src/pkg/__init__.pyc`). An ignored virtualenv
   the walk meets by its own repository path keeps its exemption, FIFO and vendored `.pyc` included.
2. **debt-w3's protection stays.** The walk still follows in-tree directory symlinks, still never walks a link that
   resolves outside the repository root (the link itself is reported), still keeps the visited-realpath set, and
   still calls `git_ops._ignored(root, unreadable)` for unreadable directories. The out-of-tree virtualenv
   exemption stays too (`ci_guard.py:165-169`): a link resolving **outside** the repository whose target holds a
   `pyvenv.cfg` is neither walked nor reported, whatever the target holds — the frozen
   `tests/acceptance/phase13/test_u10_venv_skip.py::test_a_virtualenv_reached_through_a_symlink_is_not_walked`
   pins it. The special-file walk (`git_ops.unstorable_in_tree`) still never follows links and is not touched.
3. **P13.U10's intent stays.** An ignored, untracked virtualenv (`.venv/` in a tracked `.gitignore`, or
   `<git-dir>/info/exclude`) met by its own repository path is skipped exactly as today; a non-ignored virtualenv
   holding a `.pyc` is reported (P13.U10's own rule).
4. **Spec amendment.** The two clashing P13.U10 sentences are replaced (old text exactly once at `0c8b1f3`):
   - "violation per path) and, apart from the skip decision, never asks git about ignored files." becomes
     "violation per path); apart from the skip decision it asks git about ignored files only for directories the
     walk cannot read (debt-w3's fail-closed unreadable-directory rule, kept by P13.U14)."
   - "(fail closed). Symlinks are never descended into. No new reason code. When" becomes
     "(fail closed). The sourceless-bytecode walk follows in-tree directory symlinks (debt-w3) and takes its
     venv-skip decision on the repository path where it meets the directory, so a non-ignored link to an ignored
     virtualenv is walked and its `.pyc` reported (P13.U14); a link that resolves outside the repository is never
     walked, and it is not reported either when its target holds a `pyvenv.cfg`; the special-file walk never
     descends into a symlink. No new reason code. When"
5. **Line budget.** `scripts/lib/ci_guard.py` is 1015 lines against the pending P13.U4 amendment's cap of `<= 1030`:
   this unit's changes in `ci_guard.py` must keep the file **net `<= 0`** lines, or the code moves to another module
   (`scripts/lib/git_ops.py`, next to `_venv_skippable`, or a new one). Stated in the frozen May touch so the
   implementing session cannot grow the file past the cap the U4 amendment froze.

## Compatibility

- **By construction:** every walk that refuses nothing is byte-identical (receipts, JSON, CI results); every ignored
  virtualenv met by its own repository path is still skipped; every link that leaves the repository is still
  reported; every special-file walk decision is unchanged (that walk never follows links).
- **The only behaviour that changes** is the in-tree link-to-ignored-venv case of FOLLOWUPS line 325: today it hides
  the `.pyc` (measured, exit `0`), after P13.U14 it is refused. That is the intended narrowing; no frozen acceptance
  assertion changes (`tests/acceptance/phase13/test_u10_venv_skip.py` has no symlink-to-ignored-venv case; its
  `test_a_virtualenv_reached_through_a_symlink_is_not_walked` links to a virtualenv *outside* the tree and stays
  green through the out-of-tree virtualenv exemption the contract keeps: such a link is neither walked nor
  reported, and the special-file walk never follows links).
- **Unit tests whose pinned behaviour changes (two):** `tests/unit/test_debt_w3.py:78`
  (`test_a_pyc_through_a_venv_symlink_is_still_skipped`) links `link -> realvenv` with `realvenv/` ignored and
  asserts `[]`; the link itself is not ignored, so under the contract it is walked and the test asserts
  `["link/lib/vendored.pyc"]`. `tests/unit/test_fresh_bytecode.py:295`
  (`test_a_pyc_in_a_non_ignored_venv_reached_through_a_symlink_is_found_in_the_real_directory`) asserts only
  `["realvenv/lib/vendored.pyc"]` and says the link is not walked; under the contract the link is walked too, and
  the test asserts `["link/lib/vendored.pyc", "realvenv/lib/vendored.pyc"]` (a visited set must not drop the
  link path: `tests/unit/test_debt_w3.py:59` pins both paths for an ordinary linked directory), with its
  docstring corrected. The other debt-w3 tests (link-following, leaving-link reporting) are kept unchanged, and
  `tests/unit/test_fresh_bytecode.py` gains new cases.
- **Real projects:** an in-tree symlink whose target is an ignored virtualenv holding a vendored `.pyc` outside
  `__pycache__` is now refused. The remedy is the existing one (delete the `.pyc` or stop ignoring the directory);
  `npm link`-style layouts with no `.pyc` behind the link are unaffected.

## May touch

`scripts/lib/ci_guard.py` (only `_sourceless_bytecode` and its import line; net `<= 0` lines in that file, or the
moved code lives in another module), `scripts/lib/git_ops.py` (a shared skip helper, if the code moves; not
`unstorable_in_tree`), `scripts/lib/README.md` (the sourceless-bytecode sentence, word-neutral within its frozen
pin), `tests/unit/test_fresh_bytecode.py` (new cases, plus the case at line 295), `tests/unit/test_debt_w3.py`
(only the case at line 78), `docs/FOLLOWUPS.md` (resolve line 325),
`docs/PROGRESS.md`. Not touched: `guard.py`, `git_ops.unstorable_in_tree`, `compute_tree_hash`, the schemas,
`.gitignore` handling anywhere else, `docs/specs/phase-13-debt.md` (amended only by the freeze script).

## Acceptance

`tests/acceptance/phase13/test_u14_venv_link_skip.py`, 8 items, all through the public `verify` and
`guard --mode ci --run-verify` commands as subprocesses on synthetic repos made with `p13_helpers.new_repo`:

| Test | Kind | Checks |
|---|---|---|
| `test_a_link_to_an_ignored_virtualenv_is_walked` | RED | `src/pkg -> .venv/hidden` (`.venv/` ignored, planted `pyvenv.cfg` + `__init__.pyc`): exit `3` `sourceless_bytecode`, `["src/pkg/__init__.pyc"]`, marker conftest did not run, no receipt |
| `test_ci_walks_a_link_to_an_ignored_virtualenv` | RED | the same link in CI: exit `3`, exactly one `sourceless_bytecode` violation at `src/pkg/__init__.pyc` |
| `test_a_link_to_an_ignored_virtualenv_named_by_info_exclude_is_walked` | RED | target ignored by `<git-dir>/info/exclude` instead of `.gitignore`: same refusal |
| `test_a_link_to_an_ignored_virtualenv_is_not_reported_as_a_leaving_link` | RED | a relative link `src/pkg -> ../.venv/hidden`, as FOLLOWUPS 325 describes: the `.pyc` is the finding, not the link itself |
| `test_an_ignored_virtualenv_met_by_its_own_path_is_still_skipped` | control | ignored `.venv/` with a FIFO and a vendored `.pyc`, no link: exit `0`, receipt written |
| `test_a_link_to_an_outside_virtualenv_is_not_walked_by_the_special_file_walk` | control | in-tree link to a virtualenv outside the tree holding a FIFO and a `.pyc`: exit `0` (the special-file walk never follows links) |
| `test_a_link_that_leaves_the_repository_is_reported_by_the_bytecode_walk` | control | `src/pkg -> <outside-tree>` with a `.pyc` there: `sourceless_bytecode`, `["src/pkg"]` (debt-w3 kept) |
| `test_a_non_ignored_virtualenv_holding_bytecode_is_reported` | control | non-ignored `env/` with `pyvenv.cfg` + `__init__.pyc`: `["env/__init__.pyc"]` (P13.U10 kept) |

## Evidence (RED on `0c8b1f3`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not
committed), `TMPDIR=/var/tmp/lcb-glm-tmp/d13a HOME=/var/tmp/lcb-glm-tmp/d13a .venv/bin/python3 -m pytest -q -p
no:cacheprovider tests/acceptance/phase13/test_u14_venv_link_skip.py` (CPython 3.14):

- **`4 failed, 4 passed in 64.06s`.** The 4 failures are exactly the planted link-to-ignored-venv items above; every
  one fails on its first assertion with `AssertionError: {'ok': True, 'receipt_path': ...}` / `assert 0 == 3` (the
  CI one with `'ok': True, 'violations': []`) — today's walk skips the link because its target holds a `pyvenv.cfg`
  (the relative-link case included: `src/pkg -> ../.venv/hidden` resolves inside the repository, so it is a real
  link, not a dangling one). The 4 passes are the controls.
- The same run under `--junitxml` confirms no error and no other failure kind.
- Python 3.11 was not run for this draft (the walk is stdlib `os.walk` plus git; the owner's freeze gate runs the
  suite on both).

## Known limits

- **The walk still follows only in-tree links.** A link that resolves outside the repository root is reported, not
  walked (debt-w3), so bytecode behind an out-of-tree link is not found — the report of the link itself is the
  finding there.
- **The skip test still trusts the ignore sources P13.U10 trusts** (tracked `.gitignore`,
  `<git-dir>/info/exclude`, `core.excludesFile`); an agent that can write those can still make a directory
  skippable (P13.U10's known limit, unchanged).
- **The special-file walk still never follows links**, so a FIFO behind an in-tree link to an ignored virtualenv is
  not reported; that walk's frozen P2.U3 rules are untouched (owner decision 3).
- **One `check-ignore` and one `ls-files` call per `pyvenv.cfg` directory the walk meets** (P13.U10's cost, now also
  paid at link paths that hold a `pyvenv.cfg` behind them).

## Owner decisions

1. **Where the skip test runs.** *Recommended: on the repository path where the walk meets the directory* (the
   contract above): it keeps debt-w3's protection (bytecode reached through an in-tree link is found) and P13.U10's
   intent (an ignored virtualenv met by its own path is skipped). The alternative — testing the resolved path, as
   the code effectively does today — hides the `.pyc` behind any link to an ignored directory, which is exactly
   FOLLOWUPS line 325.
2. **The spec amendment.** *Recommended: replace the two clashing sentences* as drafted (the git sentence admits
   debt-w3's `_ignored` call for unreadable directories; the symlink sentence describes the split: the bytecode walk
   follows in-tree links and skips on the repository path, the special-file walk never descends into a symlink).
   The alternative — keeping the sentences and changing the code back to not following links — would reopen
   debt-w3's hole (bytecode planted behind a link).
3. **The special-file walk.** *Recommended: leave it link-blind* (it never follows links, so a FIFO behind an
   in-tree link stays unreported); making it follow links is a separate decision with its own false-block cost.
4. **The `ci_guard.py` budget.** *Recommended: net `<= 0` lines in `ci_guard.py`* (1015 today, cap 1030 from the
   pending P13.U4 amendment), with the moved code allowed in `git_ops.py` or a new module; the alternative is a
   small positive budget, which the U4 amendment's cap would then have to absorb.
