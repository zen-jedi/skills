# Phase 13 — One shell token stream for the pretool guard

**Frozen 2026-12-17.** Both decisions in section 4 were approved by the owner.
The acceptance file is `tests/acceptance/phase13/test_u25_shell_tokenizer.py`.
The pre-implementation commit is separate from the implementation and keeps
P13.U25 unchecked until the acceptance and regression gates pass.

### P13.U25 — Shared lexical boundaries and compound write checks

**Baseline.** `2ea8b8e61c1640490b0864a03bcd98ca6b3007fa` (W22, PR #106). The evidence
below uses the public hook at that commit. `docs/FOLLOWUPS.md` entries are identified by
wave because line numbers move.

| Reference | Evidence and consequence |
| --- | --- |
| [18] W18, PR #92 | The first visible write does not establish what the rest of a script does. Check all six recorded residuals, including a quoted operator as an argument, a comment, a subshell cwd, `parallel` and fish. |
| [19] W19, parked `655e15d` and both review rounds | A second scanner missed writes, treated harmless loops as writes and lost a policy denial on nested fish. Preserve the reproductions and controls. Do not import the parked implementation. |
| [20–22] W20, W21, W22 and PR #97 | An occurrence owns its cwd and budget. Identical text can occur in quoted data and in executable positions or run twice in different directories. A set of substrings cannot identify checked commands. |
| [12] `docs/drafts/phase13-shellwords/` | U12 pins `_SHELL_SPLIT_RE`, seventeen definitions in total and the initial 283 lines of `_check_run_command`. A byte-preserving additive pass is incompatible with retiring the old reader. U12 remains a draft. |
| [1,12F4] `docs/specs/phase-1.md` P1.U1 and `docs/specs/phase-12.md` P12.U5 | Keep all existing refusals, bound the work, and preserve benign ordinary commands. These are frozen requirements. |

**Why one stream.** On the baseline `shell_guard._check_run_command` and
`_command_is_read_only` split the same text with `_SHELL_SPLIT_RE`. The positional walk
uses `positional_params._scan_segments` and the wrapper checks reconstruct argv from
strings. W22 compensates for cut fragments in another pass. A command must have the
same boundaries for read classification, state protection, target extraction, positional
arguments, wrappers, and directory tracking.

#### 1. Authority and data flow

1. For a pretool invocation with a scope or a committed policy, build one immutable
   stream for the submitted source. Use it for every consumer above. Child shell source
   such as the script argument of `bash -c` gets its own stream, exactly once per
   occurrence. Walking a branch, projecting argv, checking another cwd or enforcing a
   second rule must not rescan the source. A repeated command at a second offset is a
   distinct occurrence. Track source identity, offsets, parent context and possible cwd
   together. Never deduplicate decisions by text.
2. `scripts/lib/shell_tokens.py` exposes the internal function `tokenize(source)`. Return an
   immutable tuple of immutable tokens or raise `ShellSyntaxError` if a complete accounting
   of the source is impossible. A token has `kind`, half-open Python string offsets
   `start` and `end` into that source, `value` and `quoted`. Offsets count Unicode code
   points. Tokens are ordered and disjoint. Apart from horizontal whitespace, account
   for the whole source. Preserve quote and expansion provenance per word part so
   unquoted globs and quoted literals remain distinguishable. A cooked string alone
   cannot represent unknown expansions.
3. Use the module entry point from the live guard. Its consumers take tokens, spans or
   projections of that stream. Retire the live regex splitter and the independent
   positional scanner. Do not re-split raw shell segments with `shlex`, regexes or
   whitespace, join argv into new shell commands, or recover after an error by trying
   the old reader. Tool-specific option parsing (including `env -S`) works on existing
   argument boundaries and can parse the tool's own value grammar. Existing helper
   APIs tested in isolation, including the `amp=False` projection, may remain as views
   of the same scanner. No second shell grammar behind a compatibility name.
4. Retain the four P1.U1 functions in `shell_guard.py`, its dependency direction, the
   existing host adapters and the write callback. Use only the Python standard library
   in shipped code. Never execute, source, translate through the environment, or send
   input to a shell for validation. No shell or external parser dependency.

#### 2. Lexical and grammatical contract

- `WORD` holds one argument, including an empty quoted argument. Concatenate adjacent
  quoted, escaped and plain fragments. Preserve spaces within words, remove quoting
  for a static value and mark a protected fragment with `quoted=True`. An unquoted
  backslash followed by newline continues the word. Single quotes are literal.
  In double quotes only the shell's special escapes lose their backslash. An escaped
  operator, `'>'`, `"a;b"`, and a hash within a word stay data.
- `RESERVED` is contextual. Recognize loop, function, conditional, case and grouping
  words only at unquoted grammar positions. `echo done` and `grep -w for src/a.py`
  have ordinary arguments. Treat `( )` in a function header and `)` ending a case
  pattern according to their enclosing production. Preserve nested scopes.
- `OP` uses longest applicable matches for newline, `;`, `;;`, `;&`, `;;&`, `&`, `&&`,
  `||`, `|`, `|&`, `(` and `)`. Both sides of a pipeline are executable. A single `&`
  terminates a background list. `|&` is one pipe. An operator's value is its spelling.
- `REDIR` preserves a contiguous fd prefix and the operator. Recognize `<`, `>`, `>>`,
  `>|`, `<>`, `<&`, `>&`, `&>`, `&>>`, `<<`, `<<-` and `<<<`. A redirect consumes its own
  following word even without whitespace. Keep both out of positional argv. For
  `2>&1&` emit `REDIR(2>&)`, `WORD(1)`, `OP(&)`. Descriptor duplication and closing
  do not write files. Check actual file redirects, including ones before the command.
- `COMMENT` starts at an unquoted `#` at a word boundary and ends before the next
  newline. Quotes, operators and keywords inside it have no grammatical effect.
  A following newline resumes the surrounding program.
- Queue here-documents in declaration order and consume them after the header
  newline. Each `HEREDOC` span includes its terminating line and any final newline.
  Perform quote removal on the delimiter, including mixed quoting. `<<-` ignores
  leading tabs for matching. Any quoted delimiter part sets `quoted=True` and
  disables expansion of the body. For unquoted delimiters inspect executable
  substitutions in the body. Text passed to a reader is data. Input used as script
  source by a shell is executable even with a quoted delimiter. Refuse if that
  source cannot be bounded. A here-string does not queue a body.
- Balance substitutions, backquotes, groups and their local quotes. Preserve
  arithmetic expansion as part of a word. `<<` inside arithmetic is a shift.
  Treat a nested command substitution as executable source, including one inside
  double quotes. Index spans in the owning source, never in a flattened string.
- For `$'…'`, decode supported escapes before classifying command names and targets.
  An undecodable or NUL-bearing fragment in a command or write position is unsafe.
  Do not assume lookup of `$"…"` yields a fixed translation. Refuse an unresolved
  executable or write position. Ordinary quoted data in a proven read stays data.

#### 3. Effects, paths and limits

Inspect every reachable simple command in sequences, pipelines, both conditional arms,
loop headers and bodies (`for`, `select`, `while`, `until`), case arms, groups, subshells
and function bodies. Account for both function spellings and optional whitespace.
Do not simulate a loop, execute a branch, or infer read-only status from the first
command. Check each body structurally once. A nested write, output redirect or
unresolved writing command prevents a read-only classification. Keep the proven reads
in `READS` allowed, including a read-only loop over dynamic input.

Use the existing write, state, locked-test, scope and policy checks on static targets.
Carry the segment cwd through redirects, substitutions and wrappers. A child group
running in a subshell and a backgrounded directory change cannot move the parent cwd.
A brace group shares its caller's cwd. Check every plausible cwd on uncertainty or
refuse if the write cannot be bounded. Do not apply a later `cd` to an earlier
occurrence. Preserve conservative refusals already made by the guard.

For a writing script bind the shell's positional inputs, including `$0` when referenced,
aggregates, indirect/sliced forms and implicit loop inputs. Preserve argv boundaries
through `parallel -j 4 … :::` and the existing wrapper readers. Recognize fish's `$argv`
without treating its first input as a Bash script name. An unresolvable write in these
forms must deny. Never interpolate a supplied value into script syntax. Keep W18–W22
denials even when an inner command is in a different shell dialect.

**Approved cost.** In a guarded loop or function, refuse a dynamic write operand even
if the visible iteration list contains only an in-scope name. That list does not prove
the value at the write. A static in-scope target still uses the ordinary write check.
Do not refuse all loops, functions, redirects or shell scripts. A missing terminator
for a compound command or here-document, an incomplete writing script, or a scanner
error in guarded input denies with an actionable reason.

Keep the existing benign incomplete-quote case in
`tests/unit/test_shell_guard_bounds.py::test_ambiguous_quoting_without_state_mentions_is_unchanged`.
An unfinished final literal in an otherwise plain `echo` may be represented by an
explicit incomplete word covering the remainder. This only permits inert literal text
with no other command, expansion, redirect, or state reference. Never fall back to
splitting a prefix. The companion state-path refusal retains its existing reason.
When neither policy nor scope is present the unenrolled hook keeps its current behavior.

Keep the existing limits of 256 command segments per source, four nested shell-script
levels, 16 alternative directories, 4,096 glob entries and 4,096 shared work units.
All child checks and wrappers share the parent's remaining work. Preserve W21's
additional re-read allowance of `2 * len(original_line) + 8192` characters per invocation.
Charge before descending or expanding. Use a bounded stack or an explicit refusal
before interpreter recursion is exhausted. Refuse overflow and any incomplete or
unsupported structure that could conceal an effect. A checked prefix never suffices.
No Cartesian replay of all source text for all possible directories.

#### 4. Compatibility and approval

- P1.U1's no-loosening rule stays in force. Correct lexical classification alone
  cannot turn an earlier denial into an allow. In particular, comment text must
  not produce executable tokens even where a prior conservative denial is retained.
  Preserve that decision separately from the grammatical interpretation. Removing
  an old false block requires its own adjudication outside this unit. The owner
  approved only the two conditional Bash reader exceptions in
  [P13.U18](phase-13-bash-reader-options.md) on 2026-12-21. Keep historical
  refusal messages and precedence where pinned, including the P12.U5 git option checks.
- U25 supersedes the byte pins and additive-only construction of the unfrozen U12
  draft. Preserve U12's behavioral cases, including redirects, brace ranges,
  `time -o` and stop-lane archives. Recheck their baseline separately before any
  U12 freeze. U25 does not claim those features are delivered. No existing frozen
  test, P1.U1 requirement, skill instruction or host protocol is superseded.
- The owner approved conservative refusal of unresolved writes in compound bodies
  as specified in section 3. Read-only bodies and provable static targets keep the
  stated controls.

#### 5. Acceptance and measured baseline

The test file is self-contained apart from the repository's existing phase-13 helpers.
The fixture commits its policy at HEAD and creates actual scopes through `triage`.
It sends a Bash request as JSON to `guard --mode hook-zcode-pretool`. The test never
runs the submitted command. Each decision must have exit status zero, valid JSON,
the correct event and an explicit decision. A refusal must carry the matching reason,
`continue: false` and a `Next:` hint. A generic hook crash is a failure.

`policy` protects `migrations/**` without a scope. `scope` adds a direct scope allowing
`src/**` and `tests/**`. Additional controls use the same direct scope without a policy,
a policy with a `stop_for_human` scope, and neither policy nor scope. The two base
modes cover every command. Twelve cases also run in the other three modes.

| Test group | Items | Already meet the contract | Still need a denial or the scanner |
| --- | ---: | ---: | ---: |
| `test_w18` | 12 | 7 | 5 |
| `test_w19` | 46 | 11 | 35 |
| `test_occurrence` | 6 | 2 | 4 |
| `test_read` | 36 | 36 | 0 |
| `test_boundary` | 76 | 60 | 16 |
| Token spans, here-documents and live reader | 3 | 0 | 3 |
| Total | 179 | 116 | 63 |

At the pinned baseline, W18's `later-write` and `quoted-operator` already deny in both
base modes. `comment-quote` still allows in both. `parallel-jobs`, `fish-argv` and
`subshell-cwd` allow only under policy alone. Keep all six as regression checks.
For W22, `decoy` must deny under policy alone, `middle-cwd` must deny under the
direct scope and stay allowed under policy alone, and `pipe-both` must deny in both.
A separate W23 change to `|&` can turn the last two failures green without changing
these expectations. The `comment-policy` pin is a historical refusal. The typed
stream must still represent the comment as data.

Reproduce from the checkout root on each supported CI interpreter with the project's
test dependencies installed:

```sh
python -m pytest -q -p no:cacheprovider tests/acceptance/phase13/test_u25_shell_tokenizer.py
```

On the baseline, 60 hook decisions are allows where this contract requires denial.
The other three failures must be explicit missing-scanner assertions. Collection
errors, skipped tests, exceptions, timeouts and malformed results are never evidence.
No expected-failure markers. After implementation require all 179 green on Python
3.11 and 3.14, including the real hook checks, the source spans and the scanner
failure injection. The live-reader check temporarily traps both legacy splitters
and traces a harmless nested script at the module boundary.

**Independent regression gate.** Run the existing P1.U1 decision corpus, P12.U5,
`test_shell_guard_bounds.py`, `test_cwd_budget.py` and the W18, W20, W21 and W22
unit suites unchanged. Include subsequently merged wrapper and pipeline checks.
Preserve W21's charged-character test and W22's segment bound. Run the same cases
on the integration base and the candidate with identical policy, scope and files.
Reject any deny-to-allow change outside the two approved U18 cases. No decision in
the frozen U25 corpus may change. Investigate any new refusal outside the enumerated
effects. Re-measure on the freeze base if it advances. Never use aggregate counts
to replace the identity of a changed case.

**Implementation boundary after freeze.** The guard may add `scripts/lib/shell_tokens.py`
and adapt `shell_guard.py`, `positional_params.py` and `wrapper_writes.py`. Keep tool
option semantics with their existing owners. The contract is bounded pretool analysis.
It does not claim full Bash or fish evaluation, interpreter isolation or protection
against arbitrary same-account code execution.
