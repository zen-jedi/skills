# Plan: does LCB help an agent build?

Written and pushed before the first counted run. Nothing below changes after it. A repaired instrument is reported.

**Question.** Does Pi build working code more often with LCB than without it?

## Part A: the build skill

- **Tasks:** [`tasks.json`](tasks.json), 82 modules from 43 public Python libraries at pinned commits. `gen.py` removed
  the bodies of 2 or more documented functions, 40 to 200 lines per task, and kept signatures and docstrings. The test
  files that notice the loss are taken out of the checkout. Selection used only seeds, sizes and whether the authors'
  tests run here; no model output.
- **Judge:** the authors' own tests in a clean copy that takes nothing from the agent except non-test Python files.
  A run passes when every target test passes and no other listed test breaks.
- **Rounds:** round 1 has 44 tasks from 22 libraries, round 2 has 38 from 21 other libraries. Seven more libraries were
  used up by the pilot.
- **Arms:** `plain` is Pi 1.12.0 with its four tools. `lcb` is the same plus LCB at `b9c5f92`: the seven skills, the
  command line and an explicit call of `lcb-greenfield-build`. Task text, seed and budget are identical.
- **Runs:** two per task and arm, the arm order alternates.
- **Model:** `deepseek-v4.1-flash`, temperature 1, thinking off. One model request at a time over everything, only while
  the server queue is empty and the load average is under 48.
- **Budget per run:** 60 requests, 60,000 output tokens. A run that uses it up is judged as it stands.
- **Isolation:** bwrap without network, home or system Python packages. Only the relay socket leaves the sandbox.

**Primary measure:** mean over tasks of the pass rate with LCB minus the pass rate without it. The p value is a
two-sided sign flip over libraries, the 95% interval a bootstrap over libraries.

| Result | Decision |
|---|---|
| difference above 0, p < 0.05 | The skill helps; it stays as it is |
| anything else, round 1 | Shorten the skill by the rule below and repeat once on round 2 |
| difference above 0, p < 0.05, round 2 | The short skill replaces the long one |
| anything else, round 2 | No claim that LCB helps building. The skill keeps only what a plain agent cannot do, the `project` commands; frozen tests that pin its text need the owner |

**Shortening rule.** From the round 1 transcripts, count for each step of the skill the runs that carried it out and the
runs where it exposed a fault that the agent then fixed. A step that fewer than one run in five carried out, or that
never exposed a fault, is removed. What remains is written in at most 120 words.

## Part B: `lcb project build`

The driver supports one contract, `records-cli-v1`, in three storage formats, so this part speaks for that contract only.

- **Pairs:** 15 seeds (101 to 115) in each of 3 formats, 45 pairs.
- **`plain`:** Pi with its tools in the repository made by `project init`, told to implement the contract.
- **`lcb`:** `project build` with its default three attempts. A small local server speaks the OpenCode session API and
  passes each prompt to the same model. The adapter pins the label `glm-5.3`; the model is deepseek.
- **Equal information:** the driver tells its model that an internal blank line rejects the batch, which the contract
  leaves out. The plain prompt says it too.
- **Judge:** `tests/scenarios/release_matrix/judge.py` as in wave 4. It shares code with the driver's own checks, so `indep.py`, written
  from the contract without LCB code, is the second account, and a pass needs both.
- **Decision:** the driver is worth keeping if it passes more often (exact McNemar p < 0.05), or if the lower 95% bound
  of the difference is at least -10 points and it uses at most half of the tokens. Otherwise its removal is proposed.

## Also reported, without a threshold

Share of target tests passed, tokens, requests, runs that call `lcb.py`, exhausted budgets, and a check with thinking
`high` on the first 20 tasks of round 1, one run per arm. That check has 120,000 output tokens per run.

Only failures of the instrument (server or transport error, judge timeout) are repeated, at most twice, and counted.

## Before the run

- Pilot, not counted: 17 tasks from 7 libraries, plain only. Passed 5 of 17 with thinking off; the check with thinking
  `high` was stopped after 4 runs (2 passed) because each took four to six times longer. Three tasks were also tried with
  LCB; one of those four runs called `lcb.py`. The driver was tried on seeds 11 and 12.
- Controls on all 82 tasks: the stub fails in 82, a forged test file and `conftest.py` are ignored in 82, the original
  module passes in 82. In the sandbox `triage`, `verify` and `guard` work, the network is unreachable, and
  `/opt/lcb` exists only in the LCB arm.
- Limits known in advance: library code may be in the model's training data for both arms; docstrings do not settle
  every detail the hidden tests check; one model and one host.

## Repairs

- 2026-12-30, before any result was read: the wait for a free server counted towards the wall limit of a run, and Pi
  could give up on a long wait and send its request twice. Both would hurt the arm with more requests. The relay now
  answers at once with comment lines, and waiting is excluded from the limit. The runs made until then (4 finished) were
  set aside unread and round 1 started again.
- 2026-12-30, after 9 runs of round 1, none read: the code also demanded at most one running request of other users,
  which this plan never said and which stopped the work for an hour. It now asks what the plan says, an empty queue,
  and a server cache under 10%. The finished runs stay, the 3 unfinished ones start again.
- 2026-12-30, after 11 runs of round 1, none read: the owner raised the load limit from 48 to 80, because other builds
  on the machine kept it above 48. Everything else stays.
- 2026-12-30, after 15 runs, none read: saving a patch with binary files crashed after judging, so both arms of one task
  are run again. Six agents instead of three work side by side; the model still gets one request at a time. The wall
  limit, not stated above, is 3600 seconds of the agent's own time; the longest run so far took 488.
- 2026-12-30, after round 1 ended, before its totals were computed: three attempts of `plain` were repeated because the
  judge timed out, as registered. `rejudge.py` shows that all three hang again, so the agent's code hangs and the
  repeats gave `plain` extra tries. The registered count stays the primary one; `analyze.py --strict` counts the first
  attempt as failed and is reported beside it. `analyze.py` also counted the set-aside attempts themselves; it now
  skips them. The outcomes of four single runs were seen in a log during the round; nothing was changed because of them.
