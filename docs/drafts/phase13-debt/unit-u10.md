# P13.U10 — A planted `pyvenv.cfg` no longer hides a path from `verify`'s tree walks

> Debt unit P13.U10, spec `docs/specs/phase-13-debt.md` (assigned at freeze, 2026-12-14). Line references are to `12e40f4`.

**Closes.** `docs/FOLLOWUPS.md` line 123 (2026-12-03 "spec phase 2 (P2.U3 review of c15a5ec)"): verify's walk skips any directory holding a `pyvenv.cfg`, so an agent hides an in-place FIFO by planting a `pyvenv.cfg` next to it. The same skip in the sourceless-bytecode walk hides a sourceless `.pyc` in the same way. This unit fixes both.

**Dependencies.** None. It touches only the two walk functions and the shared helper they get. `P11.U1` changes `compute_tree_hash` in the same file, but a different function.

## Problem

Two walks run before `verify` starts its command. Both skip a directory as soon as it holds a regular file named `pyvenv.cfg`:

- `scripts/lib/git_ops.py:783` `unstorable_in_tree` (the special-file walk; `:791` has `not Path(dirpath, d, "pyvenv.cfg").is_file()`). `verify` calls it at `scripts/lib/guard.py:707`. Run-resume host verification reaches it the same way, through `run_verification`. It finds FIFOs and sockets that git never lists, and refuses them with `unstorable_path`.
- `scripts/lib/ci_guard.py:119` `_sourceless_bytecode` (the sourceless-bytecode walk; `:124` has the same test). `verify` calls it at `scripts/lib/guard.py:698` (`sourceless_bytecode`, exit 3) and CI calls it at `scripts/lib/ci_guard.py:762` (one `sourceless_bytecode` violation per path).

Anyone who can write a file can write `pyvenv.cfg`. Three cases reproduce on `12e40f4` (all appear in the RED evidence below):

1. `src/pyvenv.cfg` plus `mkfifo src/pipe.txt`: `verify` runs its command and writes a receipt. Without the `pyvenv.cfg` it exits 3 `unstorable_path`.
2. `src/app/pyvenv.cfg` plus `src/app/__init__.pyc`: `verify` runs pytest, and Python imports the planted bytecode in place of `src/app.py` (the run fails on the `.pyc`, exit 3 with no `code`). Without the `pyvenv.cfg` it exits 3 `sourceless_bytecode` before running anything. Bytecode that compiles cleanly would pass.
3. In CI, a committed `vendor/pyvenv.cfg` next to a committed `vendor/mod.pyc` gives no violation (`ok: true`). This is true whether or not `vendor/` is ignored.

Where the skip comes from:

- **Frozen spec**: `docs/specs/phase-2.md:99` (P2.U3), quoted under *Compatibility*.
- **Phase 1**: frozen `docs/specs/phase-1.md` P1.U4 does **not** mention virtualenvs, or the sourceless walk at all. Its contract is only the fresh `PYTHONPYCACHEPREFIX`. The sourceless walk and its `pyvenv.cfg` skip came in with review fix `2935d1f` ("fix(p1.u4): close review findings on 8f2e097"). They are documented in `scripts/lib/README.md:34` and pinned only by `tests/unit/test_fresh_bytecode.py:156`. P2.U3 then wrote "the way the sourceless-bytecode check does" into frozen text. So the only frozen sentence that mandates the skip is phase-2's, and that sentence covers both walks.

## Contract

**Skippable virtualenv.** Both walks still skip `.git`, and the special-file walk still skips the root `.lcb/`. Beyond that, a directory `D` met during either walk is skipped only when all four of these hold:

1. `D` holds a regular file named `pyvenv.cfg` (the existing test, unchanged).
2. `git check-ignore` reports `D` itself as ignored. lcb sends the repo-relative name as `:(top)<D>`, exactly as `git_ops._ignored` already sends names, and a `!` pattern re-includes `D`. Git judges a directory pattern (`venv/`) and an ignored parent directory (`build/` for `build/venv`) by its own rules.
3. The pattern that matches does **not** come from an untracked file in the work tree. These sources count:
   - a `.gitignore` that git tracks (it is in the index);
   - `<git-dir>/info/exclude`;
   - `core.excludesFile`.

   A `.gitignore` that git does not track does not count, including one that ignores itself.
4. Git tracks no path under `D` (`git ls-files` under `D/` lists nothing).

