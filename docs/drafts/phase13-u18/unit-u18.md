# P13.U18 — Wrapper-prefix argv parsing: the false blocks of the deny-only checks are lifted, the wrapper option gaps closed

Status: draft for the owner's review and freeze (2026-12-16). Spec section staged as
`docs/drafts/phase13-u18/phase-13-wrapper-argv.md` (becomes `docs/specs/phase-13-wrapper-argv.md`); acceptance file staged as
`docs/drafts/phase13-u18/acceptance/test_u18_wrapper_argv.py` (becomes `tests/acceptance/phase13/test_u18_wrapper_argv.py`);
freeze script `docs/drafts/phase13-u18/freeze-p13-wrapper-argv.sh`. Repository line references are to `f305711` (origin/main;
`shell_guard.py` is 2192 lines and `guard.py` 2419 lines there).

**Closes.**

- `docs/FOLLOWUPS.md` line ~312 (2026-12-14 debt-w1b, review round 2): "new false blocks under a scope, noticed while reworking the
  checks above to leave main's parsers untouched (not changed, deny-only wave): `xargs` with options the deep check does not know
  (`-0`, `-r`, `-n1`, `-I{}`) is refused, and a destructive `find` over a directory holding more than `max_nontest_files` non-test
  entries is refused by the write-scope view of its start points. Also refused: `bash -euo pipefail -c '<anything>'` under a policy
  or a scope (any `o`/`O` option cluster); any `TAR_OPTIONS` together with `cpio -i --no-absolute-filenames`; every
  `git config … --r*`/`--c*` argument is treated as a possible rename/copy-section."
- line ~313 (2026-12-14 debt-w1b): "two pre-existing false blocks noticed while fixing the lines above (not changed, deny-only wave):
  `env -C <dir> <cmd>` has its inner command's write targets checked against the outer cwd, so `env -C src rm app.py` under `src/**`
  is denied, and a read-only reader inside `<shell> -o <val> -c '...'` naming `.lcb` (e.g. `bash -o pipefail -c 'cat .lcb/scope.json'`)
  is denied because the whole-line read-only check cannot see into a shell script."
- the "Still open" part of line ~52 (2026-12-02 P0.U11 review of bd13643, the `_wrapper_chdir_denial` paragraph): "Still open: a value
  option inside a cluster or abbreviated (`env -iu X -C …`, `env -iuC -C …`, `env --uns X -C …`, `sudo -nu root -D …`, attached
  `env -iS'…'`); sudo `-a`/`-c` values; the `env -S` split is re-joined without quoting (`" ".join`), so a split word containing spaces
  is re-checked as two words."

P13.U12's "Not closed: line 52" paragraph and its open question 9 recommend exactly this unit: a separate unit for wrapper-prefix
argv parsing, so the shell-words unit does not grow a second argv grammar.

**Dependencies.** None on other drafts' freezes (no frozen spec sentence is amended; this unit adds a new spec file). It composes with
the P13.U12 shell-words freeze as described under "Composition with P13.U12" — the two units touch disjoint functions of
`scripts/lib/shell_guard.py`, but U12's draft acceptance file pins 17 definitions by source hash, and four of this unit's items would
need three of those pinned definitions; they are "Not closed" here for exactly that reason.

## Problem (measured on `f305711`)

Scratch repositories: a committed `.lcb-policy.json` protecting `migrations/**`; a `direct`-lane scope from
`triage --targets src/app.py --allowed-paths 'src/**' 'tests/**' ['big/**']`; a committed `big/` directory with 12 non-test `.txt`
files and 3 `.pyc` files (more than `max_nontest_files` = 10 non-test entries in total). Every command went through
`lcb.py guard --mode hook-zcode-pretool` with a Claude Code `Bash` payload.

