# Plan: does blind review R1 find real bugs?

Written and pushed before R1 saw any of the 60 bugs. Nothing below changes after it. A repaired instrument is reported.

**Question.** Earlier panels planted one-line edits. Does R1 also find bugs that real projects had and fixed?

**Frozen version.** `832dfb1`, ballot 6, 16 modules (the default), 60 seconds per probe instead of 15, so that
a busy machine costs R1 nothing. Later R1 work is not included, and no code changes because of a miss.

## Bugs

- **Source:** the `filtered` split of [SWE-rebench](https://huggingface.co/datasets/nebius/SWE-rebench)
  (SHA-256 `b2f03721…7cfa`), 6,542 fixed issues with the authors' patches and tests.
- **Rules**, applied by [`select_bugs.py`](select_bugs.py) in a seeded random order, one bug per project: the project is
  in no earlier panel of this repository; the fix changes existing functions in exactly one source file; in the sandbox
  R1 uses, the authors' tests pass after the fix, twice, and at least one fails before it, twice, for another reason than
  a missing name or parameter; the project itself is not installed on this machine.
- Issues that ask for something new instead of reporting wrong behaviour are dropped by reading the issue text and
  the failure message. They are listed with the reason in [`dropped.json`](dropped.json).
- The first 60 that remain are in [`cases.json`](cases.json). No R1 or model output was used.

These rules favour R1: every test runs in its sandbox, with its packages.

## Three trees per bug

| Tree | Content | What it answers |
|---|---|---|
| `fault` | the project just before the fix | what a user would have got |
| `tested` | the same plus the authors' tests from the fix | can R1 find the bug when a failing test is already there |
| `fixed` | the fix and its tests | the 60 correct examples |

Every tree is a repository with a single commit, without history, issue text or labels.

## Scoring

- R1 sees one tree, builds its packet, `deepseek-v4.1-flash` votes once (temperature 0.2, 2,048 tokens, no tools).
  The second seed measures stability only. A lost or refused vote is a miss.
- **Hit:** an accepted defect inside a function that the fix changes, and the same check is not a defect on `fixed`.
- **Claims:** functions with an accepted defect on the buggy and on the fixed tree. Claims on `fixed` are wrong.
- Reported beside it: hits in any function, and bugs for which the packet offered a right option at all, which is the
  ceiling for a perfect voter.

**R1 qualifies** if on `tested`, seed 20270101, the lower end of the 95% Wilson interval of recall is at least 85%
(57 of 60) and precision is at least 90%. `tested` is the kinder condition; `fault` decides what may be promised to users.

| Result | Decision |
|---|---|
| qualifies, and finds more on `fault` than the plain agent | R1 may be described as a bug finder for Python |
| qualifies only on `tested` | R1 may be described as a way to explain failing tests, nothing more |
| does not qualify | no claim that R1 finds bugs; the owner gets a proposal what to stop or remove |

## Compared with

- **The authors' tests alone:** plain `pytest` on `tested` shows all 60 bugs, by the selection rules, without a model.
- **A plain agent:** Pi 1.12.0 with its four tools and the same model on `fault` and `fixed`, one run each, at most 60
  requests and 30,000 output tokens, up to 3 reports. A report counts as right when it names a function that the fix
  changes and its own proof script fails on `fault` and passes on `fixed`. Its other reports may be real bugs that the
  fix did not touch, so its precision is a lower bound.

## Conditions and limits

- One model request at a time, only with an empty server queue, server cache under 10% and load average under 48.
  At most 6 packets are built side by side, also only below that load.
- Checked before the run: the earlier hits of R1 in six projects of past panels reappear in this harness. In a pilot on
  three projects of past panels two plain agents ran out of 30 requests before they reported, so the limit became 60.
- Python only, one model, small to medium projects whose tests run without extra packages. The code may be in the
  model's training data, which would help both arms.

## Repairs during the run

- **Memory.** A plain agent process grew to 65 GB, and the system killed other programs on the machine. Each run now has
  a limit of 8 GB and all of them together 16 GB. 47 finished runs were kept. Four unfinished ones started again. After
  58 runs the limit was moved to one shared group, and the unfinished runs started again.
- [`forced.py`](forced.py) was written after the R1 result was known. It only explains the misses and decides nothing.
