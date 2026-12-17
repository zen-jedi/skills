# Phase 13 shell words — the shell guard also reads a command line as bash does

**Draft, revised by owner decision on 2026-12-17.** The frozen P13.U25 contract
in `docs/specs/phase-13-shell-tokenizer.md` supersedes the historical construction
below wherever it prescribes a second reader, byte-identical definitions or an
append-only change. Retain the behavioral cases and no-loosening rule. The two
source-hash checks in this draft describe the old baseline only. Re-measure the
behavioral cases and update the freeze procedure before proposing U12 for freeze.

Historical proposal (2026-12-14). One debt unit, `P13.U12`, that closes
`docs/FOLLOWUPS.md` lines 39, 40, 54 and 55 (line numbers as of `52fece5`). It is
numbered in Phase 13 because the Stop hook and CI run only `P<n>.U<k>` units; it is
not F11 work. `P13.U11` stays reserved for the drafted unit that waits for a live
human check (`docs/drafts/phase13-debt/unit-u11.md`). The rules of
`docs/specs/phase-13.md` and `CLAUDE.md` apply unchanged: one unit per session; the
unit is done when its acceptance file passes and the Stop hook is clean; then one
commit `feat(p13.u12): ...` that ticks its line in `docs/PROGRESS.md` under
`## Phase 13 shell words (docs/specs/phase-13-shellwords.md)`.

