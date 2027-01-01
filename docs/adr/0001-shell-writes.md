# ADR 0001: a sandbox, not shell parsing, is the boundary for shell writes

- **Date:** 2026-12-30
- **Status:** owner approved directory-only execution on 2027-01-01. Existing hooks and guard remain active.
- **Evidence:** [plan](../../tests/scenarios/shell_effects/PLAN.md), published as `4e9aff2` before the run, and
  [counts](../../tests/scenarios/results/shell_effects_20261230/report.json).

## Context

LCB limits which files an agent's shell command may write. Before a command runs, the guard reads its text in four
modules of 5244 lines, changed by 115 commits, 86 of them fixes. After the work, `guard` compares the finished tree with
the scope. For Claude Code, `sandbox-profile` also denies writes to policy paths, but it does not know the scope.

The question was whether reading the text is a boundary or whether the operating system should hold it.

## What was measured

800 generated commands and 400 real ones from Claude Code and OpenCode logs in five repositories. Each ran in bwrap over
an overlay, which records exactly what it changed. A breach is a real change outside the limits, whatever the command
looks like. Intervals are 95% Wilson.

| With a scope | Generated | Logged |
|---|---|---|
| Breaches the guard refused | 227 of 345, 66% (61–71%) | 9 of 13 |
| Harmless commands the guard refused | not usable, see limits | 73 of 387, 19% (15–23%) |
| Breaches in the sandbox | 0 of 800 commands | 0 of 400 commands |
| Harmless commands the sandbox left alone | 439 of 455 | 377 of 381, 99% (97–99.6%) |
| Breaches `guard` found on the finished tree | 344 of 345 | 10 of 13 |

With a policy and no scope the guard refused 76 of 130 generated writes to the protected directory.

- **What the guard misses** is ordinary, not clever: `perl -pi`, `awk -i inplace`, `sort -o`, `chmod`, `make`, any
  script, `xargs sed -i`. Everyday spellings were missed as often as indirect ones (63% and 69% refused).
- **What the later check missed:** one executable bit on the scope file, and three logged commands that only wrote
  Python cache files.
- **The logged refusals were read by hand.** Of the 73, five would have written outside the scope in their original
  place and three met a deliberate rule. At least 47 wrote only
  outside the repository (temporary folders, other work copies, notes) or wrote nothing.

## Decision

By the table fixed in the plan: the parser is not a boundary (D1 fails), the sandbox is (D2 holds), and the parser is not
a good hint as it stands (D3 fails).

1. **The boundary for shell writes is an operating system sandbox that knows the scope.** The repository is read-only
   except for the directories explicitly granted by `allowed_paths`. All Git metadata, protected paths and LCB state stay read-only.
2. **Keep `guard` on the finished tree for every host** (Stop hook and CI). It
   reports a breach and does not undo it, so uncommitted work can still be lost.
3. **The parser is frozen.** It gets no rule for a new way to write a file. Such reports are closed with a link here.
   Crashes and false refusals are still fixed.
4. **Changing parser refusals remains deferred.** The proposed change would refuse only a known literal target outside the limits.

**One deviation from the plan.** It said to shrink the parser to the small comparison parser. That one refused harmless
logged commands as often (86 of 387), so point 4 replaces it. On the same data, keeping only the certain refusals leaves
9 of 387, but the breaches refused fall from 227 to 140 of 345 generated and from 9 to 3 of 13 logged. This rule was
found after seeing the results: confirm it on new commands, and do not apply it without the sandbox.

## Approved directory contract

Use [sandbox-exec](../operations/isolation-backend.md#scoped-commands) explicitly for each command.
Recheck the recorded scope on every launch. Refuse single files, mixed scopes and protection conflicts before
starting the child. Never open a parent on behalf of a file. The command leaves all Git metadata read-only.
Automatic wrapping by individual hosts and any parser change remain separate decisions.
The counts above describe the original prototype. [Directory checks](../../tests/unit/test_scoped_exec.py) exercise the shipped mode.

## Constraints observed in the prototype

- **A scope that names single files.** Binding one file broke 76 of 126 correct edits, because `sed -i` and most tools
  replace the file by renaming. 82 of 357 paths in logged `triage` commands were single files. Such a scope has to open
  the parent directory and leave the rest to the later check, or be refused.
- **Git inside a mount.** Over an overlay, `cd src && git status` failed: git stops at a file system boundary. A bind
  mount from the same file system works.
- **The allowed directory itself** cannot be removed or renamed while it is a mount point.
- **Hosts.** Only a bwrap prototype on Linux was measured. How each host would start commands in it, including after
  `triage` changes the scope, is not tested. Claude Code leaves its working directory writable by default, so its
  profile has to be shown to narrow that.

## Limits of the evidence

- The generated mix is made up. Its rates compare the judges; they do not say how often agents breach a scope.
- Many logged commands used temporary folders that no longer exist, a network or a service. 244 of 400 exited with 0, 36
  timed out, and only six successful ones changed files git keeps. The best evidence that correct work survives is
  the generated set: 124 of 126 in-scope writes came out the same.
- The scopes of logged commands were assigned by rule, not taken from the work.
- Some generated writers changed nothing: `HEAD~1` equals the baseline, and one text was already in the file. Refusing
  them was right, so the generated "harmless" refusals say nothing.
- The strace reader first skipped relative paths of old system calls and disagreed with the overlay in 149 of 800 cases.
  After the repair all 149 were run again and agreed. No verdict uses strace.
- Codex and ZCode logs, macOS and other shells were not measured.

## Options not taken

- **Keep improving the parser.** A program can write any file without naming it in the command, so scripts, `make` and
  `python3 -c` stay out of reach, and each "cannot tell" refusal costs harmless work.
- **Delete the parser now.** Without a sandbox it is the only thing that stops a named mistake before it happens: 9 of
  13 logged breaches. 24 frozen acceptance files also test the hook.
- **Run each command in an overlay and copy back only allowed changes.** It would handle single files, but not commands
  that keep running, and it was not measured.
