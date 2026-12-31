# Separating sequence order errors in nested R1 examples

## What failed

In the [order trace panel](r1-propagation.md), votes 22 and 53
reported both the [producer](https://github.com/tsclausing/romnomnom/blob/5a065952062af5d024c9f28562c3e6059fb2294d/src/romnomnom/lexer.py#L13-L22)
and [consumer](https://github.com/tsclausing/romnomnom/blob/5a065952062af5d024c9f28562c3e6059fb2294d/src/romnomnom/parser.py#L14-L22).
The injected edit reversed the lexer output. The parser was byte
identical on all three trees. On `XLII`, reversing the token order
put the token at offset 3 first. In the separate archived diagnostic,
ordering tokens by position restored the original parse. Reversing
that order broke the clean parse too. We reconstructed the three
trees and reproduced this diagnostic exactly. The unmodified producer
test suite passed 6/6 on each control and 5/6 on the edit. These are
local experiments on seeded errors.

The baseline observed both failing doctests but lacked an intervention
for `consumer(producer(value))`. The call appears in the example
itself. Replacing a global inside the consumer misses this relationship.

## Decision rule

The [worker](../../scripts/lib/review_intervention.py) looks for a
separate failing `list(producer(value))` example with the same call.
Only a single scalar argument and a direct name qualify. Both source
functions and example lines must match. The worker checks the module
binding or a single explicit import in the consumer example. Extra
setup, competing examples and opaque values can leave the pair
unresolved.

The direct example supplies a single permutation of 2–8 distinct
observed elements. The worker uses the real elements and preserves
the concrete list, list iterator or reverse list iterator type.
It never executes the printed expected value. No field names, prior
version or consumer answer determine the order. The original call
and an unchanged-order reconstruction must both reproduce the failure.
The reordered call must recover the full expected consumer result.
Restoring the original call must reproduce the failure again.

[Discovery](../../scripts/lib/discovery.py) binds the proof to both
observations and checks agreement from two isolated executions within
the existing budget. The [ballot](../../scripts/lib/review_packet.py)
still requires independent acceptance of both rows. Only the specific
explained observation becomes secondary. Another failure on that
same function can remain primary. This cannot establish correctness
outside the witnessed inputs. See the [negative and positive tests](../../tests/unit/test_review_sequence_order.py).
The default review mode, guard and triage are unchanged.

## Registered comparison

The [registration](../../tests/scenarios/results/r1_composition_20261231/registration.json)
for `skills-r1-blind-composition-v1` was posted in the agreed chat
at `2026-12-31T08:38:56+05:00`, SHA-256
`fa99e555fd7993957e0e290aeea6133307f6562ec1bc8bf249cb3ab4d95914d8`.
The candidate `c2eda38` was fixed before selecting fresh projects.
Both arms saw the same 21 single-root snapshots, with baseline
`4003edf`, no reference, grading key, remote, patch or history.
The [plan](../../tests/scenarios/results/r1_composition_20261231/plan.json)
covers three public projects and three constructed subjects. Each
had clean, edited and neutral roots, with seven distinct edits and
two seeds. The historical subject had four seeds. Repeated votes
measure stability. They are not additional independent projects.

| Subjects | Hits / edited targets | Hits / primary claims | Explicit guards / controls |
| --- | --- | --- | --- |
|  romnomnom | 4/4 → 4/4 | 4/8 → 4/4 | 8/8 → 8/8 |
|  Public | 2/6 → 2/6 | 2/2 → 2/2 | 4/12 → 4/12 |
|  Constructed | 8/8 → 8/8 | 8/12 → 8/10 | 16/16 → 16/16 |
|  Fresh | 10/14 → 10/14 | 10/14 → 10/12 | 20/28 → 20/28 |

Each historical seed retained the lexer. The extra primary parser
claim became a supported secondary in 4/4 cases. Both new seeds
retained the same five of seven targets, reducing extra primary claims
from two to one per seed. Six secondary observations in all were
bound to actual accepted causes. No paired hit was lost, no independent
fault was demoted and neither control type produced a primary claim.
The targeted criteria passed. Fresh recall was 71.4% and precision
83.3%, below the registered 85% and 90%. No additional public
project in this sample demonstrated the new causal mechanism.

### Positive and negative controls

- In deckruns, a rotation across modules gave 582. Restoring the
  independently observed order gave 258. Restoring the original
  call gave 582 again. On both seeds the consumer became secondary.
- In dualstamps the two injected errors produced 544 together.
  Correcting the order alone left 346 instead of 345. Both faults
  remained primary on both seeds. Only the separate direct failure
  (124 instead of 123) established the consumer defect in isolation.
  The joint observation alone received no independent credit.
- In repeatrack two identical elements made the correspondence
  ambiguous. The diagnostic could restore the output. R1 retained
  the unresolved consumer, scored as an unmatched primary on both
  seeds. A shared call is insufficient to remove it.

### Public transfer limits

- [even-more-itertools](https://github.com/nvie/even-more-itertools/tree/792122c21f1583634b7d0b120d6dd9cc0c33548e)
  retained the detected reversal of compacted values. The targeted
  native doctest failed only on the edit.
- [rom](https://github.com/gnboorse/rom/tree/03c498314f407749e1ffed3712dbb8683dad95eb)
  exercises generation through a wrapper in a loop. Reversing the
  uppercase result broke two of four native tests.
- [python-base45](https://github.com/kirei/python-base45/tree/a8bcbaf015f9c0503fc991984ebdcc38a7f1ffea)
  checks a local result against byte pairs in a unittest loop.
  Reversing the encoded output broke the native encoding check.
  Both rom and python-base45 passed the targeted native checks on
  both controls. Neither engine selected their modules. Even forcing
  those paired files separately yielded no observed assertion
  (`paired_tests_unavailable`). All 12 empty votes per arm came
  from these two projects. These misses precede attribution.

## Cost and independent verification

| Version | Input + output tokens | Preparation s | Client s | Inference s | Empty | Vote gaps |
| --- | --- | --- | --- | --- | --- | --- |
|  before | 40,572 + 2,677 | 20.82 | 28.75 | 9.80 | 12 | 23 |
|  after | 40,572 + 2,661 | 21.36 | 29.05 | 9.97 | 12 | 23 |

The isolated Pi 1.12.0 client ran without Ponytail, tools, extensions,
workspace or direct network access. The broker verified
corporate-ai-vllm, deepseek-v4.1-flash and vLLM 0.35.0. Recorded k3s
CPU ranged from 1 to 3%, memory from 7 to 8%. No queue, preemptions
or load pauses were recorded. The limits were eight observation slots,
20 seconds per probe and 2,048 output tokens per submission.

All 96 serial submissions have distinct response IDs, with no retries,
invalid replies, timeouts or unverified extra claims. In 42 of 48 pairs
both the prompt and seed were identical. Ten of those pairs returned
different text, with no difference in confirmed components. The first
and last submissions were 185.95 seconds apart. Checks accounted for
48.62 seconds. Preparation overlapped voting and client times include
inference. The small time and token differences do not establish a
performance improvement.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k sequence_order`
to check the [public votes](../../tests/scenarios/results/r1_composition_20261231/votes.jsonl)
and [single-edit witnesses](../../tests/scenarios/results/r1_composition_20261231/causes.json).
The private archive `skills-r1-composition-c2eda38-20261231.zip` has SHA-256
`0f0fc48029d0c8a3ca54dfce3892638a436be065f860deadb73a558b4c6dcc63`. Extract privately and run `python3 -I -B verify.py`.
Optionally pass trusted checkouts of the two pinned engines in order
to regenerate the prompts and expand all saved replies offline.
