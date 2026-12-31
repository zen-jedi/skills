# R1 blind review of pytest factories and decorated calls

## Why two tests disappeared

The [preceding panel](r1-ifraise.md) missed both seeds for
[semver.compare](https://github.com/python-semver/python-semver/blob/4090b942ae5fbbd980cd4716b45dc34409341951/semver.py#L839) (slots 16 and 44) and
[haversine.haversine](https://github.com/mapado/haversine/blob/23e751988e45d88a5dc465c956b84c7720a52409/haversine/haversine.py#L33) (26 and 64). Both source files
and their tests had already been paired. Reproducing the 12 original
diagnostics gave the same bytes as the prior private record.
A test-only rename produced a defect on the edit and successful
observations on both controls in each project. None of those renamed
files entered the scored panel.

There were two different losses. In haversine 2.1.2 the collector
ignored tests returned by a factory. Their public names describe units.
In python-semver 2.13.0 the observer already scheduled the parameter
cases. Its direct frame check never saw a top-level compare call
from the test because a deprecation wrapper forwarded the arguments.
The 51 errors from other examples occur on every semver tree in both
arms. We count none of them as new failures.

## Evidence boundary

Blind v6 records candidate assertion lines separately from ranking
evidence. A hint cannot select a file. Existing owners and direct items
keep their positions under the same 100-item cap. Only free slots admit
additional factory items. The default profile and reference comparisons
do not receive these hints.

For a returned closure the supported assertion compares a direct API
call against a scalar read from an indexed table. For a parametrized
function the assertion compares a call on those parameters to a
numeric literal. In both cases the observer checks the actual test
binding, source, line, API binding, argument identities and bounded
scalar result. One same-module decorator may forward the call if it
binds the original function and the two returns are identical.
The observer does not synthesize calls from rendered objects.

A defect requires a mismatch and an assertion failure ending on the
same line in the same test frame. Success requires agreement and a
passing report. A second wrapped invocation, transformed return, skip,
expected failure, substituted implementation or unrelated assertion
does not justify a finding. Discovery also requires matching isolated
replays. These checks cover the tested shapes only. They do not prove
the general transparency of a decorator.

## Paired comparison

We froze `7f6715c` before selecting the fresh subjects. The baseline
is `3eb5963`. We registered [skills-r1-blind-itemowner-v1](../../tests/scenarios/results/r1_itemowner_20261231/registration.json)
at `2026-12-31T18:32:34+05:00` before sending any requests.
SHA-256 `40624ca4235627b407429e1a277ea3a12d55ee4a0a74f8c043f3e02b6a15e562`.

The [plan](../../tests/scenarios/results/r1_itemowner_20261231/plan.json)
fixes 24 single-root snapshots for both arms. Each project has an
original, a neutral edit and one fault. Each selected native check
failed only on the fault tree. The isolated reviewer had no reference,
patch, grading key, remote or prior commit. For isodate and html2text
we supplied only the missing generated version constants, identical
across the three trees. We tested the selected upstream checks only.

The two seeds measure repeatability. They do not increase the number
of independent projects. Each of 48 packets allowed eight observation
slots with a 20-second probe timeout. Both arms scheduled the same 45
file pairs. The 96 Pi submissions were serial, in randomized paired
order, with a maximum of 2,048 completion tokens each and no retries.

| Subjects | Hits / seeded | Hits / primary claims | Explicit agreements on controls |
| --- | --- | --- | --- |
| Two historical projects | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
| Three new public projects | 0/6 → 0/6 | undefined → undefined | 0/12 → 0/12 |
| Three constructed subjects | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
| All fresh subjects | 2/12 → 6/12 | 2/2 → 6/6 | 4/24 → 12/24 |

Both seeds recovered the factory in itemprices and the decorated
function in stepscale. Both retained the ordinary hit in linkstamp.
Neither the transforming wrapper nor the skipped case received credit.
No hit was lost. No wrong primary, false merge, rejected reply or
timeout was recorded. Across 48 votes per arm, replies accepting no
finding fell from 24 to 6. An empty selection proves nothing about the
target. Each target can earn at most one hit per slot, even when several
test cases expose the same change.

The specific repair meets the registered criteria. **General R1
qualification remains open.** Fresh recall is 50% against an 85%
threshold. The public holdout contributed no detections. The three
projects test adjacent patterns and cannot establish transfer to other
factory or decorator implementations.

## Where the public holdout failed

The selected native checks reproduced all three changes. The synthetic
change broke two range cases in validators, thirteen date inputs in
isodate and twenty-nine formatting cases in html2text. Neither engine
selected the affected file in any of those projects. The 12 missed
votes across both arms therefore arose before the model saw the target.

Nine separate forced-pair diagnostics produced no target observation
even with the original test module specified. Those runs were outside
the score. The tests check a truth value, a saved datetime and a
converted document respectively. Resolving file selection alone is
insufficient.

Both arms recorded 24 probe errors across the three validators trees.
On the clean snapshot the isolated documentation observer could not
import validators in all eight scheduled modules and the target.
A disposable copy exposed a layout conflict. Removing only the
docstring-only [package marker in src](https://github.com/python-validators/validators/blob/22786cc6e7283a0fa452c179797e447f798db9f0/src/__init__.py) enabled observations in all nine
modules. Restoring the marker reproduced the target import error.
The native tests use the src directory as an import root. This is a
diagnostic for future work on package resolution. It supplied no votes
and did not modify the submitted snapshots.

## Cost and checks

| Per arm | Packet preparation | Client time | Inference within client time | Prompt + completion tokens |
| --- | ---: | ---: | ---: | ---: |
| Baseline | 125.75 s | 67.90 s | 12.38 s | 30,386 + 2,392 |
| Candidate | 134.46 s | 62.93 s | 11.62 s | 35,146 + 2,246 |

The extra evidence cost 4,614 tokens and 8.71 seconds of preparation.
Wall times reflect a shared host. This experiment cannot establish a
speed improvement. Pi 1.12.0 ran without Ponytail, tools, extensions,
workspace access or direct network access. Before each request the
broker checked corporate-ai-vllm, vLLM 0.35.0, deepseek-v4.1-flash,
host and k3s resources. Node CPU ranged from 4 to 35% and memory from
9 to 12%. Queue and preemption counts were zero at dispatch.

All 96 slots have distinct response IDs. There were 72 request hashes
including 24 planned identical cross-arm pairs. No slot was resubmitted.
First and last dispatch were 399.23 seconds apart. Pre-dispatch checks
totalled 74.28 seconds. There was no load-triggered pause.

## Independent audit

All 12 endorsed ballot observations were absent on the clean tree,
present on the isolated edit and present again on a reconstructed
fault tree. The separate native function check also covered an
unaffected input and the neutral control. This localizes the effect
of each edit. It does not establish logical independence of multiple
assertions in one project.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k itemowner`
to recount the [public evidence](../../tests/scenarios/results/r1_itemowner_20261231/votes.jsonl).
The private archive `skills-r1-itemowner-7f6715c-20261231.zip` includes
the original responses, unscored diagnostics, scripts and manifest.
Run `python3 -I -B verify.py` in a clean extraction. Append absolute
paths to trusted checkouts of both registered engines for offline
re-expansion. No model access is required.

Archive SHA-256 `dfb42605af1482f5ea96e0d48d116d9ded9f4751ea6d9ac6171c60b46ecadb17`.
