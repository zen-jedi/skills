# ADR 0004: which parts of LCB stay

- **Date:** 2027-01-01
- **Status:** measured, decided by the registered rule and carried out. The owner approved every removal except
  `sandbox-profile`. The [second count](#second-count-2027-01-02) proposes to remove the scope as well, which the owner
  has not decided. A count on sessions after the removals is still open.
- **Evidence:** [plan](../../tests/scenarios/real_use/PLAN.md), published as `90478d5` before the first replay, and
  [counts](../../tests/scenarios/results/real_use_20270101/report.json). The repositories and logs are private, so only
  counts are here.

## Question

Which parts stop real mistakes in the owner's work, and at what price in refused harmless work? The judges are the files
on disk, plain pytest and the later history of each repository. LCB's own verdicts do not count.

## Use

904 calls in ten sessions of OpenCode and ZCode, in five projects, between 28 November and 31 December 2026. 578 of them
come from one session. Codex, Claude Code and Pi used LCB only to develop LCB.

| Called | Commands |
|---|---|
| often | `triage` 354, `guard` 295, `verify` 295 |
| sometimes | `ground` 96, `scope` 72, `prove-test` 36, `review` 29, `worktree` 17, `validate` 15 |
| hardly | `pack` 7, `run` 6, `approve` 2 |
| never | `goldfish`, `sandbox-profile`, `conformance`, `project`, `deploy-qualify` |

No skill was opened in more than three sessions.

## What each part did

Shares are of harmless commits or commands, with 95% Wilson intervals. "Rate" is the sample of 300 commits, "search" the
150 other commits that delete test lines.

| Part | Real violations | Harmless work refused | Decision |
|---|---|---|---|
| Shell hook with a scope | refused 10 of 13 in 300 commands | 9 of 287, 3.1% (1.7–5.9%) | **keep** |
| Hook in a stopped lane | refused 11 of 13, the scope alone 10 | 39 of 287, 13.6% (10.1–18.0%) | remove this rule |
| `guard`, files outside the scope | saw all 13 afterwards | 1 of 300 | **keep**, the hook needs it |
| `guard`, `weakened_test` | 0 in 450 commits | 14 of 300, 4.7% (2.8–7.7%); search 43 of 150 | remove |
| `guard`, more than ten files | 0 in 450 commits | 27 of 300, 9.0% (6.3–12.8%) | remove |
| `guard`, missing `verify` receipt | 0 in 300 commits | 8 of 300, 2.7% (1.4–5.2%) | remove |
| `triage` stops for a human, `approve` | none of 35 stops was decided by a signed approval | agents ran `triage` again until it passed | remove |
| `triage` and `scope` as the record of allowed paths | | | **keep**, the hook needs it |
| `verify` | 284 runs, 6 failures, all visible in the bare command | | remove |
| `ground` on given citations | 8 wrong line numbers in 96 calls | | **keep** |
| `ground --diff`, missing files | 1 in 300, 1 in 150 | 110 of 299, 36.8% (31.5–42.4%) | remove |
| `ground --diff`, renamed or removed names | 0 in 300, 1 in 150 | 2 of 300, 0.7% (0.2–2.4%) | **keep** |
| `ground --diff`, its other reasons | 0 in 450 commits | | remove |
| `prove-test`, test passes on the old code | 2 in 37 fix commits, both refused | 0 of 35 | **keep** |
| `prove-test`, its other reasons | none | 10 of 35, 28.6% (16.3–45.1%) | remove these reasons |
| `review`, ballot 5 | 0 findings in 29 calls | | too little data, see [ADR 0003](0003-blind-review.md) |
| `worktree`, `run` | 23 calls, nothing to judge | | too little data |
| `goldfish`, `sandbox-profile`, `conformance`, `deploy-qualify` | never called | | too little data |
| `validate`, `pack` | they build and check LCB itself | | **keep** |
| `project build` | | | **keep**, [ADR 0002](0002-build-skill.md) |

**The hook in real sessions was worse than in the replay.** Of 113 recorded refusals, 65 stopped nothing: a word that is no
file (16), reading during a stop (16), `/dev/null` and the like (11), temporary files and notes (20), a changed directory
(2). Eleven met LCB's own files and eight were writes during a stop. 29 named a real file outside the scope, but 23 of
these files were committed within a day: the scope had been too narrow. Later versions removed several of these causes,
which is why the replay with today's code refuses less.

**`prove-test` is right when it says the test already passes, and too strict otherwise.** Five of its ten wrong refusals
were import errors on the old code, which is what a test of new code has to show. Four were files in which it counted no
test. In four of the ten, one of several files did pass on the old code, but that was not the reason it gave. In the logs
it was called 36 times and refused almost nothing.

## What was removed

Too little data is not counted as a benefit, so those parts went as well. Each part is one change of its own, with the
tests and documents that belong to it. The specifications keep their text. [PROGRESS](../PROGRESS.md) marks the units.

| Change | What went with it |
|---|---|
| `ground --diff` down to removed names | |
| CI rehearsal of `deploy-qualify`, then the command | |
| `conformance` | |
| `weakened_test` | the local check that a locked test still runs; CI and the hook still refuse |
| `prove-test` down to one reason | any failure on the old code now counts as proof |
| `goldfish` | |
| `worktree` | LCB refuses every linked git worktree |
| `run` | `project slice` and `--verify-seconds`; the journal stays for `project build` |
| `review` | the skill `lcb-deep-review` stays and needs no command |
| File cap | |
| `verify` and its receipt | the hooks no longer ask for a receipt |
| Stops for a human and `approve` | no approval opens a protected path locally; the signed waiver in CI stays |

`sandbox-profile` stays although nobody called it: [ADR 0001](0001-shell-writes.md) names a sandbox that knows the scope as
the real boundary for shell writes.

`67503b1` is the last commit with all parts.

## Limits

- **Few users.** Ten sessions, and the largest holds 64% of the calls.
- **The violations of the hook are weak evidence.** Seven of the 13 are `git stash` over a tree with other changed files,
  five remove LCB's own state and one writes a real file. The scope was set by rule and did not come from the work.
- **53 of 300 replayed commands hit the time limit.** Without them the hook refused 9 of 11 and 2.5% of harmless ones.
- **Commits are finished work.** What a check prevented before the commit shows only in the logs. In them OpenCode met
  `weakened_test` in four calls. Whether those tests would have been lost is not known.
- **The judge can miss.** A violation nobody noticed looks harmless. One deleted test name did come back later, in a merge
  of 5,269 files where the same name was used for another test.
- The count has to be repeated on sessions after the removals. Until then this is provisional.

## Second count, 2027-01-02

The rule was [published first](../../tests/scenarios/real_use/PLAN2.md) as `d21c0f7`. Every logged command and edit was
judged by `67503b1` (before the removals) and `7b93a46` (after), at its own commit and scope. Counts are in
[the report](../../tests/scenarios/results/real_use_20270102/report.json).

**The removals made nothing worse.** 42 commands and 216 edits that *before* refused now pass, and all of them were
harmless or wanted. Nothing is refused only by *after* (exact McNemar p < 0.001).

| Part | Real mistakes stopped | Harmless work refused | By the rule |
|---|---|---|---|
| Shell hook | 73 of 3,067 commands, all of them an agent clearing LCB's own state; in work files 0 | 131 of 2,992, 4.4% (3.7–5.2%); 103, 3.4% (2.8–4.2%) after the repair | repaired, **keep** |
| Edit hook | 1 of 1,065 edits, a draft the agent deleted itself | 110 of 1,064, 10.3% (8.6–12.3%) | **propose removal** |
| `guard` on the finished tree | 0 in 94 trees and 300 commits | 22 trees, 1 commit | **propose removal** |
| `ground` on citations | 13 wrong line ranges | none clear, 3 not settled | **keep** |
| `ground --diff` | 0 in 300 commits | 0 | **propose removal** |
| `prove-test` | 0 in 37 new fix commits, 2 in all 74 | 0 | too little data, the owner decides |
| `sandbox-exec` | | starts for 0 of 132 logged scopes | needs a committed policy; no repository has one |
| `sandbox-profile`, `project build` | never called | | too little data |

**Read beside the rule.** The shell hook passes only because the rule counts LCB's own state. 67 of those 73 commands came
after a commit or push, when the agent was done and threw the scope away. In the work files of these logs the scope stopped
no mistake that lasted. What it did stop was work that was wanted: 108 refused edits went to files that were committed
within a day. If the edit hook and `guard` go, the shell hook protects a scope that nothing else enforces. So the
proposal is to remove the scope as a whole: both hooks, `guard`, `triage` and `scope`. That needs the owner, because
frozen tests pin it.

**Code no real command needed.** 19 of the hook's 133 refusal texts ever appeared. In the five modules that read shell text,
61 functions with 1,384 lines were never entered by any logged command or edit. Frozen tests reach 12 of them (266 lines),
the other 49 (1,118 lines) are reached by unit tests only or by nothing. Their removal is proposed, listed by name in the
report. If the scope goes, they go with it. This says they are rare here, not that they are wrong.

**Limits.** One session holds 92% of the commands. The agents knew that a hook was watching, so what they avoided is not
in the logs. 4,132 of 6,269 answered items were judged; the rest had no certain scope. That exclusion came after some
verdicts were known. Without it the edit hook has 13 real refusals in 4 files against 410 false ones, still over the limit.
The installed copies in use are older than the removals, so the third count has no data until they are updated.