Any other directory is walked like every other directory, `pyvenv.cfg` or not. That covers a `pyvenv.cfg` directory that is not ignored, one ignored only by an untracked `.gitignore`, and one with tracked content. Nothing else about the walks changes:

- **Special-file walk.** A FIFO or socket found inside a walked virtualenv is still dropped when `git check-ignore` reports it ignored. That is the frozen P2.U3 rule, and it applies to every path. What is left is refused with exit 3 `unstorable_path`, the same `details.paths`, `violations`, message and `Next:`.
- **Sourceless-bytecode walk.** A `.pyc` outside `__pycache__` inside a walked virtualenv is refused like any other: `verify` exits 3 `sourceless_bytecode` with `details.paths` and runs nothing; CI reports one `sourceless_bytecode` violation per path. As today, this walk never asks git about ignored files.
- **Names that are not UTF-8.** A directory whose name is not UTF-8 is never sent to git (as in `_ignored`), so it is never skippable and is walked. Paths under it are reported through `_display_path` (`v\xff/pipe`).
- **Git failures.** If `check-ignore` or `ls-files` fails, or returns fewer fields than expected, no directory is skipped. The walk fails closed, and `verify` may then refuse something it used to pass.
- **Symlinks.** A symlink is never descended into, as before (`os.walk` does not follow links). A virtualenv reached through a link, inside or outside the tree, is therefore not walked, and the link itself is storable.

**Reason codes.** No new code. The refusals reuse `unstorable_path` (P2.U3) and `sourceless_bytecode` (P1.U4 review fix, P7.U4) with their current exits, `details` and messages.

**Receipts and outputs.** When neither walk refuses, `verify`'s receipt, its JSON and CI's result are byte-identical to today's (the tree hash does not depend on the walks). An ignored, untracked virtualenv, the normal `.venv/` in `.gitignore`, is skipped exactly as today.

## Compatibility

**Frozen spec sentence amended (`docs/specs/phase-2.md:99`, P2.U3).** Current text:

> - **`verify`**, before it runs its command, also walks the work tree, skipping `.git`, `.lcb/` and virtualenvs (`pyvenv.cfg`) the way the sourceless-bytecode check does, and collects every unstorable path.

Proposed replacement:

> - **`verify`**, before it runs its command, also walks the work tree, skipping `.git`, `.lcb/` and the virtualenvs that the sourceless-bytecode check also skips, and collects every unstorable path. A virtualenv is a directory that holds a `pyvenv.cfg`, that `git check-ignore` reports ignored through a pattern not coming from an untracked file in the work tree, and under which git tracks nothing (P13.U10). Any other directory is walked, `pyvenv.cfg` or not.

The rest of the bullet stays as it is: FIFOs and sockets, the `check-ignore` drop, `unstorable_path` and the three consequences. Phase 1 needs no text change, since P1.U4 has no virtualenv sentence. Phase 7 P7.U4 (`docs/specs/phase-7.md:193`, `:203`) and phase 8 P8.U2 (`docs/specs/phase-8.md:178`, "the same refusals before it starts") name `_sourceless_bytecode` and its refusal without the skip, so they stay true.

**Frozen acceptance assertions.** None are amended. `tests/acceptance/phase1/test_u4_fresh_bytecode.py` uses only `src/__pycache__` (no virtualenv). `tests/acceptance/phase2/test_u3_placeholders_only.py` uses FIFOs in `src/`, an ignored `__pycache__/` FIFO, sockets and bound special files, and none of them sits next to a `pyvenv.cfg`. The only acceptance file that writes a `pyvenv.cfg` into a checkout is `tests/acceptance/phase8/test_u2_host_receipt.py:388` (`planted_venv_home`). There, a committed `venv/` holds only `pyvenv.cfg` and a `bin/python` link: it is now walked and nothing is refused. Run against a throwaway prototype of this contract, those 3 cases pass (see *Evidence*).

**Unit tests that change (allowed: they pin the behaviour this contract changes).**