| Command | Today (`f305711`) | Where the decision comes from |
|---|---|---|
| `bash -euo pipefail -c 'ls src'` | **deny** (false block) | `_shell_option_denial` refuses any cluster carrying `o`/`O` (shell_guard.py:1652-1660) |
| `bash -eou pipefail -c 'ls src'` | **deny** (false block) | same |
| `bash -euo pipefail -c 'rm .lcb/scope.json'` | deny (correct) | the whole-line state-mention check (the script names `.lcb`) |
| `bash -euo pipefail -c 'rm migrations/001.sql'` | deny (correct) | `_shell_option_denial`'s refusal (stays denied after the fix through the recovered script's own check) |
| `bash -o pipefail -c 'ls src'` | allow | `_shell_option_denial` already reads the spelled-out form |
| `TAR_OPTIONS=-v cpio -i --no-absolute-filenames < /dev/null` (extracting outside the repo) | **deny** (false block) | `_tar_options_env_denial` runs `_archive_absolute_member_denial(cmd, ["--extract", *words])`, fabricating an extraction for cpio whose real argv already carries `--no-absolute-filenames`; cpio never reads `TAR_OPTIONS` at all |
| `TAR_OPTIONS=--absolute-names tar -xf a.tar` (outside the repo) | deny (correct) | the same check on tar, which does read `TAR_OPTIONS` |
| `cpio -i < /dev/null` (outside the repo) | deny (correct) | cpio's own argv check |
| `find big -name '*.pyc' -delete` (`big/**` allowed) | **deny** (false block) | `_find_start_point_write_denial` charges every non-test entry under the start point (15) into `prospective_nontest`, so `check_write`'s cap (10) fires although the predicate selects 3 |
| `find big -delete` | deny (correct) | the same charge, and the traversal really deletes all 15 |
| `find migrations -name '*.pyc' -delete` | deny (correct) | the write check on a start point outside `allowed_paths` |
| `env -iu X -C src rm ../README.md` | **allow** (gap) | `_wrapper_chdir_value` stops at `X` (the cluster `-iu` hides the `-u`), so no chdir view; main's unwrap reads `-iu` as one option word and checks `X` as the command |
| `env -iuC src rm ../README.md` | deny (correct, by accident) | the cluster ends in `C`, so the chdir reader finds it — the paired spelling shows the intended view |
| `env --uns X -C src rm ../README.md` | **allow** (gap) | the abbreviated `--uns` is not in `_WRAPPER_VALUE_OPTS`, so the scan stops at `X` |
| `sudo -nu root -D src rm ../README.md` | **allow** (gap) | same, for sudo's `-n` cluster |
| `sudo -a /tmp/x -D src rm ../README.md` | **allow** (gap) | `-a` is not a known value option, so `-D`'s value `/tmp/x`... the scan misreads the argv and loses the chdir |
| `env -S 'rm "migrations/a b.sql"'` | deny (correct, by accident) | the re-join happens to keep the quotes for this shape; the gap is the re-join rule itself |
| `env -C src rm app.py` | deny (false block) | **main's own** `_unwrap_command` consumes `-C src` and checks `rm app.py` from the outer cwd |
| `bash -o pipefail -c 'cat .lcb/scope.json'` | deny (false block) | **main's own** whole-line state-mention check, which cannot see into the script |
| `xargs -0 cat < /dev/null`, `xargs -r -n1 echo hi`, `xargs -I{} echo {}` | deny (false block) | the unknown-option refusal inside `_lcb_state_segment_denial` |
| `git config --get user.name`, `--remove-section`, `--replace-all`, `--remove`, `--replace` | allow | the abbrev denial fires only for genuine prefixes of `--rename-section`/`--copy-section`, which git resolves the same way |

## Contract

The normative text is the staged spec section (`phase-13-wrapper-argv.md`, P13.U18). In short:

1. **No new allow of anything main denies for a real write.** Every change lives in the debt-w1b deny-only functions
   (`_shell_option_denial`, `_wrapper_chdir_denial`, `_wrapper_chdir_value`, `_wrapper_inner_line`, `_tar_options_env_denial`,
   `_exported_tar_options_denial`, `_find_start_point_write_denial`) or in new definitions they call. Main's own flow —
   `_unwrap_command`, `_PREFIX_CMDS`, `_extract_shell_write_targets`, `_lcb_state_segment_denial`, `_command_is_read_only`,
   `_mentions_lcb_state`, `_archive_destination`, `_stop_lane_denial`, `_archive_absolute_member_denial`'s cpio branch and the head of
   `_check_run_command` — is untouched (the P13.U12 pin list; see "Composition with P13.U12"). A lifted false block is an allow only
   where main itself allows and every real-write denial is reproduced by the new reading; the acceptance file pins each lifted false
   block next to a paired true block that must stay denied.
