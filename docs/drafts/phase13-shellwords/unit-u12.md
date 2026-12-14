# P13.U12 — Shell-word parser: quoted redirect targets, brace ranges, `time -o`, stop-lane extraction

Status: draft for the owner's review and freeze (2026-12-14). Spec section staged as
`docs/drafts/phase13-shellwords/phase-13-shellwords.md` (becomes `docs/specs/phase-13-shellwords.md`); acceptance
file staged as `docs/drafts/phase13-shellwords/acceptance/test_u12_shell_words.py` (becomes
`tests/acceptance/phase13/test_u12_shell_words.py`); freeze script `docs/drafts/phase13-shellwords/freeze-p13-shellwords.sh`.
Repository line references are to `52fece5`.

**Closes.** `docs/FOLLOWUPS.md`, all four lines "Left open on 2026-12-14" by the dropped debt wave W1a:

- line 39 (P0.U8 review): "`_REDIRECT_RE` stops at whitespace, so after `mkdir 'QUIRKS.md '` (or `src/x `),
  `echo x >> 'QUIRKS.md /../migrations/001.sql'` is checked as `QUIRKS.md` but writes the protected file; quoted
  redirect targets need shell-aware parsing."
- line 40 (P0.U8 review): brace expansion "Resolved in P0.U11 for `{a,b}` lists (`_brace_expand`); ranges (`{1..3}`)
  are still not expanded."
- line 54 (P0.U11 review of bd13643): "`time -o FILE` writes FILE unchecked (`_PREFIX_CMDS["time"]` skips `-o` as an
  option value), so `/usr/bin/time -o migrations/001.sql true` changes a protected file".
- line 55 (spec phase 1): "in the stop_for_human lane the hook allows `tar -xf a.tar -C src` (found while recording the
  U1 golden); extraction writes files while every write should be blocked."

**Not closed: line 52** (`env -C`/`--chdir`, `sudo -D`). Its "Still open" list is option parsing of wrapper prefixes
(a value option inside a cluster or abbreviated, `sudo -a`/`-c` values, the `env -S` split re-joined with
`" ".join`). Those live in the deny-only `_wrapper_chdir_value`/`_wrapper_inner_line` added by debt-w1b and in main's
`_unwrap_command`; fixing them means re-reading wrapper argv, not evaluating a write position, and would put a second
argv grammar (env's and sudo's) into this unit. Recommendation (open question 9): a separate unit; this one does not
touch those functions (the acceptance file pins `_unwrap_command` byte-identical).

**Dependencies.** None. Independent of P13.U4-U10 (none of them touches `scripts/lib/shell_guard.py`; P13.U9 lists it
under "Not touched"). Numbered U12 because U11 is reserved for the Antigravity stop-release draft.

## Why the previous attempt failed, and what this draft changes

W1a (unpushed, `/var/tmp/lcb-glm-w1a`, commits `3b25aa1`, `2be7add`, `0d185e9`, `74a02ba` on `12e40f4`; `+530/-16`
lines in `shell_guard.py`) wrote a shell-word scanner and wired it **into main's functions**:
`_extract_shell_write_targets`, `_brace_expand`'s callers, `_command_is_read_only`, `_has_unsupported_constructs`,
`_glob_expand_words`, `_archive_destination`, `_unwrap_command`, `_PREFIX_CMDS` and the body of `_check_run_command`.
Wherever the scanner's reading replaced main's, every divergence between the scanner and bash, or between the scanner
and main, could turn a deny into an allow. The four review rounds found exactly that, a new instance each round:

- round 1: an unquoted `&` inside a redirect operand (`echo x >> migrations/001.sql&/../../README.md`: main checks
  `migrations/001.sql`; the scanner read one word ending in `README.md`); an empty brace range dropped the whole word;
- round 2: the scanner's operand replaced main's raw operand, so a glued second redirect
  (`> /dev/null>migrations/001.sql`) and a leading redirect hiding the command (`>'src/x y' bash -c 'rm ...'`) slipped;
- round 3: main's view was still replaced in places (`rm 'src/x >src/y"' migrations/001.sql`,
  `echo '{}' > '&/../.lcb/scope.json'`, a quoted range `rm 'src/{1..2}/001.sql'` after
  `ln -s ../migrations 'src/{1..2}'`);