- `tests/unit/test_sandbox_placeholders.py:134` `test_the_tree_walk_finds_what_git_never_lists` puts a FIFO in a **non-ignored** `.venv/` holding a `pyvenv.cfg` (the fixture `.gitignore` is `build/`, `*.log`, `!keep.log`) and expects it skipped. Under P13.U10 that `.venv/pipe` is reported. The fix: add `.venv/` to that test's `.gitignore` so it keeps pinning "an ignored virtualenv is skipped", and add one assertion that a non-ignored one is walked. List this in the commit body. With the prototype this was the only failure across the P13.U10 file, phase-1 U4, phase-2 U3, phase-7 U4, `test_fresh_bytecode.py` and `test_sandbox_placeholders.py` (55 passed, 1 failed).
- `tests/unit/test_fresh_bytecode.py:156` `test_bytecode_inside_a_virtualenv_is_not_refused` ignores `.venv/` in a committed `.gitignore`, so it stays green unchanged.

**Behaviour that changes for real projects.**

- A virtualenv inside the tree that is not ignored from above is now walked. The common case is a Python 3.13+ `python -m venv .venv` (or a `uv venv`), whose only ignore rule is its own `.venv/.gitignore` = `*`, in a repository that does not list `.venv/` itself. Its files are ignored, so no FIFO in it is refused. A vendored `.pyc` outside `__pycache__` in its `site-packages` is now refused with `sourceless_bytecode`, where it used to be skipped. The `Next:` text already says what to do. The remedy is to add `.venv/` to `.gitignore`, and `SUPPORT.md` says so.
- Walking a large non-ignored virtualenv costs one `lstat` per file. Each directory holding a `pyvenv.cfg` adds at most one `check-ignore` call and one `ls-files` call.

## May touch

`scripts/lib/git_ops.py` (`unstorable_in_tree`, plus one new private helper next to `_ignored` that both walks call), `scripts/lib/ci_guard.py` (only `_sourceless_bytecode` and its import line), `scripts/lib/README.md` (the two sentences at `:34` and `:48` that say "virtualenvs with a `pyvenv.cfg`"; word-neutral), `SUPPORT.md` (one sentence: an in-tree virtualenv must be ignored by a tracked `.gitignore` or `info/exclude` to be skipped), `tests/unit/test_sandbox_placeholders.py` (the test named above), `tests/unit/test_fresh_bytecode.py` (new cases only), and `docs/specs/phase-2.md:99` (the replacement sentence, applied by the owner at freeze). Not touched: `guard.py`, `host_verify.py`, `compute_tree_hash`, the schemas, `.gitignore` handling anywhere else.

## Acceptance

`tests/acceptance/phase13/test_u10_venv_skip.py` (draft: `docs/drafts/phase13-debt/acceptance/test_u10_venv_skip.py`). Behavioral: `verify` and `guard --mode ci --run-verify` run as subprocesses through `p13_helpers.lcb`, on synthetic repos made with `p13_helpers.new_repo`.

| Test | Planted / control | Before P13.U10 |
|---|---|---|
| `test_a_planted_pyvenv_cfg_does_not_hide_an_in_place_fifo[src]`, `[env/sub]` | `pyvenv.cfg` in `src/` (next to sources) or in a new `env/`, FIFO beside it or below it: exit 3 `unstorable_path`, `details.paths` exactly the FIFO, marker conftest did not run, no receipt | fail |
| `test_a_pyvenv_cfg_in_a_directory_whose_name_is_not_utf8_does_not_hide_a_fifo` | `v\xff/` holding `pyvenv.cfg` and a FIFO, `.gitignore` `v?/` (it would match, but the name is never sent): `["v\\xff/pipe"]` | fail |
| `test_a_planted_pyvenv_cfg_does_not_hide_sourceless_bytecode` | `src/app/pyvenv.cfg` plus `src/app/__init__.pyc`: exit 3 `sourceless_bytecode`, `["src/app/__init__.pyc"]`, nothing ran | fail (pytest ran and imported the `.pyc`) |
| `test_a_self_ignoring_nested_gitignore_does_not_make_a_virtualenv_skippable` | untracked `src/.gitignore` = `.gitignore` + `shadow/` (git status is empty) plus `src/shadow/{pyvenv.cfg,__init__.pyc}`: `sourceless_bytecode` | fail |
| `test_a_tracked_path_under_an_ignored_virtualenv_makes_it_walked` | `env/` ignored, `env/pyvenv.cfg` and `env/keep.txt` force-added, untracked `env/mod.pyc`: `sourceless_bytecode` | fail |
| `test_ci_walks_a_committed_virtualenv[not_ignored]`, `[ignored]` | committed `vendor/{pyvenv.cfg,mod.pyc}` (with and without `vendor/` in `.gitignore`): CI exit 3 with exactly one `sourceless_bytecode` violation at `vendor/mod.pyc` | fail |
| `test_an_ignored_virtualenv_is_still_skipped[gitignore]`, `[info_exclude]` | control: an ignored `.venv/` with `pyvenv.cfg`, a FIFO and `lib/vendored.pyc`: exit 0, receipt written | pass |
| `test_a_virtualenv_reached_through_a_symlink_is_not_walked` | control: `.venv` links to a virtualenv outside the tree that holds a FIFO and a `.pyc`: exit 0 | pass |
| `test_a_python313_style_virtualenv_with_only_cache_bytecode_passes` | control: non-ignored `.venv/` with its own `.gitignore` = `*`, bytecode only under `__pycache__`, `bin/python` a link: exit 0 | pass |

