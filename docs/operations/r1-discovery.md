# Blind R1 discovery on 26 December 2026

Run `review packet --ref <sha> --ballot-version 6 --budget 8 --timeout 8` in a fresh checkout, then `review expand` on that same packet. Use a fresh seal path for a new measurement. The default stays v5. No named cases or owner labels entered a prompt.

## What was measured

[Registration](../../tests/scenarios/results/r1_discovery_20261226/registration.json) binds the [plan](../../tests/scenarios/results/r1_discovery_20261226/plan.json), including the order of 36 Pi turns, input trees, edit positions, oracle tests and scoring rules. Compare `8145a21` (v5 and v6) with `d7fa297` (v6). Eight default-v5 envelopes, including diagnostics and prompts, matched byte for byte across the two commits.

Three previously unused Python projects contributed seven hand-selected functions each. On clean snapshots all 330 selected upstream test cases passed. Each of 21 single edits separately failed its designated test. Each repository then supplied one snapshot with all seven edits together and a separate clean control. All tests were upstream tests. No test saw a model answer. Two seeds per snapshot measure repeatability on the same 21 functions.

| Upstream | Files | Clean cases | Cases failing with seven edits | Exact defect components on v5 | Previous v6 | New v6 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Toolz](https://github.com/pytoolz/toolz/tree/451af60dec590a6010e2babdbf391ea8f815122f) | 81 | 7 | 7 | 7 | 7 | 7 |
| [Inflection](https://github.com/jpvanhal/inflection/tree/1d1699df2a988bc3038326d1663ee2510df33a69) | 17 | 265 | 185 | 0 | 0 | 7 |
| [PyDash](https://github.com/dgilland/pydash/tree/5d14cf50851a00b8892ed58107dad2cf59f8bcf1) | 79 | 58 | 39 | 0 | 7 | 7 |

## Selection versus identity

A candidate requires a repeated defect observation in the ballot options. Count each exact `path::function` once. [Packet receipts](../../tests/scenarios/results/r1_discovery_20261226/packets.jsonl) show 14/21 → 21/21 for v6. Ignoring redundant import prefixes within the same file gives 21/21 on both sides. The seven gains on these native layouts restored component identity and source context in Inflection. For example, the old `inflection.camelize` suffix did not match [the definition of camelize](https://github.com/jpvanhal/inflection/blob/1d1699df2a988bc3038326d1663ee2510df33a69/inflection/__init__.py#L150). No previously unseen failing API was recovered on those three native layouts.

A separate stress case kept the same seven Toolz edits, disabled executable examples in `itertoolz.py` by replacing prompt markers and moved the unmodified tests to `test_sequences.py`. The previous v6 spent its last slot on the [word count example](https://github.com/pytoolz/toolz/blob/451af60dec590a6010e2babdbf391ea8f815122f/examples/wordcount.py). The new v6 selected `itertoolz.py` and surfaced **7/7 versus 0/7** through the renamed assertions. Both clean variants offered zero exact guarded controls for these seven APIs. This case used no Pi calls and adds no independent observations.

On native clean snapshots exact guarded coverage rose from 0/21 to 13/21. The ballot still caps controls at 28. The new selection also surfaced a clean PyDash `deburr` doctest with a partial expected string. A literal mismatch alone does not establish an implementation bug. Cold packet generation for the six native snapshots took 60.4 s before and 68.5 s after, one sequential pass under shared host load. These timings include replay and cannot isolate planner overhead.

## Protocol and load

The project chat recorded the SHA-256 of `skills-r1-discovery-v1` at 16:49:03 +05:00 on 26 December 2026, before generating packets. The relay originally waited for an idle server. Other requests were active in 39/40 load samples. With packets already observed and zero model requests sent, a scheduling amendment was recorded in the same chat at 16:57:17 +05:00 as `skills-r1-discovery-v1.1`. The amendment allows at most one other running request, zero waiting requests, no recorded preemptions and less than 10% KV cache use. CPU and memory limits on k3s remained 75% and 80%. Both registrations preserve the same code, snapshots, answers expected by the test oracle, order, seeds, metrics and inference settings.

Each turn used a new Pi 1.10.0 process inside a private network namespace with only loopback, no sessions, extensions, tools, skills, context files or Ponytail. A serial relay verified the endpoint, load and sole model `deepseek-v4.1-flash` served by vLLM 0.35.0. The relay passed the CLI prompt and checked Pi's output against the returned model text. Temperature was 0.2, with a 2,048-token output limit. The same frozen packet served both seeds in each arm. The owner labels stayed outside the client.

## Pi results

The first live request was recorded at 16:57:33 +05:00. All 36 requests have distinct service receipts. Observed k3s node usage at dispatch peaked at 4% CPU and 11% memory. There were no timeouts or retries. [Vote records](../../tests/scenarios/results/r1_discovery_20261226/votes.jsonl) count only expanded, replayed claims. Precision uses distinct claimed components per turn. A clean control needs an explicitly accepted guarded observation. Missing evidence earns zero credit.

| Arm | Exact hits / seeded | Confirmed / claimed | Guarded clean | Invalid replies | Total tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Released v5 | 0/42 | 0/34 | 0/42 | 2/12 | 19,017 |
| Previous v6 | 28/42 (66.7%) | 28/66 (42.4%) | 0/42 | 0/12 | 32,535 |
| New v6 | 35/42 (83.3%) | 35/48 (72.9%) | 26/42 | 1/12 | 36,231 |

The alias sensitivity check changes the interpretation. If a redundant import prefix is repaired externally, vote recall is 24/42, 42/42 and 35/42 respectively. An invalid Inflection reply placed a working boundary ID in the public omission list. Expansion rejected the whole reply, costing seven hits. The other seed accepted all seven. Both v5 Toolz replies failed the omission check. The new v6 also accepted the unseeded `deburr` mismatch twice on clean PyDash. Secondary failures in callers count as unconfirmed claims even if triggered by an injected change.

All three [adjudications](../../tests/scenarios/results/r1_discovery_20261226/gates.jsonl) missed the joint 85% recall and 90% precision gate. No reviewer qualification follows. These three small Python trees concentrate faults in one module per project. They do not estimate performance on large, polyglot repositories or replace the [earlier wave](external-checks.md). The measured change improves exact binding and the renamed-test stress case. It does not establish a general improvement in model judgment.

## Recheck

Compare SHA-256 of the two registration files against the chat. The [original registration](../../tests/scenarios/results/r1_discovery_20261226/original-registration.json) binds the [initial plan](../../tests/scenarios/results/r1_discovery_20261226/original-plan.json). The [cell bindings](../../tests/scenarios/results/r1_discovery_20261226/cells.jsonl) bind the amended plan. To reconstruct each snapshot, copy the tracked files at the pinned upstream commit. Apply the seven single-line replacements only to the fault version. Use one root commit per snapshot with message `Snapshot`, author and committer `R1 <r1@example.invalid>` and timestamp `2026-12-26T00:00:00Z`. Verify the tree against the plan. The subject tests run with system Python 3.14.4 and pytest 9.0.2 in a read-only namespace, plugin autoload disabled, checkout and src on the import path, `--noconftest -c /dev/null`. Recompute unique option and vote intersections with the seven labelled components per snapshot. The separate evidence archive includes the raw packets, responses and an offline `verify.py`. Its SHA-256 is `cf6e3874523763cf0df9507f14e8e71235d5ae4c4316d7bb3dd7f5897e7a7c9f`.

The [follow-up ballot comparison](r1-ballot.md) measures partial failures and verifies when a caller can be classified as a secondary symptom.
