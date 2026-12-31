# ADR 0002: no claim that LCB helps an agent write new code

- **Date:** 2027-01-01
- **Status:** decided and applied to `lcb-greenfield-build` and the README
- **Evidence:** [plan](../../tests/scenarios/build_pairs/PLAN.md), published as `35575f2` before the first counted run,
  [counts](../../tests/scenarios/results/build_pairs_20261230/report.json) and
  [every run](../../tests/scenarios/results/build_pairs_20261230/runs.jsonl). The round 1 result and the short skill were
  published as `3284695` before round 2.

## Question

Does Pi build working code more often with LCB than without it? The judges are the tests that the authors of other
projects wrote for their own code. LCB's own checks do not count as proof.

## What was measured

**Modules.** 82 modules from 43 public Python libraries had their function bodies removed. Pi 1.12.0 with
`deepseek-v4.1-flash` rebuilt them with and without LCB, twice each, with the same task, seed and budget. Differences are
means over tasks, intervals are 95% over libraries.

| | Plain Pi | With LCB | Difference | p | Tokens with LCB |
|---|---|---|---|---|---|
| Round 1, full skill, 44 tasks | 26 of 88 | 28 of 88 | +2.3 points (−5.0 to +9.2) | 0.76 | +53% |
| Round 2, 72-word skill, 38 other tasks | 19 of 76 | 18 of 76 | −1.3 points (−5.6 to +3.1) | 1.00 | +39% |
| Share of target tests, round 1 | | | +2.1 points (−2.1 to +5.8) | 0.34 | |
| Share of target tests, round 2 | | | +0.4 points (−3.6 to +5.0) | 0.87 | |

**With thinking `high`** (first 20 tasks of round 1, full skill, one run per arm, no threshold): plain 9 of 20, with LCB
8 of 20, −5 points (−29 to +16), +11% tokens. Thinking raised both arms alike; with it off the same tasks passed in 13
and 15 of 40 runs.

**The driver.** `project build` against plain Pi on 45 records CLI contracts, judged twice, once without LCB code.

| | Plain Pi | `project build` | |
|---|---|---|---|
| Correct | 40 of 45 | 45 of 45 | +11 points (+1 to +23), exact McNemar p = 0.06 |
| Tokens | 956,168 | 36,680 | 26 times fewer |

## Why the skill did not help

- **Its own gates found almost nothing.** In round 1, 49 runs called `triage` and 27 `guard`; neither exposed a fault
  that was then fixed. `guard` refused 18 of those runs over its own bookkeeping, and 25 runs were told to wait for a
  human. Agents then rewrote `scope.json` (9 runs), deleted `.lcb` (18) or tried to approve themselves (7, all refused).
- **Agents that were told to test first did it, and it changed nothing.** With the short skill 53 of 76 runs wrote a
  test file before the code, against none without it. The pass rate stayed the same. An agent that misreads the
  documentation writes the same misreading into its test.
- **The last step was mostly skipped.** 20 of 76 runs called `verify`.

## Decision

By the table fixed in the plan:

1. **No claim that LCB helps an agent write new code.** The README says so next to the skill.
2. **`lcb-greenfield-build` keeps only the `project` commands** and names the one contract they support. Waves, triage,
   guard and the report are gone from it. The commands themselves stay for the uses this comparison did not test.
3. **`project build` stays.** It passed the registered rule: the lower bound is above −10 points and it needs under half
   of the tokens. This speaks for `records-cli-v1` only.

The frozen tests for the skill pass unchanged. Two routing prompts asked for this skill for an inventory module; both now
name the records CLI. The number of prompts stays 61, so earlier routing results remain comparable by count.

## Limits

- **A small gain could be missed.** In simulations each round finds a gain of 25 points in 95% of cases and one of 15
  points in 40%. The round 1 interval still allows +9 points, the round 2 interval +3.
- **One cheap model on one host.** A different model may use the skill differently.
- **Short tasks.** 40 to 200 removed lines in one module. Long work, refactoring and review were not tested, so nothing
  here speaks about the other six skills.
- **The model may know these libraries by heart.** That applies to both arms.
- **The driver's retries were not tested.** Every build passed at the first attempt. A retry gets the failed check but not
  the failed code (`scripts/lib/build.py:prompt`); whether that helps is open.
- **Three of the five plain failures** accepted an empty `value`, which the contract forbids. The other two rejected extra
  fields, which the contract does not settle clearly.
- **Repairs during the run** are listed in the plan. Four single outcomes of round 1 were seen in a log before it ended;
  nothing was changed because of them. Counting judge timeouts as failures gives the same differences.
- **The new description was not tried on a live host.** Only the offline routing checks ran.