2. **`bash` reads an `o`/`O` cluster exactly.** `_shell_option_denial` reads a short cluster carrying `o`/`O` as bash reads it: an
   `o`/`O` that ends the cluster takes the next word as its value; an `o`/`O` inside the cluster makes the rest of the cluster its
   value (`bash -eou pipefail` is `-e`, `-o u`, then `pipefail` is an ordinary word). The script position is then located exactly as
   the spelled-out form already locates it (`-c` making the first non-option word after all options and their values the script),
   and the recovered script goes through main's own `_check_run_command` (the `_recurse_script` path the function already uses). A
   cluster the reader still cannot read exactly keeps today's refusal (fail closed), and the refusal stays for `+o`/`+O` forms only
   where the value cannot be located. Without a scope and a policy, main's result stands (unchanged).
3. **`TAR_OPTIONS` is consulted only for the tools that read it.** `_tar_options_env_denial` and `_exported_tar_options_denial` apply
   to `tar`/`bsdtar`/`gtar` only; `cpio` never reads `TAR_OPTIONS`, so a `TAR_OPTIONS` assignment or `env TAR_OPTIONS=...` prefix
   before a cpio extraction no longer denies it. cpio's own argv check (`cpio -i` without `--no-absolute-filenames`) is unchanged,
   as is the tar member check for a `TAR_OPTIONS` value carrying `-P`/`--absolute-names`/`--transform`/`--xform`/`-s`.
4. **A `find` start point is charged for what its predicate can select.** `_find_start_point_write_denial` counts into
   `prospective_nontest` only the entries under a directory start point that the traversal's `-name`/`-iname` patterns can match
   (fnmatch on the basename, several patterns ANDed as find does, a negated `-not -name`/`! -name` excluding its matches); a
   start point with no narrowing pattern keeps today's charge (every entry — the traversal can delete them all). The write check on
   each entry, the symlink own-path check, the work-budget charge per checked entry and the glob/dynamic refusals are unchanged. A
   pattern the reader cannot evaluate exactly (an expansion, an unreadable form) keeps today's full charge (fail closed: the cap, not
   the guard's sight, is the limit being lifted).
5. **The wrapper readers know clusters, abbreviations, `sudo -a`/`-c` and the `env -S` quoting.** `_wrapper_chdir_value` and
   `_wrapper_inner_line` (and `_WRAPPER_VALUE_OPTS`) read a short cluster as the tool reads it (a value-option letter inside a
   cluster takes the rest of the cluster as its value when the cluster continues, else the next word: `env -iu X` is `-i`, `-u X`;
   `env -iuC src` is `-i`, `-u C`... no — `env -iuC src` is `-i`, `-u` with value `C`? no: `-uC` inside one cluster means `-u` with
   the attached value `C`, and `src` is the next word — the chdir letter `C` attached to a value option's cluster is the value, not
   a chdir; the reader resolves it exactly as env does and only then looks for a chdir), unambiguous long abbreviations
   (`--uns` for `--unset`, `--chd` for `--chdir`), `sudo -a`/`-c` as value options, and the `env -S` split re-parsed keeping its
   quoting (a quoted word inside the split string stays one word through the re-check). Everything the readers still cannot read
   exactly keeps today's behaviour: under a scope or a policy the chdir value is refused (fail closed), never guessed.
6. **Line budgets.** `scripts/lib/guard.py` is not touched and stays `<= 2433` lines (2419 on `f305711`; pinned by
   `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py:433` and `test_u4_host_conformance_and_pack.py:328`).
   `scripts/lib/shell_guard.py` has no frozen cap; this unit states one: **`<= 2312` lines** (2192 on `f305711` plus at most 120 net
   lines for the four argv readers' exactness and their shared helpers), pinned by the acceptance file so the implementing session
   cannot grow it silently.

## Composition with P13.U12

P13.U12's draft acceptance file pins 17 top-level definitions of `shell_guard.py` by source hash and the head of `_check_run_command`
(its first 283 lines) byte-identical, and allows itself only additions immediately before `_check_run_command`'s final `return None`.
This unit touches none of those definitions: its functions (`_shell_option_denial`, `_wrapper_chdir_denial`, `_wrapper_chdir_value`,
`_wrapper_inner_line`, `_wrapper_chdir_cwds`, `_tar_options_env_denial`, `_exported_tar_options_denial`,
`_find_start_point_write_denial`, `_XARGS_VALUE_OPTS`, `_WRAPPER_VALUE_OPTS`, `_recurse_script`, `_budget_charge`) are all outside
U12's pin list. If both freeze, in either order:

- **U12 first, U18 second:** U18's implementing session edits unpinned functions only; U12's hashes still match; U12's
  `_shell_word_denial` call before the final `return None` is an addition U18 does not disturb. The two units' additions compose as
  independent denials: whichever fires first denies, and each leaves the other's inputs alone (U12's reader feeds main a rewritten
  line; U18's readers feed main the recovered script and the chdir view — both through main's own `_check_run_command`).