- round 4: more of the same; the owner dropped the wave.

This draft makes that failure impossible by construction instead of by review:

1. **Main's code is byte-identical.** Every top-level definition W1a touched (and the other helpers the decision path
   uses) is pinned by source hash in the acceptance file; `_check_run_command` may only gain lines immediately before
   its final `return None`; `guard.py` is not touched.
2. **One call, after main.** The new `_shell_word_denial` runs only when main's whole flow reached that final
   `return None`, i.e. main allowed. It returns a denial or `None`. So for every command main denies, the decision
   and the reason are byte-identical, whatever the new code does; a bug in it can only cost a false block (or miss an
   attack), never loosen a decision. P1.U1's rule ("later units may tighten a decision but never loosen one",
   `docs/specs/phase-1.md` P1.U1 Contract) holds structurally.
3. **Second view, not replacement.** Where the shell-word reading needs main's logic (cd tracking, wrappers, the
   LCB-state lane, `check_write`), it feeds main a rewritten copy of the line and keeps main's verdict on the
   original too.
4. **Refuse instead of guessing** (`docs/specs/phase-12.md` P12.U5: "with the shell guard's bounds refusing
   unsupported constructs instead of partially evaluating them") in every write position the reader cannot evaluate.
5. **A frozen acceptance file** with RED attack cases per line, GREEN no-false-block controls, and GREEN controls for
   main's denials, including every case that broke W1a.

## Problem (measured on `52fece5`)

Scratch repositories built like the acceptance fixtures: a committed `.lcb-policy.json` protecting `migrations/**`;
`scope` = a `direct`-lane scope from `triage --targets src/app.py --allowed-paths 'src/**' 'tests/**'`; `stop` = the
same triage on `migrations/001.sql` (exit 4, lane `stop_for_human`); `policy` = policy, no scope; `none` = neither.
Directories `src/a b/`, `src/x /`, `QUIRKS.md /`; symlinks `src/1` and `src/b` -> `../migrations`. Each command went
through `lcb.py guard --mode hook-zcode-pretool` with a Claude Code `Bash` payload.

Recorded hook output (stdout, `policy` repository; the four attacks print the same in `scope`, and in the `stop`
repository `echo x >| migrations/001.sql`, `/usr/bin/time -o migrations/001.sql true` and `tar -xf a.tar -C src` print
it too):

| Command | stdout |
|---|---|
| `echo x >> 'src/a b/../../migrations/001.sql'` | `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}` |
| `echo x >\| migrations/001.sql` | `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}` |
| `echo x \| tee src/{0..1}/001.sql` | `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}` |
| `/usr/bin/time -o migrations/001.sql true` | `{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"allow"}}` |
| `echo x >> migrations/001.sql` (main's deny, for comparison) | `{"continue":false,"reason":"Blocked write to protected path 'migrations/001.sql' (policy protected_paths: 'migrations/**'). Next: leave it unchanged and record it in QUIRKS.md; only a human-approved scope may change it (``python3 <lcb>/scripts/lcb.py --repo <repo> triage --dry-run`` shows the approval_request a human signs).","hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"<the same text>"}}` |

Decisions (`a` = allow, `d` = deny; columns scope / stop / policy / none):

| FOLLOWUPS | Command | main | Root cause on main |
|---|---|---|---|
| 39 | `echo x >> 'src/a b/../../migrations/001.sql'` | a / d / a / a | `_REDIRECT_RE` (line 31) operand `[^\s;&\|]+` stops at the space: checked `'src/a` -> `src/a` |
| 39 | `echo x > "src/a b/../../migrations/001.sql"`, `> src/a\ b/...`, `>src/'a b'/...`, `2>'src/a b/...'`, `&>> "src/a b/..."` | a / d / a / a | same |
| 39 | `echo x >> 'QUIRKS.md /../migrations/001.sql'` (the line's own example) | a / d / a / a | same; `QUIRKS.md` is writable under a scope |
| 39 | `echo x >\| migrations/001.sql` | a / a / a / a | `_SHELL_SPLIT_RE` (line 30) cuts at the `\|`, the regex then sees `>` with no operand |
| 39 | `echo x >&migrations/001.sql`, `echo x 1<>migrations/001.sql` | a / a / a / a | the operand class excludes `&`; `<>` is not an operator for the regex |
| 39 | `echo x>migrations/001.sql`, `echo x>>migrations/001.sql` | a / a / a / a | the regex needs whitespace (or the line start) before `>` |
| 39 | `>'src/x y' bash -c 'rm -rf migrations'` | a / d / a / a | the leading redirect is token 0, so the wrapper is never unwrapped |
| 39 | `>src/x cd migrations && rm 001.sql` | d / d / a / a | same: `cd` is not seen, `rm 001.sql` is checked from the root |
| 39 | `echo x > /dev/null>migrations/001.sql`, `echo '{}' > '&/../.lcb/scope.json'` | d / d / a / a | glued second redirect; a target starting with `&` is skipped as an fd duplication by `check_write` |
| 39 | `D=migrations; echo x > "$D/001.sql"`, `> $(...)`, `` > `...` ``, `> $'...'`, `> ~+/...` | d / d / a / a | an expansion is checked as a literal relative path: outside `allowed_paths` (deny) under a scope, not protected (allow) under a policy |
| 40 | `echo x \| tee src/{0..1}/001.sql`, `tee src/{a..b}/...`, `rm src/{0..1}/001.sql`, `cp src/app.py src/{1..1}/001.sql`, `echo x > src/{1..1}/001.sql`, `truncate --size=0 src/{1..3..2}/001.sql` | a / d / a / a | `_brace_expand` (line 638) expands `{a,b}` only; the literal `src/{0..1}/001.sql` lies under `src/**`; `src/1` -> `../migrations` |
| 40 | `rm -rf .{l..l}cb` | d / d / a / a | `.{l..l}cb` never matches `.lcb` (state checks and `_mentions_lcb_state`) |
| 54 | `/usr/bin/time -o migrations/001.sql true`, `time -ao ...`, `--output=...`, `--output ...`, `env time -o ...` | a / a / a / a | `_PREFIX_CMDS["time"]` (line 1507) skips `-o FILE` as a value and `_extract_shell_write_targets` has no `time` branch |
| 54 | `/usr/bin/time -o README.md true` | a / a / a / a | same, out of scope |
| 55 | `tar -xf a.tar -C src`, `tar xf ...`, `tar --extract ...`, `bsdtar -xf ...`, `env tar -xf ...`, `unzip a.zip -d src`, `7z x a.7z -osrc`, `tar -czf src/out.tgz src/app.py` | a / a / a / a | the stop-lane test (line 2143) uses `is_mutating` from `_extract_shell_write_targets`, which has no archive branch; `_archive_destination` (line 921) is consulted only by the LCB-state lane, which checks only the state |

Main already denies under a scope (and in the stop lane) everything whose literal operand falls outside
`allowed_paths`; the dangerous cases are policy-only repositories (protected paths) and in-scope fragments.
Main's own false blocks seen while measuring (unchanged by this unit, by construction): `echo 'a > b'` and
`git commit -m "fix: a > b"` under a scope; `tee FILE < /dev/null` under a scope (`<` becomes a tee target);
`truncate -s 0 FILE` under a scope (`0` becomes a target); `echo x # > f` everywhere; heredoc body lines containing
` > word`; `unzip -l a.zip` and `cpio -it < a.cpio` under any scope (destination `.` is above `.lcb/`).

## Contract

The normative text is the staged spec section (`phase-13-shellwords.md`, P13.U12, items 1-4). In short:

1. **Additive by construction.** New definitions only, in `scripts/lib/shell_guard.py`; one call
   `new_denial = _shell_word_denial(root, base_cwd, scope, cmd_line, prospective_nontest, policy, check_write, _depth, _work_budget)`
   inserted immediately before `_check_run_command`'s final `return None` and returned when not `None`; all existing
   definitions byte-identical (17 pinned by hash, plus the head of `_check_run_command`); `guard.py` untouched.
   Without a scope and a policy the call returns `None` at once.
2. **Word reader.** Bash tokenization: separators `\n ; ;; ;& & && || | |& ( )`; blanks end words; quote removal for
   `'...'`, `"..."` and `\`; unevaluable words (`$NAME`, `${...}`, `$(...)`, `$((...))`, backquotes, `$'...'`,
   `$"..."`, `<(...)`, `>(...)`, leading `~`); glob words (unquoted `*?[`); comments; redirect operators
   `< > >> >| >& <& <> &> &>> << <<- <<<` with fd prefixes (`2>`, `{fd}>`); `[[ ]]` and `(( ))`; heredoc bodies
   skipped; an unreadable line (unbalanced quote, unterminated substitution, trailing backslash) is a result of its own.
3. **Checks, in order, only under a scope or a policy:**
   1. unreadable line whose raw text holds a trigger of the checks below (`>`, a `{...}` with `..`, the word
      `time`, in the stop lane an archive command name) -> deny (new reason M1); without a trigger main's decision
      stands (`tests/unit/test_shell_guard_bounds.py::test_ambiguous_quoting_without_state_mentions_is_unchanged`
      pins `echo "unbalanced` allowed under a scope; the first prototype refused every unreadable line and broke it);
   2. **main's checks on a rewritten line** — every redirect except `<<`/`<<-` blanked (a redirect cannot hide its
      command), every evaluable word with a `{X..Y[..S]}` range replaced by its expansions (nested with `{a,b}`) —
      through `_check_run_command` itself, sharing the work budget (FOLLOWUPS 39 and 40);
   3. **write words** — targets of `> >> >| &> &>> <>` and of a `>&` that is not an fd duplication, plus `time`'s
      `-o`/`--output` values — each refused when unevaluable, missing, empty or starting/ending with a blank or quote
      (new reason M2), otherwise brace-expanded (ranges and lists), glob-matched for glob words, prefixed `./` when it
      starts with `&`, and passed to `check_write(..., allow_outside_tmp=True, content_write=True)` from the reader's
      working directory (main's `cd` rule, with subshell save/restore and piped `cd` ignored; uncertainty handled with
      main's two existing dynamic-cd messages) (FOLLOWUPS 39 and 54);
   4. **stop lane** — in `stop_for_human` (tampered scopes included) every `tar`/`bsdtar`/`gtar`/`unzip`/`cpio`/`7z`/`7za`
      command that is not one of the listed listing shapes is denied with `_stop_lane_denial(scope, "mutating shell commands")`
      (FOLLOWUPS 55).
   The command name skips reserved words and assignments; `time` options follow GNU and BSD time (`f`, `o` take a
   value; other letters and unknown long options are flags, so no later `-o` is missed; a `-`-prefixed option built
   from an expansion is an unevaluable write word); leading `busybox` words are skipped for the archive rule.
4. **Reasons.** New: M1 (unreadable line), M2 (unevaluable write word), and the oversized-brace-range text. Reused:
   `check_write`'s reasons, `_stop_lane_denial`, main's dynamic-cd messages, main's oversized-pattern message,
   `_budget_charge`. Every reason ends with `Next:`.

M1: `Blocked command the guard cannot read to its end (an unbalanced quote, an unterminated substitution or a trailing backslash): it cannot see where its redirects write` / `Next: close every quote and substitution, or split the command into simple commands with literal paths.`

M2: `Blocked write to '<text>': the target uses <construct>, which the guard cannot evaluate` / `Next: write to a literal path (no $, backquotes, ~ or unbalanced quotes), or make the change with the file edit tools (Write/Edit), whose target paths the guard can check.`

A new reason text is unavoidable for M1 and M2: the only existing "cannot evaluate" text
(`_lcb_state_segment_denial`: "the path depends on a variable or expansion, so the guard cannot see whether it holds
LCB state") names LCB state, which would be false for a protected or out-of-scope path. Hook denies carry no reason
code, so no schema changes.

## Compatibility

- **By construction:** every command main denies keeps its decision and reason byte for byte; every decision in
  no-guard mode is unchanged; every command line without a redirect, a brace range, a `time` word, an archive command
  in the stop lane, and that the reader can read, takes main's decision (the rewritten line equals the original, there
  are no write words).
- **Frozen corpora that stay green with no assertion change** (listed in the spec): phase 0 U3/U4/U8/U11, the phase-1
  golden `tests/acceptance/phase1/test_u1_shell_module.py` (its `'tar -xf a.tar -C src': ('allow', 'allow')` stop entry
  becomes a deny, which the golden's rule "A later unit may turn an "allow" into "deny"" permits; only deny entries are
  asserted), phase 1 U2, phase 6 U6/U7/U8, phase 7 U3, phase 10 U1/U3, phase 11 U1/U2/U4/U5, phase 12 U5, phase 13
  U6/U9; unit files `test_shell_guard_bounds.py`, `test_false_blocks.py`, `test_scope_tamper.py`, `test_debt_w1ba.py`,
  `test_debt_w4b.py`, `test_debt_w5.py`, `test_policy.py`, `test_verify_guard.py`, `test_approval.py`,
  `test_adapter_parity.py`, `test_project_root_binding.py`, `test_require_policy_enrollment.py`, `test_sandbox.py`,
  `test_commondir.py`, `test_codex_hooks.py`, `test_codex_hook_install.py`, `test_driver_adapters.py`,
  `test_runners.py`, `test_eval_runner.py`.
  Checked against the prototype (below) for the subset `tests/unit/test_shell_guard_bounds.py`,
  `test_false_blocks.py`, `test_scope_tamper.py`, `test_debt_w1ba.py`, `test_debt_w4b.py` and the acceptance files
  phase 0 U3/U8/U11, phase 1 U1, phase 12 U5: 471 tests, all green except
  `test_shell_guard_bounds.py::test_ambiguous_quoting_without_state_mentions_is_unchanged` with the first prototype,
  which refused every unreadable line; the contract now refuses an unreadable line only when it holds a trigger
  (item 3.1), and the file is green with the revised prototype. The other listed files were not run here (the brief
  kept runs small); the implementing session runs them.
- **Pinned no-false-block controls** (acceptance `ALLOWED`, 58 items): in-scope redirects with and without quotes
  (`echo x > src/a.txt`, `echo x > 'src/a b/c.txt'`), `printf ... > src/a.txt 2>&1`, `echo x | tee src/{a,c}.txt`,
  `touch src/f{1..3}.py`, `cd src && echo x > a.txt`, `/dev/null` redirects and fd duplications,
  `echo {1..100}` and `for i in {1..3}; do echo $i; done` (also in the stop lane), `/usr/bin/time -p python3 -m pytest -q tests`,
  `time python3 ...`, `/usr/bin/time -v -f %e true`, `/usr/bin/time -o src/t.txt true`, `-o /dev/null`,
  `tar -xf a.tar -C src` outside the stop lane, the heredoc commit `git commit -m "$(cat <<'EOF' ... EOF)"`,
  `git commit -m "fix: a -> b"`, policy-only writes to unprotected files (`> notes.txt`, `> "out file.txt"`,
  `time -o timing.txt`), stop-lane listings `tar -tf`, `tar -tvf`, `tar tf`, `7z l`, plain reads in the stop lane, and
  four attacks in a repository with neither policy nor scope (no-guard mode unchanged).
- **Pinned main denials** (acceptance `MAIN_DENIES`, 27 items): the W1a regression commands above, main's golden
  denials (`echo x >> migrations/001.sql`, `echo x > README.md`), `tar -xf a.tar` under a scope, unevaluable targets
  under a scope, an unterminated quote naming a protected file, and two of main's false blocks
  (`echo x # > migrations/001.sql`, a heredoc body line with ` > `) — they stay denied because the new check cannot
  undo a deny.
- **Intended narrowing / accepted false-block classes** (new denials of commands main allows):
  - an unevaluable redirect target or `time -o` value under a policy without a scope: `> "$TMPDIR/x.log"`,
    `>> ~/notes`, `> "$(mktemp)"`, `>> "$GITHUB_OUTPUT"` (under a scope main already denies them as literal
    out-of-scope paths);
  - an unreadable line holding a trigger (bash would refuse it too, except that earlier complete lines of a
    multi-line command run, which is why `rm src/{0..1}/001.sql` + newline + `echo "unbalanced` is an attack);
  - in the stop lane, every archive command except the listing shapes (`tar -cf`, `unzip -p`, `tar -tf a.tar --wildcards`);
  - brace-range words count toward `max_nontest_files` (`touch src/f{1..20}.py` hits the cap of 10);
  - `time -o` outside `allowed_paths`;
  - a `>&WORD` with an fd prefix and a non-numeric word (bash errors out; the guard checks WORD as a file).
- **Frozen spec sentences amended** (the freeze script applies them, each old text exactly once at `52fece5`):
  1. `docs/specs/phase-0.md` "Known limits of phase 0":
     "- Shell-write detection in hooks stays heuristic; a determined script can still write files. CI catches the result."
     becomes
     "- Shell-write detection in hooks stays heuristic; a determined script can still write files. CI catches the result. Redirect targets, brace ranges and `time -o` are also read as shell words, and under a scope or a policy a write position the guard cannot evaluate statically is refused (P13.U12)."
  2. `docs/specs/phase-12.md` crosswalk, row F4:
     "`tests/unit/test_shell_guard_bounds.py`, `tests/acceptance/phase12/test_u5_trusted_guard_decisions.py`. Delivered:"
     becomes
     "`tests/unit/test_shell_guard_bounds.py`, `tests/acceptance/phase12/test_u5_trusted_guard_decisions.py`, `tests/acceptance/phase13/test_u12_shell_words.py` (P13.U12: redirect targets, brace ranges, `time -o` and stop-lane archive commands read as shell words, deny-only, after the checks below). Delivered:"
  No other frozen sentence changes: P1.U1's contract ("owns the shell-command analysis: at least ...") stays true
  (the new code is in `shell_guard.py`); P0.U8's `QUIRKS.md` rule, P0.U11's state rules and P12.U5's bounds are
  unchanged and still hold.

## May touch

`scripts/lib/shell_guard.py` (new top-level definitions; the one call before `_check_run_command`'s final
`return None`; net `<= +450` lines — the prototype below is +419), new `tests/unit/test_shell_words.py` (reader,
range and `time` grammar cases), `scripts/lib/README.md` (optional and word-neutral: 8263 words against the frozen
8265-word pin of `tests/acceptance/phase10/test_u1_doc_ratchet.py`; no cited symbol moves), `docs/FOLLOWUPS.md`
(resolve lines 39, 40, 54, 55; add one dated line per known limit below that stays open), `docs/PROGRESS.md`.
Not touched: `scripts/lib/guard.py` (2416 lines, cap 2433), `scripts/lib/policy.py`, `scripts/lib/triage.py`, every
existing definition in `shell_guard.py`.

## Acceptance

`tests/acceptance/phase13/test_u12_shell_words.py`, 161 items, all through `guard --mode hook-zcode-pretool` on four
module-scoped fixture repositories (`scope`, `stop`, `policy`, `none`; built with `p13_helpers`, so no caller
`LCB_*`/`GIT_*`/`CLAUDE_*` variable reaches lcb, and no path depends on the temp directory: the only absolute targets
are `/dev/null`):

| Test | Items | Kind |
|---|---:|---|
| `test_redirect_target_is_checked_as_the_shell_word` | 34 | planted (line 39): quoted/escaped/glued targets, `>\|`, `>&FILE`, `1<>`, `x>FILE`, `x>>FILE`, glued second redirect, `&`-led target, redirects hiding a wrapper or a `cd` |
| `test_unevaluable_write_target_is_refused` | 7 | planted (line 39, policy): `$D`, `$(...)`, backquotes, `$'...'`, `~+`, unterminated quote, a range line before an unreadable line |
| `test_brace_range_targets_are_checked_one_by_one` | 13 | planted (line 40): `tee`, `rm`, `cp`, `truncate`, redirect, numeric/letter/stepped ranges, `.{l..l}cb` |
| `test_time_output_file_is_a_write_target` | 12 | planted (line 54): `-o`, `-ao`, `--output=`, `--out` via `env`, out of scope, stop lane, BSD `-l -o`, `-o"$F"` |
| `test_stop_lane_denies_archive_commands_that_write` | 8 | planted (line 55): `tar -x`/`xf`/`--extract`, `bsdtar`, `env tar`, `unzip -d`, `7z x`, `tar -czf` |
| `test_ordinary_commands_stay_allowed` | 58 | control: no false blocks |
| `test_main_denials_stay_denied` | 27 | control: main's denials, W1a regressions |
| `test_main_shell_guard_definitions_are_unchanged` | 1 | structural control: 17 source hashes |
| `test_check_run_command_only_gains_lines_before_its_final_return` | 1 | structural control |

## RED evidence

On `52fece5` (main's code; the draft file run in place), with
`TMPDIR=/var/tmp/... HOME=$(mktemp -d ...) python -m pytest -q -p no:cacheprovider -n 4 docs/drafts/phase13-shellwords/acceptance/test_u12_shell_words.py`:

| Python | Result |
|---|---|
| 3.14 | `74 failed, 87 passed` |
| 3.11 | `74 failed, 87 passed` (same 74 test ids) |

The 74 failures are exactly the planted attack items: `test_redirect_target_is_checked_as_the_shell_word` (34),
`test_unevaluable_write_target_is_refused` (7), `test_brace_range_targets_are_checked_one_by_one` (13),
`test_time_output_file_is_a_write_target` (12), `test_stop_lane_denies_archive_commands_that_write` (8). Every one
fails on its first assertion with `AssertionError: hook said allow: ...` (checked from the JUnit XML: no error, no
failure message of another kind). All 58 `ALLOWED` controls, all 27 `MAIN_DENIES` controls and both structural tests
pass on main.

With the prototype applied (scratch clone): `161 passed`, plus `tests/unit/test_shell_guard_bounds.py` green
(`194 passed` together).

Freeze rehearsal (throwaway `git clone --no-hardlinks` of the draft branch, drafts committed there, branch
`claude/p13-shellwords-freeze`, `LCB_REHEARSAL=1 LCB_FROZEN_BASE=HEAD LCB_GATE_SUITE=0`, `LCB_PY` = the existing 3.14
venv because the brief allowed no network for `pip install`): exit 0; "amended 2 sentences in 2 spec files"; ruff,
`validate --strict` and `ground --check-links` clean; "161 tests collected"; "red as intended: 74 failures, each a hook
allow where the contract denies"; the base-suite gate was skipped by `LCB_GATE_SUITE=0` (it selected 4 base paths +
86 ticked acceptance files; the owner's real run executes it); freeze commit made with 5 files changed (two renames,
two one-line spec amendments, the PROGRESS section); `spec-frozen` untouched; the frozen file was still
`74 failed, 87 passed` after the commit. The clone's `spec-frozen` tag is stale (`695ffe2`, before the debt freeze),
hence `LCB_FROZEN_BASE=HEAD` in the rehearsal; see open question 12.

## Known limits

- **The working-directory model is main's.** A `cd` is assumed to succeed (`cd missing; echo x > rel` is checked from
  `missing/`), a `cd` inside a `{ ...; }` group or a function body counts, a `cd` through a variable makes the
  directory uncertain. Subshells and pipelines are modelled (main does not model them), so the reader's view can
  differ from main's; both are checked, so a difference costs at most a false block.
- **Only write positions are evaluated.** Argument words with expansions (`rm "$X"`, `tee "$LOG"`) keep main's
  handling; `$(...)`, backquotes, process substitutions and `eval` strings are not looked into beyond main's own
  recursion (`eval`, `<shell> -c`, `env -S`).
- **Over-expansion.** Quoted braces are expanded like unquoted ones (as main's `_brace_expand` does for lists); bash
  leaves them literal. Zero-padded ranges are checked padded and unpadded. Both only add checks.
- **Archive commands outside the stop lane are unchanged:** `tar -xf a.tar -C migrations` under a scope is still
  allowed (main checks an extraction directory only against LCB state), and `tar -cf migrations/001.sql src` still
  writes the archive file unchecked. Other writers in the stop lane (`gunzip`, `xz -d`, `zstd -d`, `ar x`,
  `cpio -p`, `curl -o`, `wget`) stay allowed there. One FOLLOWUPS line each at implementation time.
- **`time`:** a bare expansion in option position (`time $OPTS cmd`) is read as the timed command; bash's `time`
  keyword is read like GNU time (a `time -o f cmd` it would reject is still checked, a possible false block only).
- **Policy-only false blocks** for unevaluable redirect targets (see Compatibility); the `Next:` hint names the way out.
- **Main's own false blocks stay** (listed under Problem): the new check may only add denials.
- **Reader heuristics:** `[[ ... ]]` is recognised only when `[[` is the first word; `(( ... ))` only at a command
  start; `case` patterns' `)` close no subshell that was not opened (ignored); a heredoc delimiter is compared after
  quote removal. A reader mistake on these costs a false block or leaves main's decision, never an allow of a main deny.

## Prototype (scratch, not committed)

To check that the contract is implementable within the budget and that the acceptance file is consistent, a
throwaway clone got a prototype (`+419` lines appended to `shell_guard.py`, the one call before the final return,
nothing else changed; `git diff -U0` shows no removed line). Results are under RED evidence. The prototype is not part
of the draft; the implementing session writes its own code against the spec.

## Open questions for the owner

1. **Structural pins in a frozen acceptance file.** `test_main_shell_guard_definitions_are_unchanged` pins 17
   definitions by source hash and `test_check_run_command_only_gains_lines_before_its_final_return` pins the head of
   `_check_run_command`. They make "additive" mechanical, but every later unit that must edit one of those
   definitions has to amend this frozen test in its own freeze. *Recommended: keep them* — that coupling is the point
   after W1a; shell-guard changes are frozen-unit material now anyway.
2. **Unevaluable write words under a policy without a scope.** Refuse (M2), or keep main's literal reading there?
   *Recommended: refuse* (P12.U5, and the brief); it adds false blocks only for dynamic redirect targets in
   policy-only repositories, and under a scope main already denies them.
3. **Unreadable lines.** Refuse an unreadable line only when its raw text holds a trigger of the new checks (as
   drafted), or refuse every unreadable line? *Recommended: as drafted*: refusing every one breaks the existing
   unit test that pins `echo "unbalanced` allowed under a scope (measured with the prototype), and a line without a
   trigger has nothing the new checks would read; main still decides it.
4. **Stop-lane archive rule.** Deny every archive command except the listed listing shapes (as drafted; also catches
   creation `tar -cf` and spellings `_archive_destination` misses such as `--extr`), or deny exactly what
   `_archive_destination` calls extraction? *Recommended: as drafted* (fail closed; the stop lane blocks every write
   and a human releases it).
5. **Redirects that hide their command** (`>'src/x y' bash -c 'rm -rf migrations'`, `>src/x cd migrations && rm 001.sql`):
   found by W1a's review, same root cause as line 39 (main reads redirects with a regex). Include them through the
   rewritten-line re-check (as drafted), or defer? *Recommended: include*; it costs no extra code beyond blanking
   redirect spans, and both are allowed by main under a policy today.
6. **Operator forms outside line 39's wording** (`>|`, `>&FILE`, `N<>FILE`, `x>FILE`): include (as drafted) or
   defer? *Recommended: include*: same regex, and each is allowed by main in every mode, the stop lane included.
7. **Other stop-lane writers and non-stop-lane extraction destinations** (Known limits): *Recommended: not in this
   unit*; one FOLLOWUPS line each.
8. **Runtime.** 161 hook subprocesses run in every Stop-hook pass once P13.U12 is ticked (80-100 s with `-n 4`
   on a loaded 24-core host). *Recommended: accept*; alternative: trim `ALLOWED`/`MAIN_DENIES` to about 40 items.
9. **Line 52's open part** stays out (see "Not closed"). *Recommended: a later unit for wrapper option parsing.*
10. **PROGRESS placement.** A new section `## Phase 13 shell words (docs/specs/phase-13-shellwords.md)` after
    `## Phase 13 debt`, rather than a line under the debt section. *Recommended: new section* — every PROGRESS
    section header names its spec file, and this unit has its own; the Stop hook selects acceptance files by
    `P<n>.U<k>` only, so tooling is indifferent; the line comes after P13.U4-U10, so they are done first.
11. **Line budget** `<= +450` net lines in `shell_guard.py` (W1a was `+514` net). *Recommended: accept*; the
    prototype needs `+419` including docstrings.
12. **`spec-frozen` before the freeze.** The script's preflight requires the frozen paths to equal `spec-frozen`
    (knob `LCB_FROZEN_BASE`). In the draft clone that tag is `695ffe2`, older than `52fece5` (which contains the
    P13 debt freeze `4c27ce1`), so the preflight would fail there. *Recommended:* move `spec-frozen` to the merged
    debt freeze first (step 3 of that freeze's printed instructions) and run this script with the default; the
    knob is for rehearsals only.
13. **`LCB_GATE_SUITE=0`** exists so an agent can rehearse without running the whole suite; the script refuses it
    outside `LCB_REHEARSAL=1`. *Recommended: keep* (the owner's run always executes the suite gate).