The section below is normative. The full draft (problem with measurements, RED
evidence, known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-shellwords/unit-u12.md`. The draft is background, not frozen:
where the draft and this file differ, this file decides, and the implementing
session never edits the draft. The frozen spec sentences this unit changes were
amended by the freeze commit and carry the unit id.

Why a frozen unit: a debt wave on `scripts/lib/shell_guard.py` that fixed these four
lines by rewriting how main reads redirect operands was dropped on 2026-12-14 after
four review rounds each found commands that `main` denied and the branch allowed.
This unit therefore states additivity as a construction that its acceptance file
checks, not as a property a reviewer has to search for.

## Units

### P13.U12 — Shell-word parser: quoted redirect targets, brace ranges, `time -o`, stop-lane extraction

**Closes.** `docs/FOLLOWUPS.md` line 39 (`_REDIRECT_RE` stops at whitespace; quoted
redirect targets), line 40 (brace ranges `{1..3}` not expanded), line 54
(`time -o FILE` writes FILE unchecked), line 55 (the `stop_for_human` lane allows
`tar -xf a.tar -C src` and similar extraction). Not line 52 (`env -C`/`sudo -D`):
its open part is option parsing of wrapper prefixes, outside this unit.

**Contract.**

1. **Additive by construction.**
   - All new code is in `scripts/lib/shell_guard.py`. `_check_run_command` gains
     exactly one call, inserted immediately before its final `return None`:
     `new_denial = _shell_word_denial(root, base_cwd, scope, cmd_line, prospective_nontest, policy, check_write, _depth, _work_budget)`,
     returned when it is not `None`. Every other line of `_check_run_command` and
     every existing top-level definition of the module stays byte-identical (the
     acceptance file pins `_SHELL_SPLIT_RE`, `_REDIRECT_RE`, `_BRACE_RE`,
     `_PREFIX_CMDS`, `_ARCHIVE_EXTRACTORS`, `_resolve_hook_target_rel`,
     `_extract_shell_write_targets`, `_strip_env_prefix`,
     `_has_unsupported_constructs`, `_glob_expand_words`, `_brace_expand`,
     `_mentions_lcb_state`, `_command_is_read_only`, `_archive_destination`,
     `_lcb_state_segment_denial`, `_unwrap_command`, `_stop_lane_denial` and the
     body of `_check_run_command` before its final return). `scripts/lib/guard.py`
     is not touched.
   - Hence the new check runs only on a command line that main's whole flow allowed,
     and it only returns a denial or `None`: for every command main denies, the
     decision and the reason are byte-identical; a command main allows may become a
     deny; no deny becomes an allow (P1.U1).
   - With neither an active scope nor a policy, `_shell_word_denial` returns `None`
     at once (no-guard mode unchanged). It runs at every wrapper depth, because main
     recurses into wrappers through `_check_run_command`. Every PreToolUse mode
     (`hook-pretool`, `hook-claude-pretool`, `hook-zcode-pretool`,
     `hook-opencode-pretool`) reaches it through `_check_run_command`. An exception
     raised inside it is a hook failure, which denies (`guard._hook_failure`,
     unchanged).

2. **The word reader.** A new reader turns a command line into simple commands the
   way bash tokenizes it:
   - Separators (unquoted): newline, `;`, `;;`, `;&`, `&`, `&&`, `||`, `|`, `|&`,
     `(`, `)`. `|` and `|&` mark both neighbouring simple commands as piped; `(`
     opens and `)` closes a subshell.
   - Words end at an unquoted space or tab. Quote removal: `'...'` is literal;
     inside `"..."` a backslash escapes `$`, `` ` ``, `"`, `\` and newline; an
     unquoted `\c` is `c` and `\<newline>` is removed.
   - A word is **unevaluable** when it contains, outside single quotes, `$NAME`,
     `$<digit or one of @*#?-$!>`, `${...}`, `$(...)`, `$((...))`, backquotes,
     `$'...'`, `$"..."`, a process substitution `<(...)`/`>(...)`, or starts with an
     unquoted `~`. Nested constructs are skipped with their quotes, nesting and
     heredocs honoured.
   - A word with an unquoted `*`, `?` or `[` is a **glob word**.
   - An unquoted `#` at the start of a word begins a comment to the end of the line.
   - Redirect operators (unquoted): `<`, `>`, `>>`, `>|`, `>&`, `<&`, `<>`, `&>`,
     `&>>`, `<<`, `<<-`, `<<<`, each optionally preceded by an fd prefix written
     immediately before it (a word of digits only, or `{name}`); the next word is
     the operator's word, never an argument. Between `[[` and `]]` a `<` or `>` is a
     word; `((...))` at the start of a simple command is one word.
   - After the line that holds `<<WORD` or `<<-WORD`, the heredoc body is skipped up
     to the line equal to the quote-removed `WORD` (leading tabs stripped for
     `<<-`), or to the end of the line.
   - The line is **unreadable** when it ends inside a quote, a `$(`, `${`, `$'`,
     backquote or process substitution, or with a lone trailing backslash.

3. **What is denied** (only under an active scope or a policy, in this order):
   1. *Unreadable line* whose raw text contains something items 2-4 would read — a
      `>`, a `{...}` holding `..`, the word `time`, or, in the `stop_for_human` lane,
      the word `tar`, `bsdtar`, `gtar`, `unzip`, `cpio`, `7z` or `7za` (words are
      delimited by anything but letters, digits, `_`, `.` and `-`): deny with
      `Blocked command the guard cannot read to its end (an unbalanced quote, an unterminated substitution or a trailing backslash): it cannot see where its redirects write`
      and `Next: close every quote and substitution, or split the command into simple commands with literal paths.`
      An unreadable line without such text is left to main's decision (items 2-4 do
      not run on it): `tests/unit/test_shell_guard_bounds.py` pins that
      `echo "unbalanced` stays allowed under a scope.
   2. *Main's checks on the rewritten line* (FOLLOWUPS 39 and 40). The rewritten
      line is the command line with (a) every redirect except `<<`/`<<-` — its fd
      prefix, operator and word — replaced by as many spaces, so a redirect cannot
      hide the command it belongs to, and (b) every word that is not unevaluable
      and contains a brace range `{X..Y}` or `{X..Y..STEP}` (X and Y both integers,
      or both single letters) replaced by its expansions, each through
      `shlex.quote`, joined by spaces. Ranges expand as bash expands them, nested
      with main's `{a,b}` lists (`_brace_expand`); quoting is ignored, as main's
      lists ignore it (over-expansion only adds checks); zero-padded integer ranges
      yield the padded and the unpadded words; every produced word is charged to
      the per-command work budget (`_MAX_NEW_CHECK_WORK`, shared with main's
      `_work_budget`), and past it the line is denied with
      `Blocked oversized brace range '<word>': the guard cannot check that many words`
      and `Next: run it on fewer, literal paths below the repository root.` When
      the rewritten line differs from the command line, it goes through
      `_check_run_command` itself (same `root`, `base_cwd`, `scope`, `policy`,
      `check_write`, `_depth` and `_work_budget`; `prospective_nontest` as the
      existing non-test set); a denial there is the result.
   3. *Write words* (FOLLOWUPS 39 and 54), simple command by simple command. The
      write words of a simple command are the words of its `>`, `>>`, `>|`, `&>`,
      `&>>` and `<>` redirects and of a `>&` whose word is not a literal fd
      (`<digits>`, `<digits>-` or `-`), plus every `-o`/`--output` value of a `time`
      command (item 5). For each write word:
      - a missing word (an operator at the end of a command), an unevaluable word,
        or a word whose text is empty or starts or ends with a space, tab, `'` or
        `"` is denied with
        `Blocked write to '<text>': the target uses <construct>, which the guard cannot evaluate`
        (`<construct>` is the first unevaluable construct in backquotes, `a missing word`, or `an unusual name`)
        and `Next: write to a literal path (no $, backquotes, ~ or unbalanced quotes), or make the change with the file edit tools (Write/Edit), whose target paths the guard can check.`;
      - otherwise its candidates are its brace words (item 2's expansion) and, for
        a glob word, every `glob.glob(..., recursive=True)` match of each; more than
        `_MAX_GLOB_EXPANSION` candidates, or a budget overrun, is denied with main's
        existing `Blocked oversized write pattern '<text>': the guard cannot see all its targets`
        and `Next: run it on fewer, literal paths below the repository root.`;
      - each candidate, prefixed with `./` when it starts with `&` (it is a file
        name here, never an fd duplication), goes through
        `check_write(root, cwd, scope, candidate, prospective_nontest, allow_outside_tmp=True, policy=policy, content_write=True)`;
        the first denial is the result; a non-test candidate inside the repository
        is added to `prospective_nontest`, as main does.
      - Working directory: it starts at `base_cwd`. A `cd` that is not piped and has
        exactly one operand not starting with `-` (other than `--`), evaluable,
        sets it (resolved with `strict=False`) after that command's own write words
        were checked; any other `cd`, and `pushd`/`popd`, not piped, makes it
        uncertain; `(` saves the directory and its uncertainty, `)` restores them.
        While it is uncertain, a write word is denied under a scope with main's
        existing `Blocked mutating command after dynamic cd/pushd/popd while LCB scope lock is active`,
        and under a policy without a scope a relative candidate for which
        `relative_target_may_hit(candidate, protected_tracked_files(root, policy))`
        holds is denied with main's existing
        `Blocked write to '<candidate>' after dynamic cd/pushd/popd: it may resolve to a protected path (LCB policy protected_paths)`
        (both with main's `_NEXT_LITERAL_CD`); other candidates are not checked.
   4. *Stop-lane archive commands* (FOLLOWUPS 55). When the scope's lane is
      `stop_for_human` (tampered scopes included), a simple command whose command
      name is in `_ARCHIVE_EXTRACTORS` (`tar`, `bsdtar`, `gtar`, `unzip`, `cpio`,
      `7z`, `7za`) is denied with `_stop_lane_denial(scope, "mutating shell commands")`
      (main's existing reason) unless it only lists or tests an archive:
      - `tar`/`bsdtar`/`gtar`: the first argument fully matches
        `-?[tvfzjJ]*t[tvfzjJ]*` or is `--list`, and every later argument that starts
        with `-` is one of `-v`, `-z`, `-j`, `-J`, `-f`, `--verbose`, `--list`,
        `--gzip`, `--bzip2`, `--xz`, `--file` or starts with `--file=`;
      - `unzip`: the first argument fully matches `-[lvtqZz1]*[lvtZz][lvtqZz1]*` and no
        later argument starts with `-`;
      - `cpio`: the first argument fully matches `-[itv]*t[itv]*` and no later
        argument starts with `-`;
      - `7z`/`7za`: the first argument is `l` or `t`;
      - any unevaluable argument means "not only listing".
   5. *Command name.* The command name of a simple command is the basename of its
      first word after leading reserved words (`!`, `{`, `if`, `then`, `else`,
      `elif`, `while`, `until`, `do`) and assignment words (`NAME=...`). When it is
      `time` (so `/usr/bin/time`, `\time` and bash's keyword alike), the options are
      read as GNU and BSD time's options: `--` ends them; the first word not
      starting with `-` (or `-` itself) starts the timed command; a long option
      that is an unambiguous prefix of `output` or `format` takes `=VALUE` or the
      next word, any other long option is a flag; in a short cluster `f` and `o`
      take the rest of the cluster or the next word and every other letter is a
      flag (so an unknown option such as BSD's `-l` never hides a later `-o`); an
      option word starting with `-` that contains an expansion is itself an
      unevaluable write word. Every `-o`/`--output` value is a write word; the timed command's
      name is then the command name for item 4. Leading `busybox` words are skipped
      for item 4. Wrappers (`env`, `nice`, `sudo`, `command`, `<shell> -c`, ...)
      reach these checks through main's recursion.

4. **New reasons.** Only the two texts above (unreadable line, unevaluable write
   word) and the oversized-brace-range text are new; every other denial reuses an
   existing text (`check_write`'s, `_stop_lane_denial`, main's dynamic-cd messages,
   main's oversized-pattern message, `_budget_charge`'s). Every deny reason ends
   with a `Next:` hint (P0.U8). No exit code, schema or output field changes.

**Compatibility.**

- Byte-identical: the decision and reason for every command main denies; every
  decision without a scope and a policy; every decision for a command line with no
  redirect, no brace range, no `time` word and, in the `stop_for_human` lane, no
  archive command (the triggers of item 3.1); every existing function, regex and
  table of `shell_guard.py` and all of `guard.py`.
- Frozen corpora that stay green without any assertion change:
  `tests/acceptance/phase0/` (`test_u3_policy.py`, `test_u4_scope_lock.py`,
  `test_u8_false_blocks.py`, `test_u11_scope_tamper.py`),
  `tests/acceptance/phase1/test_u1_shell_module.py` (the golden: its
  `'tar -xf a.tar -C src': ('allow', 'allow')` entry becomes a deny in the stop lane,
  which its "may turn an allow into deny" rule permits; it asserts only the deny
  entries), `tests/acceptance/phase1/test_u2_claude_adapter.py`,
  `tests/acceptance/phase6/test_u6_host_scope_placeholder.py`,
  `tests/acceptance/phase6/test_u7_host_placeholders.py`,
  `tests/acceptance/phase6/test_u8_profile_placeholders.py`,
  `tests/acceptance/phase7/test_u3_adapter_scope_placeholder.py`,
  `tests/acceptance/phase10/test_u1_doc_ratchet.py`,
  `tests/acceptance/phase10/test_u3_p9_hardening.py`,
  `tests/acceptance/phase11/test_u1_scope_ci_and_tree_hash.py`,
  `tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py`,
  `tests/acceptance/phase11/test_u4_host_conformance_and_pack.py`,
  `tests/acceptance/phase11/test_u5_seven_skills_and_eval.py`,
  `tests/acceptance/phase12/test_u5_trusted_guard_decisions.py`,
  `tests/acceptance/phase13/test_u6_git_env_allowlist.py`,
  `tests/acceptance/phase13/test_u9_literal_target_paths.py`; and the unit files
  `tests/unit/test_shell_guard_bounds.py`, `test_false_blocks.py`,
  `test_scope_tamper.py`, `test_debt_w1ba.py`, `test_debt_w4b.py`,
  `test_debt_w5.py`, `test_policy.py`, `test_verify_guard.py`, `test_approval.py`,
  `test_adapter_parity.py`, `test_project_root_binding.py`,
  `test_require_policy_enrollment.py`, `test_sandbox.py`, `test_commondir.py`,
  `test_codex_hooks.py`, `test_codex_hook_install.py`, `test_driver_adapters.py`,
  `test_runners.py`, `test_eval_runner.py`. No existing test is expected to change;
  if one pins an allow that this contract turns into a deny, the commit body lists
  it with the contract item that changes it.
- Intended narrowing (new denials of commands main allowed): the attack tables of the
  acceptance file; and the accepted false-block classes listed in the draft's
  "Known limits" (an unevaluable redirect target under a policy without a scope,
  such as `> "$TMPDIR/x"`; an unreadable line with a trigger of item 3.1; every non-listing archive command
  in the `stop_for_human` lane; brace-range words now counted toward
  `max_nontest_files`).
- Frozen spec sentences amended (by the freeze commit): `docs/specs/phase-0.md`
  "Known limits of phase 0" (the heuristic shell-write sentence gains a P13.U12
  sentence) and `docs/specs/phase-12.md` crosswalk row F4 (names this unit's
  implementation and acceptance).

**May touch.** `scripts/lib/shell_guard.py` (new top-level definitions only, plus
the one call in `_check_run_command` described in item 1; net `<= +450` lines),
new `tests/unit/test_shell_words.py` (reader, range and `time` grammar cases only),
`scripts/lib/README.md` (optional, word-neutral: the file is 8263 words against its
frozen 8265-word pin), `docs/FOLLOWUPS.md` (resolve lines 39, 40, 54 and 55; one new
line per known limit the draft lists as still open), `docs/PROGRESS.md`. Not
touched: `scripts/lib/guard.py` (stays `<= 2433` lines), `scripts/lib/policy.py`,
`scripts/lib/triage.py`, any existing definition of `scripts/lib/shell_guard.py`.

**Acceptance.** `tests/acceptance/phase13/test_u12_shell_words.py` (161 tests).

Full detail: `docs/drafts/phase13-shellwords/unit-u12.md`.
