# Phase 13 wrapper argv — the deny-only checks read wrapper and shell argv exactly

Status: **frozen** (2026-12-16). One debt unit, `P13.U18`, that closes the false-block half of
`docs/FOLLOWUPS.md` lines ~312 and ~313 and the still-open wrapper-option part of line ~52 (line
numbers as of `f305711`). It is numbered in Phase 13 because the Stop hook and CI run only
`P<n>.U<k>` units; it is not F11 work. The rules of `docs/specs/phase-13.md` and `CLAUDE.md` apply
unchanged: one unit per session; the unit is done when its acceptance file passes and the Stop hook
is clean; then one commit `feat(p13.u18): ...` that ticks its line in `docs/PROGRESS.md` under
`## Phase 13 wrapper argv (docs/specs/phase-13-wrapper-argv.md)`. It amends no frozen spec sentence
and depends on no other draft's freeze; it composes with the P13.U12 shell-words freeze in either
order (the two units touch disjoint functions of `scripts/lib/shell_guard.py`; see the unit draft's
"Composition with P13.U12").

The section below is normative. The full draft (problem with measurements, RED evidence, known
limits, the open questions and the owner's answers) is `docs/drafts/phase13-u18/unit-u18.md`. The
draft is background, not frozen: where the draft and this file differ, this file decides, and the
implementing session never edits the draft.

## Units

### P13.U18 — Wrapper-prefix argv parsing: the false blocks of the deny-only checks are lifted, the wrapper option gaps closed

**Closes.** `docs/FOLLOWUPS.md` line ~312 (debt-w1b review round 2): `xargs` with options the deep
check does not know is refused; a destructive `find` over a directory holding more than
`max_nontest_files` non-test entries is refused by the write-scope view of its start points;
`bash -euo pipefail -c '<anything>'` under a policy or a scope (any `o`/`O` option cluster); any
`TAR_OPTIONS` together with `cpio -i --no-absolute-filenames`; every `git config … --r*`/`--c*`
argument treated as a possible rename/copy-section. Line ~313 (debt-w1b): `env -C <dir> <cmd>` has
its inner command's write targets checked against the outer cwd (`env -C src rm app.py` under
`src/**` denied); a read-only reader inside `<shell> -o <val> -c '...'` naming `.lcb` denied. And
the still-open wrapper-option part of line ~52: a value option inside a cluster or abbreviated
(`env -iu X -C …`), `sudo -a`/`-c` values, the `env -S` split re-joined without quoting.

**Contract.**

- **No new allow of anything main denies for a real write.** Every change lives in the debt-w1b
  deny-only functions (`_shell_option_denial`, `_wrapper_chdir_denial`, `_wrapper_chdir_value`,
  `_wrapper_inner_line`, `_tar_options_env_denial`, `_exported_tar_options_denial`,
  `_find_start_point_write_denial`) or in new definitions they call; main's own flow —
  `_unwrap_command`, `_PREFIX_CMDS`, `_extract_shell_write_targets`,
  `_lcb_state_segment_denial`, `_command_is_read_only`, `_mentions_lcb_state`,
  `_archive_destination`, `_stop_lane_denial`, `_archive_absolute_member_denial` and the head of
  `_check_run_command` (the P13.U12 pin list) — is untouched. Each lifted false block is pinned in
  the acceptance file next to a paired true block that must stay denied.