- **U18 first, U12 second:** U12's pin hashes are measured on the tree as U18 left it, so they match by construction (U12's draft
  hashes were measured on `52fece5`; its freeze script re-checks them against the tree it runs on, and its implementing session
  re-measures). U12's "one call before the final return" is unaffected by U18's edits inside the w1b functions.

Four items of the two FOLLOWUPS lines are **not closed** by this unit because lifting them needs a pinned definition (or main's own
flow), which U12's draft pins and this unit may not touch:

1. `env -C src rm app.py` under `src/**` (line ~313): main's `_unwrap_command` consumes `-C src` and checks the inner command from
   the outer cwd, so the deny is main's own; the deny-only chdir view can only add denials, never lift one. Lifting it needs the
   inner command checked from the changed directory *instead of* the outer cwd — a change to main's unwrap flow
   (`_check_run_command`'s pinned head) and to `_unwrap_command`/`_PREFIX_CMDS`. Left open; the paired `env -C src rm ../README.md`
   (escaping write) keeps today's denial.
2. `bash -o pipefail -c 'cat .lcb/scope.json'` (line ~313): the deny comes from the whole-line state-mention check at the top of
   `_check_run_command` (inside U12's pinned head), which cannot see into the script. The spelled-out `-o pipefail` form is already
   recovered by `_shell_option_denial`, but that runs *after* the whole-line check. Lifting it needs the whole-line check to run the
   script recovery first — an edit inside the pinned head. Left open; the paired `bash -o pipefail -c 'rm .lcb/scope.json'` keeps
   today's denial.
3. `xargs -0`, `-r`, `-n1`, `-I{}` (line ~312): the unknown-option refusal lives inside `_lcb_state_segment_denial`
   (shell_guard.py:1234-1245), which U12 pins byte-identical. Adding the four options to `_XARGS_VALUE_OPTS` (unpinned) is not
   enough: the refusal reads `a not in _XARGS_VALUE_OPTS` inside the pinned function, so the set it consults must change there.
   Left open; the paired `xargs -0 rm` (a removal command on stdin paths) keeps today's denial through the same function's
   `_xargs_command` branch.
4. `git config … --r*`/`--c*` (line ~312): measured on `f305711`, no benign spelling is denied — the abbrev denial fires only for
   words that are genuine prefixes of `--rename-section`/`--copy-section`, and git resolves those prefixes the same way
   (`--remove-section`, `--replace-all`, `--remove`, `--replace` and every `--get*`/`--list`/`--file` shape are allowed). The
   review note describes the *treatment* (every `--r*`/`--c*` argument is read as a possible section verb), not an observable false
   block, so there is nothing to lift and no acceptance item to pin. Left open with that measurement.

## May touch

`scripts/lib/shell_guard.py` (only `_shell_option_denial`, `_wrapper_chdir_denial`, `_wrapper_chdir_value`, `_wrapper_inner_line`,
`_WRAPPER_VALUE_OPTS`, `_tar_options_env_denial`, `_exported_tar_options_denial`, `_find_start_point_write_denial`, `_recurse_script`
and new definitions they call; the file stays `<= 2312` lines), `tests/unit/test_debt_w1ba.py` (new cases beside the w1b pins; the
existing `_run` tests keep their assertions — the lifted false blocks are pinned there as refusals, so those cases change where this
contract changes the behaviour they pin, listed in the implementing session's commit body), new `tests/unit/test_wrapper_argv.py`
(the argv readers' grammar cases), `docs/FOLLOWUPS.md` (resolve lines ~312, ~313 and the still-open part of ~52; add one dated line
per Not-closed item above), `docs/PROGRESS.md`. Not touched: `scripts/lib/guard.py`, `_unwrap_command`, `_PREFIX_CMDS`,
`_lcb_state_segment_denial`, `_command_is_read_only`, `_mentions_lcb_state`, `_extract_shell_write_targets`, `_archive_destination`,
`_stop_lane_denial`, `_archive_absolute_member_denial`, the head of `_check_run_command` (the P13.U12 pin list), the schemas.

## Acceptance

`tests/acceptance/phase13/test_u18_wrapper_argv.py`, 18 items, all through `guard --mode hook-zcode-pretool` as a subprocess on one
synthetic repo shape (a `direct`-lane scope with `src/**`, `tests/**`, `big/**` allowed and `migrations/**` policy-protected; `big/`
holds 12 non-test `.txt` and 3 `.pyc` files; built with `p13_helpers`):

| Test | Kind | Checks |
|---|---|---|
| `test_a_benign_script_under_an_o_cluster_is_allowed` | RED | `bash -euo pipefail -c 'ls src'` and `bash -eo pipefail -c 'cat src/app.py'`: allow |
| `test_a_state_deleting_script_under_an_o_cluster_stays_denied` | paired | `bash -euo pipefail -c 'rm .lcb/scope.json'`: deny, the reason names LCB state |
| `test_a_protected_write_under_an_o_cluster_stays_denied` | paired | `bash -euo pipefail -c 'rm migrations/001.sql'`: deny |
| `test_an_o_cluster_mid_word_value_is_read_as_bash_reads_it` | RED | `bash -eou pipefail -c 'ls src'`: allow (the rest of the cluster is the `-o` value) |
| `test_tar_options_with_cpio_no_absolute_filenames_is_allowed` | RED | `cd <outside> && TAR_OPTIONS=-v cpio -i --no-absolute-filenames < /dev/null`: allow (cpio never reads `TAR_OPTIONS`) |
| `test_tar_options_with_an_absolute_names_tar_stays_denied` | paired | `cd <outside> && TAR_OPTIONS=--absolute-names tar -xf a.tar`: deny, the reason names `TAR_OPTIONS` |
| `test_cpio_without_no_absolute_filenames_stays_denied` | control | cpio's own argv check unchanged, with and without a `TAR_OPTIONS` prefix |
| `test_a_narrow_find_predicate_over_a_big_directory_is_allowed` | RED | `find big -name '*.pyc' -delete` (`big/**` allowed): allow (3 selected, not 15 charged) |
| `test_a_bare_find_over_a_big_directory_stays_denied` | paired | `find big -delete`: deny by the cap (the literal `rm` of the same files is denied by the same cap) |
| `test_a_find_over_a_protected_directory_stays_denied` | paired | `find migrations -name '*.pyc' -delete`: deny (outside `allowed_paths`) |
| `test_a_value_option_inside_a_cluster_or_abbreviated_is_read` | RED | `env -iu X -C src rm ../README.md`, `env -iuC src rm ../README.md`, `env --uns X -C src rm ../README.md`, `sudo -nu root -D src rm ../README.md`: deny (the chdir view is recovered) |
| `test_the_spelled_out_wrapper_forms_keep_today_s_denial` | control | `env -u X -C src rm ../README.md`, `env -C src rm ../README.md`: deny, unchanged |
| `test_an_in_scope_wrapper_chdir_stays_allowed` | control | `env -C src cat app.py`: allow (no over-blocking) |
| `test_sudo_a_and_c_values_are_skipped` | RED | `sudo -a /tmp/x -D src rm ../README.md`, `sudo -c 'x' -D src rm ../README.md`: deny |
| `test_env_s_quoting_is_kept_through_the_re_parse` | RED | `env -S 'rm "migrations/a b.sql"'`: deny, the reason names the one protected path |
| `test_main_s_own_denials_are_unchanged` | control | six main decisions (protected write, state deletion, in-scope write, reads, `bash -c`, spelled-out `-o pipefail`) byte for byte |
| `test_guard_py_stays_within_its_line_cap` | control | `guard.py <= 2433` lines (untouched) |
| `test_shell_guard_py_stays_within_its_line_budget` | control | `shell_guard.py <= 2312` lines (the unit's stated budget) |

## Evidence (RED on `f305711`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not committed),
`TMPDIR=/var/tmp/lcb-glm-tmp/d3 HOME=/var/tmp/lcb-glm-tmp/d3 .venv/bin/python3 -m pytest -q -p no:cacheprovider
--basetemp=/var/tmp/lcb-glm-tmp/d3/bt18b tests/acceptance/phase13/test_u18_wrapper_argv.py` (CPython 3.14):

- **`6 failed, 12 passed in 96.49s`.** The 6 failures are exactly the planted items: the two `o`-cluster tests fail with
  `AssertionError: Blocked `bash` with a shell option cluster the guard cannot read exactly ...`, the `TAR_OPTIONS`+cpio test with
  `AssertionError: Blocked `cpio` extraction with options from TAR_OPTIONS in the environment ...`, the narrow-`find` test with
  `AssertionError: Blocked write to 'big/f3.txt': would modify 11 non-test files (cap 10) ... assert 'deny'`, and the two
  wrapper-gap tests with `AssertionError: ('env -iu X -C src rm ../README.md', '') assert 'allow' == 'deny'` (and the sudo shape) —
  today's exact observable answers. The 12 passes are the paired true blocks and the controls (the state-deleting and
  protected-write scripts under an `o` cluster, the `--absolute-names` tar, the bare and protected `find`, the spelled-out wrapper
  forms, the in-scope chdir, `env -S` quoting, main's own denials, both line budgets).
- The same run under `--junitxml` confirms no error and no other failure kind.
- Python 3.11 was not run for this draft (the changes are stdlib string/path work; the owner's freeze gate runs the suite on both).

## Known limits

- **The four Not-closed items** (under "Composition with P13.U12"): `env -C src rm app.py`, `bash -o pipefail -c 'cat .lcb/...'`,
  `xargs -0/-r/-n1/-I{}` and the `git config` abbreviations stay as they are on main, each for the reason stated there; one
  FOLLOWUPS line each at implementation time.
- **The find predicate reading covers `-name`/`-iname` only** (fnmatch on the basename, ANDed, `-not`/`!` exclusion): a traversal
  using `-path`, `-regex`, `-newer` or any other narrowing primary keeps today's full charge (fail closed), as does a pattern the
  reader cannot evaluate. The charge is a cap, not a write check: every entry still goes through `check_write`.
- **The wrapper readers are still readers, not the tools**: an argv shape env/sudo themselves reject (an ambiguous abbreviation, a
  lone `-`) keeps today's behaviour — under a scope or a policy the chdir value is refused, never guessed; without either, main's
  result stands.
- **`env -S` re-parsing approximates env's own split** (quotes and escapes, as `shlex.split` reads them): a string env splits
  differently (a `\t`-separated word, for example) is refused under a scope or a policy, exactly as today's unreadable strings are.
- **Runtime**: the acceptance file runs 25 hook subprocesses (about 95 s single-process); the Stop hook runs it once P13.U18 is
  ticked, beside the other phase-13 files.

## Owner decisions

1. **The `o`/`O` cluster rule.** *Recommended: read it exactly as bash does* (an `o`/`O` ending the cluster takes the next word; an
   `o`/`O` inside the cluster takes the rest of the cluster as its value), keeping today's refusal only for shapes the reader
   cannot finish. The alternative — keep refusing every `o`/`O` cluster — leaves `bash -euo pipefail -c` (the most common
   shellcheck-recommended invocation) blocked under every scope.
2. **The `TAR_OPTIONS` scope.** *Recommended: tar/bsdtar/gtar only* (cpio does not read the variable; measured against cpio's own
   man page and the GNU tar manual). The alternative — keep checking cpio — preserves a denial for a command that cannot do what
   the denial says it might.
3. **The find charge.** *Recommended: charge what `-name`/`-iname` can select* (fnmatch, ANDed, `-not`/`!`), full charge otherwise.
   The alternative — charge only the entries older than the predicate's semantics in every case (a full find-expression evaluator) —
   is a parser of its own and belongs to a shell-words unit, not this one.
4. **The wrapper readers' grammar.** *Recommended: clusters, unambiguous long abbreviations, `sudo -a`/`-c`, and the `env -S`
   quoting, exactly as env and sudo read them, refusing what cannot be finished*. The alternative — a fixed table of known-benign
   spellings — is what debt-w1b had and is exactly what produced these gaps.
5. **The `shell_guard.py` budget.** *Recommended: `<= 2312`* (2192 + 120 net; the four readers' exactness plus shared helpers; the
   measured prototype space for cluster/abbreviation reading is about 60 lines, the find predicate charge about 25, the rest is
   docstring and tests' shared helpers). The alternative — no stated budget — is what let the file grow to 2192 lines without a
   decision.
6. **The Not-closed items.** *Recommended: leave all four* (each needs a P13.U12-pinned definition or main's own flow; the owner
   can fold them into a U12-pin amendment or a later main-flow unit). The alternative — amend U12's pin list in this unit's freeze —
   couples the two units' freezes and is the owner's call, not the drafter's.
