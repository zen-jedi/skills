# ADR 0003: no claim that blind review finds bugs

- **Date:** 2027-01-01
- **Status:** decided. Ballot version 6 is removed in a change of its own.
- **Later:** the `review` command was removed on 2027-01-01 ([ADR 0004](0004-what-stays.md)). `67503b1` is the last commit
  on main that has it.
- **Evidence:** [plan](../../tests/scenarios/real_bugs/PLAN.md), published as `4eb84f2` before R1 saw any bug,
  [counts](../../tests/scenarios/results/real_bugs_20270101/report.json) and
  [every run](../../tests/scenarios/results/real_bugs_20270101/runs.jsonl)

## Question

Blind review (R1) reads one commit without its history, builds a list of claims from executed examples and lets a model
vote once. Earlier panels planted one-line edits. Does it find bugs that real projects had and fixed?

## What was measured

60 bugs from 60 Python projects outside all earlier panels, with the fix and the tests of the projects' own authors.
Frozen R1 `832dfb1`, ballot 6, `deepseek-v4.1-flash`, two seeds. Intervals are 95% Wilson.

| | R1, tree before the fix | R1, with the failing test | Plain agent, tree before the fix |
|---|---|---|---|
| Bugs found | 0 of 60 (0–6.0%) | 0 of 60 (0–6.0%) | 3 of 60, 5% (1.7–13.7%) |
| A right option offered | 0 | 0 | |
| Claims, with those on fixed trees | 0 | 0 | 58, of them 4 proved right |
| Fixed trees with a claim | 0 | 0 | 25 |

Both seeds of R1 gave the same result. Running the authors' tests shows all 60 bugs without any model, by the selection
rules. The plain agent is Pi 1.12.0 with the same model, one run per tree.

- **The bar was 57 of 60** on trees with a failing test already in place, and 90% precision. R1 made no claim at all.
- **The voter is not at fault.** No packet offered a right option, so a perfect voter would have scored 0 as well.
- **Where the bugs were lost:** the file was not selected (29), it was selected but nothing in it could be run (20), or
  examples ran and showed nothing wrong (11). 37 of the 60 bugs sit only in methods.
- **With the right file and the failing test handed over**, a check added after the verdict, R1 still saw 0 of 60 inside
  the fixed function and one elsewhere. In 45 cases it observed nothing.
- **The instrument works:** R1's earlier hits in six projects of past panels came back in the same harness.
- **Price:** 360 votes, 324,108 tokens, and 6,685 more lines of code since 25 December, all for ballot 6.

## Decision

By the table fixed in the plan, R1 does not qualify:

1. **No claim that LCB's review finds bugs.** The README says so next to the commands.
2. **Ballot version 6 is removed** with everything only it needs, its tests and its records. They stay in history at
   `58415bc`. Version 5, the default, keeps its output.
3. **The series stops.** No new example shapes, pairs or slots for blind review. A future proposal has to pass this
   plan on other bugs first.
4. Whether version 5 and the `review` command stay is decided by use in real work, together with the other commands.

## Limits

- Python only, one model, small to medium projects whose tests run without extra packages.
- Every bug is in one source file. Bugs across files were not tested, and nothing suggests R1 would do better there.
- The code may be in the model's training data. That would help both sides.
- Ballot 5 was not scored. Both versions run the same kind of examples, and version 6 offers more of them.
- **The plain agent was cut short.** In 72 of 120 runs it used up its 60 requests without writing a report, so its 3 of 60
  is a low estimate of what it can do. It needed 6,132 requests and one million output tokens. Its unproved claims may be
  real bugs that the fix did not touch. It does not show that a plain agent is good at this, only that R1 is not better.