- **`bash` reads an `o`/`O` cluster exactly — each `o`/`O` consumes the next unconsumed argv
  word, in order** (bash's `parse_shell_options`; `bash -euo pipefail` is `-e -u -o pipefail`,
  `bash -eou pipefail` is `-e -o pipefail`, `bash -oo pipefail errexit` consumes both words, and
  bash's own example is `bash -abouo emacs ignoreeof`). The script position is then located exactly
  as the spelled-out form already locates it and the recovered script goes through main's own
  checks (the existing `_recurse_script` path). **The lift is bash-only**: argv[0]'s basename must
  be `bash`; `sh` (not always bash), `zsh` (a different cluster reading) and every other shell keep
  today's refusal. A cluster the reader still cannot read exactly keeps today's refusal; without a
  scope and a policy, main's result stands.
- **`TAR_OPTIONS` is consulted only for the tools that read it** (`tar`/`bsdtar`/`gtar`); `cpio`
  never reads that variable, so a `TAR_OPTIONS` assignment or `env TAR_OPTIONS=...` prefix before a
  cpio extraction no longer denies it. cpio's own argv check and the tar member check are
  unchanged.
- **A `find` start point is charged for what its predicate can select, only for a plain AND of
  narrowing tests**: the nontest charge counts only the entries under a directory start point that
  the traversal's `-name`/`-iname` patterns can match, and only when the whole expression is an AND
  of `-name`/`-iname` tests that all come before one `-delete` — no `-o`/`-or`/`,`/`!`/`-not`/`(`/`)`/
  `-prune`/`-exec`/`-execdir`/`-ok` anywhere, and each pattern only literal characters, `*` and `?`
  (no `[`, no backslash). Anything else — no narrowing pattern, an expression outside that shape, a
  pattern the reader cannot evaluate exactly — keeps today's full charge. The write check on each
  entry, the symlink own-path check, the work budget and the glob/dynamic refusals are unchanged.
- **The wrapper readers know clusters, abbreviations, `sudo -a`/`-c`, the attached `-S` form and
  the `env -S` quoting**: `_wrapper_chdir_value` and `_wrapper_inner_line` read a short cluster as
  the tool reads it (a value-option letter inside a cluster takes the rest of the cluster as its
  attached value when the cluster continues, else the next word), unambiguous long abbreviations,
  `sudo -a`/`-c` as value options, the attached `env -iS'…'` form (main allows
  `env -iS'rm <protected>'` today — measured — and real env runs it), and the `env -S` split
  re-parsed keeping its quoting. Everything the readers still cannot read exactly is refused (fail
  closed) under a scope or a policy, never guessed.
- **Line budgets.** `scripts/lib/guard.py` is not touched and stays `<= 2433` lines (2419 on
  `f305711`; pinned by two phase-11 acceptance assertions). `scripts/lib/shell_guard.py` stays
  **`<= 2312`** lines (2192 on `f305711`; this unit's stated budget, pinned by its acceptance
  file).

**Compatibility.** Byte-identical: every command main denies (the deny-only functions only add or
re-read, and each lifted false block is an allow only where main itself allows); every decision in
no-guard mode; the spelled-out wrapper forms, cpio's own argv check, the tar member check, the
write check on every `find` entry, and the whole P13.U12 pin list (untouched definitions).
Intended changes, measured on `f305711` and pinned in the acceptance file: a benign script under an
`o`/`O` cluster is allowed (`bash -euo pipefail -c 'ls src'`, the mid-cluster `-eou` and the
double-`o` shapes included); a `TAR_OPTIONS` prefix before `cpio -i --no-absolute-filenames` is
allowed; a narrow `find` predicate over a big directory is allowed; and the wrapper spellings whose
chdir view or split string was lost are denied (`env -iu X -C src rm ../README.md`, `env --uns X -C
src rm ../README.md`, `sudo -nu root -D src rm ../README.md`, `sudo -a/-c ... -D src rm
../README.md`, and the attached `env -iS'rm <protected>'`). Not closed (each
needs a P13.U12-pinned definition or main's own flow; one FOLLOWUPS line each at implementation
time): `env -C src rm app.py` (main's unwrap checks the inner command from the outer cwd),
`bash -o pipefail -c 'cat .lcb/scope.json'` (the whole-line state check cannot see into the
script), `xargs -0/-r/-n1/-I{}` (the unknown-option refusal sits inside the pinned
`_lcb_state_segment_denial`), and the `git config` abbreviations (measured: no benign spelling is
denied on main, so there is nothing to lift).

**May touch.** `scripts/lib/shell_guard.py` (only `_shell_option_denial`, `_wrapper_chdir_denial`,
`_wrapper_chdir_value`, `_wrapper_inner_line`, `_WRAPPER_VALUE_OPTS`, `_tar_options_env_denial`,
`_exported_tar_options_denial`, `_find_start_point_write_denial`, `_recurse_script` and new
definitions they call; `<= 2312` lines), `tests/unit/test_debt_w1ba.py` (new cases beside the w1b
pins; the cases that pinned the lifted false blocks as refusals change where this contract changes
the behaviour they pin), new `tests/unit/test_wrapper_argv.py`, `docs/FOLLOWUPS.md` (resolve lines
~312, ~313 and the still-open part of ~52; one dated line per Not-closed item), `docs/PROGRESS.md`.
Not touched: `scripts/lib/guard.py`, every definition on P13.U12's pin list, the head of
`_check_run_command`, the schemas.

**Acceptance.** `tests/acceptance/phase13/test_u18_wrapper_argv.py` (23 tests: each lifted false
block RED, each paired true block denied — including the shapes a wrong cluster reading would
mis-parse, the `-co`/`-oc` shapes, the non-bash shells, and the four full-charge `find` shapes —
the spelled-out forms and main's own denials and reasons unchanged, and both line budgets).

Full detail: `docs/drafts/phase13-u18/unit-u18.md`.
