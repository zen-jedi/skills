# Blind R1 review of generator yields and documented digit order

## Scope

The [preceding comparison](r1-triplet.md) missed two injected changes before voting. This repair is confined to the v6 observer. Each reviewer saw a single root commit without a remote, parent, reference version, changed lines, expected answers or scoring metadata. The edited examples below are controlled faults in snapshots of releases. They do not imply defects in those releases.

* [shortuuid 1.0.13](https://github.com/skorokithakis/shortuuid/blob/16374d288c796faa2aee5789ed649c3ed7cdd9be/shortuuid/main.py#L10-L26) documents a most-significant-digit-first conversion directly on the helper. The observer checks that helper independently of the wrapper. For each of two alphabets it checks two single digits, then constructs two non-palindromic numbers with exchanged high and low digits. It reports a reversal only when all four multi-digit results are exactly backwards and all controls pass. For instance, 5 in base 3 with alphabet `abc` must yield `bc`, but the edit yields `cb`.
* [backoff 2.2.1](https://github.com/litl/backoff/blob/d9d80a92d5a4483373acdaf9faa4068c85b3d268/tests/test_wait_gen.py#L33-L38) creates a generator, primes it and checks successive values in a loop. The observer links the assignment through the package export, then requires the same suspended generator frame, definition, failing test frame and scalar comparison. The edited generator yields 2 where the test expects 1. Constructing the generator alone provides no such evidence.

The [negative controls](../../tests/unit/test_review_generator_evidence.py) cover conditional or missing documentation, failed digit controls, partial reversal, reassignment, shadowed calls, ambiguous assertions, xfail, type mismatch and unrelated failures. The observer deliberately leaves other protocols and implicit ordering conventions unresolved.

## Protocol

The [registration](../../tests/scenarios/results/r1_callers_20261229/registration.json) for `skills-r1-blind-callers-v1` was posted in chat on 2026-12-29 at 11:29:09 UTC+05 with SHA-256 `72626e67971185ef22b921e9ef8837838cee0f86ebed1ba4d0b5909eacc3fbf9`. First submission was at 11:29:34 local time. The [plan](../../tests/scenarios/results/r1_callers_20261229/plan.json) fixes revisions, snapshot hashes, edits, controls, slot order, budgets and scoring.

Baseline `6965c8c` and candidate `431b888` received the same 48 roots across 16 projects. Each project supplied clean, edited and neutral versions. The scorer independently checked a changed input and an unaffected input. The six new projects had no prior registered scores. The ten historical projects cover the two targets and nine retained edits. All 96 packets were built afresh with a limit of eight modules and 20 seconds per isolated probe.

Two common seeds (970023 and 970029) covered every snapshot in randomized pairs. Two additional seeds (970031 and 970043) covered all six target snapshots. Repetitions measure stability, not independent projects. Each of the 216 slots allowed 2,048 generated tokens with no retry after submission. The isolated Pi 1.12.0 client had only loopback, no Ponytail, tools, extensions or saved sessions. The broker checked k3s resources, endpoint, model identity, queue and vLLM 0.35.0 before each request to deepseek-v4.1-flash.

A hit requires a replayed primary defect claim on the edited component within its function span. Multiple examples for one component count once per vote. Claims on clean and neutral versions enter the precision denominator. Qualification requires at least 85% recall and 90% precision. This small purposive panel cannot estimate population performance.

## Transfer to new projects

Both common seeds gave the same outcomes. Counts are per seed.

| Stratum | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | ---: | ---: | ---: | ---: |
| Public releases | 0/3 | 0/3 | Undefined | Undefined |
| Constructed projects | 1/3 | 3/3 | 1/1 | 3/3 |
| Combined | 1/6 | 3/6 | 1/1 | 3/3 |

**General qualification fails.** All gains came from the designed cases. Both versions detected the doctest change in cindersteps. The candidate also caught the wrong second yield in lanternrows and the digit reversal in glyphmeter. Neither version attributed the unrelated failure after iterator reassignment or reported the conditional digit-order example.

The [packets](../../tests/scenarios/results/r1_callers_20261229/packets.jsonl) locate all three new release misses before the vote. Neither version presented a defect for these changes.

* [xlrd 2.0.2](https://github.com/python-excel/xlrd/blob/3a19d22014d7b3f3041b7188d21a653c18c709bf/xlrd/formula.py#L2100-L2107) exchanged the letters for a two-letter column. The selector omitted the formula module.
* [colorama 0.4.6](https://github.com/tartley/colorama/blob/3de9f013df4b470069d03d250224062e8cf15c49/colorama/ansi.py#L21-L22) forced the line-clearing mode to zero. The module was selected without a replayable check of that output.
* [pyflakes 3.4.0](https://github.com/PyCQA/pyflakes/blob/59ec4593efd4c69ce00fdb13c40fcf5f3212ab10/pyflakes/api.py#L96-L112) lost the directory prefix for a file passed directly. The two passing checks exercised directory traversal instead.

## Historical results and stability

Each common seed produced 9/11 hits on the baseline and 11/11 on the candidate. The nine previously detected edits remained detectable in every matched pair. For each target the two common seeds and two additional seeds gave 0/4 before and 4/4 after. Neither version made a defect claim in the 16 target control votes per arm.

Counting all four seeds where scheduled gives 18/26 and 26/26 historical hits. These denominators weight the two targets more heavily. The [gate records](../../tests/scenarios/results/r1_callers_20261229/gates.jsonl) pass only the candidate's historical panel. The independent transfer panel still fails. Keep v6 experimental.

## Cost and controls

The [vote ledger](../../tests/scenarios/results/r1_callers_20261229/votes.jsonl) covers 108 matched pairs. Both engines produced zero unmatched primary claims, false demotions, invalid replies, timeouts and unverified extras. Empty ballots accounted for every vote without expanded findings. Neither engine verified all controls. Absence of a defect claim does not establish agreement.

| Measurement | Baseline | Candidate |
| --- | ---: | ---: |
| Votes | 108 | 108 |
| Input + generated tokens | 82,218 + 5,540 | 84,844 + 5,366 |
| Total tokens | 87,758 | 90,210 |
| Both targets including controls, tokens | 13,541 | 15,168 |
| Building 48 packets, seconds | 251.90 | 259.62 |
| Client time, seconds | 256.52 | 281.67 |
| Inference within client time, seconds | 23.79 | 23.23 |
| Empty ballots | 64 | 52 |
| Gap notes | 66 | 56 |
| Explicitly verified control components | 24/76 | 24/76 |

The candidate used 2.8% more tokens. Timings exclude scheduling and load waits and are sensitive to shared host activity. Submissions spanned 11:29:34–14:08:22 UTC+05. After an interruption the first 138 completed slots were preserved byte for byte. Slot 139 was first sent at 13:02:56. The remaining 78 submissions completed in the registered order. All 216 response IDs were distinct. At submission checks, node CPU ranged from 4% to 57%, memory from 3% to 12%, and host load1 stayed below 48. There was at most one running request, with zero queued requests and zero preemptions.

In 72 pairs the packet and request hashes were identical. Of these, 21 pairs had different reply hashes. All 72 agreed on confirmed hits when expanded offline by both engines. The same seed alone does not guarantee identical model output.

## Independent checks

The [post-vote checks](../../tests/scenarios/results/r1_callers_20261229/causes.json) confirm five accepted observations across the two targets and three constructed projects. All five were absent on the clean snapshot and present with the individual edit and the combined edit. These projects each have one edit, so the last two states coincide. The other nine historical faults were retention checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` to [recount the results](../../tests/scenarios/test_r1_replay.py). The separate evidence archive `skills-r1-callers-431b888-20261229.zip` has SHA-256 `cf17fc338aace711f2f090179c8f240b94567a6309940696a3d5bfff1b5064ec`. Extract and run `python3 -I -B verify.py` in its root. Supplying trusted baseline and candidate checkout paths as two additional arguments also regenerates the prompts and expands every saved answer without model access.
