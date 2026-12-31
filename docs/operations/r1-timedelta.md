# Blind R1 and a duration checked inside a table loop

## Reproducing the historical miss

The [earlier experiment](r1-rootcase.md) missed one sign change on both
seeds in durationpy. The [parser](https://github.com/icholy/durationpy/blob/98eb26b1d33747a0a119c277fbb9d6124b7f3e45/durationpy/duration.py#L39-L50)
returns a timedelta. The [test](https://github.com/icholy/durationpy/blob/98eb26b1d33747a0a119c277fbb9d6124b7f3e45/test.py#L121-L147)
compares a number computed from it. The original three tree hashes and
external scoring results were reproduced. The current baseline selected
no file. An unscored diagnostic forcing the module and root test
together still produced no executable evidence on any of the three trees.

Changing the negative sign multiplier from −1 to 1 on line 50 breaks
both test_parser and test_formatter. The independent formatter output
test passes throughout. To distinguish a propagated symptom, a separate
isolated check held the argument to the formatter constant.

| Observation | Clean | Sign edit | Neutral |
| --- | --- | --- | --- |
| Parse −5s in milliseconds | −5000 | 5000 | −5000 |
| Format the parsed value | −5s | 5s | −5s |
| Parse that output in milliseconds | −5000 | 5000 | −5000 |
| Format fixed negative five seconds | −5s | −5s | −5s |
| Format fixed positive five seconds | 5s | 5s | 5s |

The first divergence precedes formatting. The fixed inputs show no
formatter error on those inputs. Only the parser has a direct failing
comparison at line 125. The external scorer uses −7s with +9s as an
unchanged control. These checks concern introduced edits on copies.
They make no claim of upstream defects.

## What v6 accepts

The [inventory](../../scripts/lib/review_map.py) and [trace](../../scripts/lib/contract_probe.py)
share a narrow lead. One undecorated unittest method iterates over a
module table with up to 128 rows of three fields. In the positive arm
a direct public call takes the current text argument. The test projects
the result through total_seconds, optionally multiplies by a positive
integer constant and compares the stored value to the row expectation.

The [isolated worker](../../profiles/python-public-api/pytest_probe.py)
checks the actual function frame, input identity, unique active row,
built-in timedelta type, numeric projection and operands in the
standard library assertion. A failure also needs the matching traceback.
Only a passing test can provide a matching control observation. Each
observation covers the cited row. There is no inference that all rows
or other paths are correct. Computed expectations come from the running
test. The reviewer has no external reference. Nested round trips,
replacement, skips, a duplicate key and custom projection objects
have [negative tests](../../tests/unit/test_review_duration.py).
No general guard, triage, file role or released ballot rule changed.

## Registered comparison

[Plan and inputs](../../tests/scenarios/results/r1_timedelta_20261231/plan.json)
for `skills-r1-blind-timedelta-v1` were registered in the agreed chat
on 2026-12-31 at 02:52:54 UTC+05 with SHA-256
`bceb6611b555ce42cb1e41d20739368e11012826e95379f7022cf06f998f7ae5`.
The baseline was `2d7333ec54d87859fce13c6fc5a6badca4c5cf74` and the
candidate was `1f2ad082130f51fc41ff12c35ceb8eb568613768`. The candidate
was committed before inspecting the new projects.

Each arm used the same 21 single-commit roots, clean, edited and
neutral per subject. Review had no history, remote, patch, counterpart
or scoring key. Paired order was shuffled. Seeds 1060023 and 1060029
covered every snapshot, with 1060031 and 1060043 added for stability
on the historical target. Votes on one packet are repeated measurements.
One hit requires a replayed primary within the edited function span.
Precision includes claims on all snapshots. It is undefined without
claims. Empty votes do not confirm controls.

## Results

| Subset | Recall before → after | Precision before → after | Explicit control agreement before → after |
| --- | --- | --- | --- |
| Historical durationpy | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
| Three new public projects | 4/6 → 4/6 | 4/4 → 4/4 | 4/12 → 4/12 |
| Three constructed projects | 2/6 → 5/6 | 2/2 → 5/5 | 4/12 → 12/12 |
| Fresh panel combined | 6/12 → 9/12 | 6/6 → 9/9 | 8/24 → 16/24 |

The local criteria passed. There were no lost paired hits, unmatched
primaries, false demotions, false merges, invalid replies or unverified
credits. **General R1 qualification remains open.** The fresh panel and
its public subset missed 85% recall despite exceeding 90% precision.
The three fresh public projects were purposively chosen for related
checks. None uses the exact positive table arm. All fresh gains came
from constructed cases.

- [goduration-python](https://github.com/botforge-pro/goduration-python/tree/4faa705770c1880bd239dbf3a4cdd78a27ed6ec1)
  uses parametrized pytest checks with timedelta expectations. The sign
  change broke one of 32 native tests. Both versions found the defect
  on both seeds. Neither provided affirmative control evidence.
- [duration_parser](https://github.com/zapion/duration_parser/tree/ad1ca29712ee5f022895f99cda73d391d407d6fa)
  uses direct root unittest checks. Changing hours per day broke
  one of four native tests. Both versions found it twice.
- [gitlab-duration-parser](https://github.com/florczakraf/gitlab-duration-parser/tree/e81edef491e7db8eff9ef92aea88aefff76f615a)
  uses parametrized numeric comparisons. Removing negation broke two
  of nine native tests. Both versions selected no file. The two
  unresolved imports in the diagnostics alone cannot establish why.
- Both seeds recovered frameholds. For tideclock both candidate
  votes received the same replayed comparison, 1350 expected and
  1200 observed. Slot 24 (seed 1060023) abstained because the reviewer
  wanted the second observation shown separately. Slot 60 accepted.
  This is a voting miss. The fresh total was 3/6 → 4/6 on the first
  seed and 3/6 → 5/6 on the second.
- In brokenroute, a dependent round trip and replacement produced
  two failures on every snapshot, with one skipped test. Neither
  arm selected the ambiguous module. Both found the independent
  distance error via its doctest.

## Cost and verification

The limit was eight modules and 20 seconds per probe on 42 packets.
Pi 1.12.0 ran serially in a loopback-only bubblewrap client without
Ponytail, tools, extensions or stored sessions. A broker checked
deepseek-v4.1-flash on shared corporate-ai-vllm (vLLM 0.35.0) before
each submission. Temperature was 0.2, top-p 1, thinking off and the
output cap 2,048 tokens per request. At dispatch k3s CPU peaked at 27%
and memory at 7%. Host load peaked at 26.01 and available memory
stayed at or above 42,564 MiB. The checks observed no other active
requests, queue, preemptions or KV use.

| Arm | Input + output tokens | Packet seconds | Client seconds | Included endpoint seconds | Empty votes | Gaps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 29,274 + 2,211 | 89.82 | 141.19 | 9.48 | 34/48 | 34 |
| After | 33,406 + 1,860 | 153.56 | 136.22 | 8.57 | 11/48 | 11 |

There were 96 unique replies by ID, no retries, timeouts, isolation
or replay errors. Among 24 matched pairs with identical packets
and requests, four answers differed in bytes and none in confirmed
hits. The first and last dispatches were 729.11 seconds apart.
Preparation overlapped voting. Inner dispatch checks took 93.84
seconds outside client time. Exact idle time and monetary cost
are unknown.

For each of six endorsed functions, a separate intervention recovered
the same observation on the single edit and the reconstructed edited
tree. Restoring the original source removed it. The scorer did not
award any more votes for these checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k duration_table`
to recount the published results. The local archive
`skills-r1-timedelta-1f2ad08-20261231.zip` has SHA-256
`7512bfb64842702c30a727e1e39effbe45635ad2c6d13700c59c8b6990350e3f`.
Extract it separately and run `python3 -I -B verify.py`. Pass the
paths of trusted baseline and candidate checkouts as positional
arguments to regenerate prompts and expand all replies offline.
