# Blind R1 replay of a local expected value

## Where evidence disappeared

The earlier [root suite comparison](r1-rootunit.md) lost
[SimpleTitleCap](https://github.com/JakeC007/SimpleTitleCap/blob/c2f4dfe98eb24e3f5fb0308be4dac5bc0b7037cd/unitTests.py#L11-L29)
in slots 31 and 72. Both votes used one packet. Changing a call to
`capitalize` to a call to `upper` inside `convert_to_title_case` made
all four original tests fail. All four passed on both controls.

An unscored diagnostic on `330177f` varied two things separately on
each of the three snapshots. Inlining just the argument left the suite
unpaired and a forced replay empty, exactly as in the original. Inlining
the expected string alone recovered all four checks, as did inlining
both strings. Only the edited tree produced failures. These twelve
probes reuse one project. Its original assertions remain unchanged in
the registered comparison.

## Evidence rule

In blind v6 a direct TestCase method can end in one `assertEqual`
following one to eight assignments of bounded string, integer or
boolean literals to distinct locals. Either operand can be the direct
positional call. The other must be a separate local. The scanner and
isolated observer use the same parser. The observer verifies the
collected method, the actual function binding and location, the
unchanged local in that frame, and the identities of both operands
in the standard comparator. Failure requires an assertion traceback
through those exact frames and unequal scalar values. Passing evidence
requires an actual comparison and equal values. The packet still
requires two matching observations. Discovery never invokes a launcher.

New links are fallback choices within the existing eight observation
slots. Existing pairs on this panel kept their slots. A repository
shadow of unittest, a reference or a partial snapshot disables the
new hints. There is no general inference about variable values across
branches, loops or reassignments. The [unit tests](../../tests/unit/test_review_saved_expected.py)
exercise both operand orders, named tests, control passes, skips,
substitutions, unsupported shapes, budget zero and cached selection.

## Protocol and results

We published the [registration](../../tests/scenarios/results/r1_savedexpected_20261231/registration.json)
for `skills-r1-blind-savedexpected-v1` at `2026-12-31T13:09:56+05:00`.
SHA-256 `d50e2aae767508ab84b71096e982971a6e76f10785dc01fddcc6ed4a9ac0f9fa`.
We froze `4396014` before selecting fresh cases, then compared it with
`129b5a5` on identical single-root trees. Each subject contributed a
clean tree, one local edit and a neutral edit. Faults were injected
locally. The reviewers saw no reference, patch, grading key or history.
The historical exercise used four seeds. Each new subject used two.
Votes measure stability on the same packets. Count distinct subjects
separately. Hits require a replayed primary in the changed function.
All primary claims including those on controls enter precision.
Controls count explicit agreement on the targeted owner.

| Panel | Hits / opportunities | Hits / primary claims | Explicit control agreements |
| --- | --- | --- | --- |
|  SimpleTitleCap | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
|  Public | 0/6 → 2/6 | 0/2 → 2/4 | 4/12 → 4/12 |
|  Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
|  Fresh | 2/12 → 8/12 | 2/4 → 8/10 | 8/24 → 16/24 |

The local criterion passed. On both fresh seeds the candidate gained
one public and two constructed owners, kept the conventional hit
and introduced no new unmatched claims. Nine edited-tree comparisons
on five distinct functions survived the independent intervention
check. No votes were invalid or missing. There were no false merges.
The candidate still missed two of the three public owners on both
seeds. Neither the fresh panel nor the public subset met the
preregistered 85% recall and 90% precision thresholds. This leaves
general qualification open and keeps the released ballot unchanged.

## What the paired evidence supports

- SimpleTitleCap now pairs `simpcap.py` with `unitTests.py`. The four
  observed lines 14, 19, 24 and 29 describe one edited function at
  line 33. The baseline selected no file.
- [simple-invoice-time-tracker](https://github.com/devmaxcat/simple-invoice-time-tracker/blob/3ddd0629c8bbe3a479ab6e89219e8b294b0e456d/tests/test_calculator.py#L6-L28)
  retained the same pair. The new observer recovered two failing
  comparisons in `calculate_total` on the edit. The original five tests
  passed on both controls. Unavailable checks in the separate invoice
  suite remain gaps.
- [python-string-utils](https://github.com/daveoncode/python-string-utils/blob/78929d88d90b1f90cb4837528ed955166bf0f559/string_utils/manipulation.py#L117-L122)
  lost the direct test at pairing. Both engines ran tests of Roman
  numerals. The decoder calls `reverse`. Changing only the latter made
  `roman_decode("MMMI")` return 2999 instead of 3001. Removing the change
  restored 3001. On the edit, undoing the observed ordering error on
  the decoder input also restored 3001. The independent forced pair
  with [test_reverse.py](https://github.com/daveoncode/python-string-utils/blob/78929d88d90b1f90cb4837528ed955166bf0f559/tests/test_reverse.py#L44)
  caught the changed owner directly. A real failure of the caller
  still counts as an unmatched primary claim when attributed to it.
- [pybaht](https://github.com/jojoee/pybaht/blob/eed115df88f50533b5b1ac81091a73212e46c39a/tests/test_bahttext.py#L8-L21)
  shares one expected string across a sequence of checks. Accepting
  booleans as integers changed the output on True. Both versions
  paired the implementation with other tests. Even forcing the direct
  suite yielded no defect on the edit. This case needs evidence across
  multiple calls. Forced observations never add scored hits.
- The constructed `faretiers` reverses the operands, `pinlabels` uses
  a root test.py and `unitbox` retains a conventional literal check.
  Its skipped and reassigned fee examples earned no votes.

## Resources and verification

| Engine | Input + output tokens | Packet s | Client s | Inference s within client | Empty votes | Gap count |
| --- | --- | --- | --- | --- | --- | --- |
|  before | 40,146 + 2,627 | 234.66 | 152.08 | 10.79 | 24 | 24 |
|  after | 47,192 + 2,384 | 260.80 | 151.20 | 9.90 | 0 | 0 |

Pi 1.12.0 ran without Ponytail, tools, extensions, subject files or
direct network access. The broker checked corporate-ai-vllm, vLLM
0.35.0 and deepseek-v4.1-flash before each dispatch. k3s CPU was
20–50% and memory 9–12% at dispatch. Host load1 peaked at 47.65
at those checks. There was no queue or preemption at dispatch.
Three prolonged waits ended before sending slots 11, 26 and 30.
All 96 responses have distinct IDs. Across 18 identical cross-arm
requests both the returned text and the hit decisions matched.

Preparation used 30 and 39 scheduled observations respectively.
Both versions recorded six probe errors across the three snapshots
of the invoice repository. No packet failed. The gap column counts
ballot gaps summed over votes, separately from probe diagnostics.
An empty vote means no accepted rows. The first and last submissions
were 3515.40 seconds apart. Recorded preflight checks took 161.47
seconds. Waiting and preparation overlap. Token use increased from
42,773 to 49,576. The timing differences do not establish a speedup.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k savedexpected`
to recount the [published records](../../tests/scenarios/results/r1_savedexpected_20261231/votes.jsonl).
Extract the private evidence archive `skills-r1-savedexpected-4396014-20261231.zip`.
Its SHA-256 is `3d212862aa2d13273c48aa8fdda3a6cc8e31070f678963dfd6742cab934db736`. Run `python3 -I -B verify.py` offline. Append
the two trusted pinned checkouts in baseline and candidate order
to regenerate prompts and expand archived replies.