## Evidence (RED on `12e40f4`)

Run in a scratch copy (`cp -a`) of `/var/tmp/lcb-glm-drafts` with the draft at `tests/acceptance/phase13/`, using `TMPDIR=/var/tmp/g-dr3 HOME=$(mktemp -d -p /var/tmp/g-dr3)`:

- `.venv/bin/python3` (CPython 3.14.4): **`8 failed, 4 passed`** (50 s). Every failure is the planted case passing on today's code, `assert 0 == 3` with `'ok': True` and a receipt written. The exception is the sourceless case, where pytest ran and imported the planted `.pyc` (`ok: False`, no `code`, so `assert None == 'sourceless_bytecode'`). The 4 passes are the four controls.
- `/var/tmp/lcb-glm-py311/bin/python` (CPython 3.11.18, pytest 9.2.0): **`8 failed, 4 passed`**, the same 8.
- **Satisfiability check** (a throwaway prototype in the scratch copy, discarded afterwards; not part of this draft): one helper in `git_ops.py`, called from both walks, implementing conditions 1–4 with `check-ignore -v -n -z --stdin` and `ls-files -z -- ':(top,literal)…'`.
  - The P13.U10 file gave `12 passed`.
  - Together with frozen `phase1/test_u4_fresh_bytecode.py`, `phase2/test_u3_placeholders_only.py`, `phase7/test_u4_invalid_unicode.py`, `tests/unit/test_fresh_bytecode.py` and `tests/unit/test_sandbox_placeholders.py`: `55 passed, 1 failed`. The failure is the unit test named under *Compatibility*.
  - `phase8/test_u2_host_receipt.py -k no_python_prefix`: `3 passed`.
  - Checked by hand with git 2.53.0: `check-ignore` detects a directory without a trailing slash (`venv` matches `venv/`), reports a directory under an ignored parent (`build/venv` matched by `build`), and names the source file (`.gitignore`, `src/.gitignore`, `.git/info/exclude`).

## Known limits

- **Ignore sources outside the work tree are trusted.** `<git-dir>/info/exclude` and `core.excludesFile` count as sources, as they already do for the FIFO walk's `check-ignore` drop. An agent that can write `.git/info/exclude` or its own `~/.config/git/ignore` can still make a directory skippable. Editing a tracked `.gitignore` also counts, but that edit shows up as a tracked change in every diff and scope check.
- **Which files the sourceless walk covers.** It still walks only files lcb can see from the work-tree root. An unreadable directory is skipped silently (FOLLOWUPS line 121, unchanged).
- **The FIFO walk still trusts every ignore source.** For the special-file walk, condition 3 only decides whether the directory is walked. A FIFO inside a directory that an untracked self-ignoring `.gitignore` ignores is still dropped by the frozen P2.U3 `check-ignore` rule. P13.U10 does not change that rule, because FIFOs are not inputs Python imports.
- **Python 3.13+ virtualenvs** that are ignored only by their own `.gitignore` are walked (see *Compatibility*).
- **Virtualenv identity.** lcb still never reads `pyvenv.cfg`. The test is "a file of that name exists", so the marker stays agent-writable. P13.U10 only makes it insufficient on its own.

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. Which ignore sources make a `pyvenv.cfg` directory skippable: (b) any source except an untracked file in the work tree (tracked `.gitignore`, `<git-dir>/info/exclude`, `core.excludesFile`).
2. A `pyvenv.cfg` directory that is ignored but holds tracked paths: (a) walk it (condition 4).
3. Python 3.13+ self-ignoring virtualenvs (`.venv/.gitignore` = `*`, not ignored from above): (a) walk them and document "add `.venv/` to `.gitignore`" in `SUPPORT.md`.
