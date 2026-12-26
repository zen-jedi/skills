# R1 attribution with complete pytest strings

## What changed

The pytest summary and the blind ballot shortened strings in different places. The observer now associates the return event with the exact frame of a direct call. A second invocation on the same line invalidates the binding. Only primitive scalars with literal representations of at most 128 characters qualify. The two snapshot observations must agree. Before attributing a symptom, the intervention worker reproduces the complete observed value, substitutes the independently expected value and checks that the original failure returns. Both votes are still required.

For supported string equalities the ballot now shows the bounded call and both complete literals, including escapes and repeated spaces. The new comparison is part of the packet identity. The original diagnostic remains available. Older packets without the field keep their previous prompt. No threshold, default version or timeout changed.

## Four historical misses

The original Markdown tree `378eee0` produced a byte-identical baseline packet at `ca5a673`. The [archived decisions](../../tests/scenarios/results/r1_pytest_values_20261226/v2/historical.jsonl) in slots 10 and 39 had endorsed P1 through P6. For offline replay only, the packet ID was rebound after verifying that all referenced rows were unchanged. The live replies in the new cohorts were evaluated verbatim.

The truncated comparison hid a missing closing angle bracket. Substituting the expected result of parse repaired display and quote in each repeat. The independent defects in render and report remained separate. Both revisions of the fix reduced historical attribution misses from four to zero. These are two callers observed twice, excluded from both new cohorts.

## Paired design

Each [registration](../../tests/scenarios/results/r1_pytest_values_20261226) was posted in the operator chat before its first request. Times below use UTC+05 on 26 December 2026. Both baselines are `ca5a673`.

| Plan | Candidate | Posted | First send | Registration SHA-256 |
| --- | --- | --- | --- | --- |
| [Capture](../../tests/scenarios/results/r1_pytest_values_20261226/v1/plan.json) | `33937e0` | 23:03:46 | 23:05:17 | `8dd559eb994f3aafd23c0418069e154797b6637c0498b2471e72ef6efa418df0` |
| [Capture and display](../../tests/scenarios/results/r1_pytest_values_20261226/v2/plan.json) | `bce55bf` | 23:13:50 | 23:14:51 | `2b33fcc71a1c07a05985c8054903a872d1acd11cd4b1baca02ecfd022c3e2f78` |

Each cohort uses eight new synthetic formatting tasks with handwritten expected strings. The first covers escaping, paths, case folding, Unicode, whitespace, quoting, JSON and indentation. The second covers interpolation, first-line selection, tab stops, abbreviation, suffix removal, alignment, punctuation and fragments. Four tasks in each set put the expected value on the left. The same caller patterns stress direct returns, a local assignment, an independently broken caller, an overwritten value and a passing conditional. All eight combinations of three mutations were checked per task in isolation. Only the clean and triple-fault trees reached the reviewer.

Each arm saw identical trees and selected public checks, with two seeds and randomized order within each pair. The 24 unique root components and 16 pure symptoms in a cohort are each measured twice. Every defect left in findings counts as a claim, including unresolved symptoms. Only exact mutated components earn credit. Missing votes earn no credit. An incorrect cause or a suppressed independent failure is a false merge. The changes to the prompt and the cohort prevent a direct causal comparison across stages.

Pi 1.10.0 ran in a fresh bubblewrap namespace without tools, sessions, context files, extensions or Ponytail. The relay verified the endpoint and served ID `deepseek-v4.1-flash` under vLLM 0.35.0 before each serial request. Limits were fewer than 75% k3s CPU and 80% memory, over 8 GiB free host memory, at most one existing inference, no waiters or preemptions and KV use below 10%. The model had a 65,536-token context, 2,048-token output cap, temperature 0.2, top-p 1 and thinking off. The transport timeout was 90 seconds. Each blind v6 packet used an eight-file budget and an eight-second probe timeout. No retries after sending.

## Results

The [first cohort](../../tests/scenarios/results/r1_pytest_values_20261226/v1/votes.jsonl) identified a second loss of evidence. In slot 38 the reviewer abstained on five defective public rows because the quoted HTML values looked identical after shortening. That lost three roots and two links. In slot 31 the reviewer also declined six passing checks on a multiline input. The clean requests in slots 31 and 32 had identical request hashes but different replies. A seed alone did not ensure deterministic answers.

The [fresh cohort](../../tests/scenarios/results/r1_pytest_values_20261226/v2/votes.jsonl) measured the complete change. All 96 public rows across its 16 packets included the full comparison. The checks, expected values and original diagnostics were identical across arms. The new literal display and the resulting packet IDs differed.

| Metric | Capture only, baseline → candidate | Capture and display, baseline → candidate |
| --- | ---: | ---: |
| Hits / 48 seeded occurrences | 48 → 45 | 48 → 48 |
| Missed root occurrences | 0 → 3 | 0 → 0 |
| Hits / independent defect claims | 48/80 → 45/45 | 48/80 → 48/48 |
| Correct links / 32 | 0 → 30 | 0 → 32 |
| Missed links | 32 → 2 | 32 → 0 |
| False merges | 0 → 0 | 0 → 0 |
| Correct clean observations / 96 | 96 → 90 | 96 → 96 |
| Invalid replies / timeouts | 0/0 → 0/0 | 0/0 → 0/0 |
| Prompt + output tokens | 39,552 + 1,884 → 39,564 + 2,276 | 37,612 + 1,766 → 33,132 + 1,950 |
| Total tokens | 41,436 → 41,840 | 39,378 → 35,082 |
| Pi seconds / median per turn | 46.18 / 1.447 → 43.93 / 1.336 | 23.17 / 0.704 → 23.61 / 0.739 |
| Inference seconds within Pi | 7.57 → 8.91 | 7.83 → 8.43 |
| Capacity checks and waits, seconds | 22.58 → 21.05 | 53.74 → 25.06 |
| Packet preparation, seconds | 36.34 → 36.45 | 21.62 → 21.77 |

Peak k3s CPU and memory at dispatch were 12% and 11% in the first cohort, 3% and 10% in the second. Pi time excludes capacity checks and waits. Timing is descriptive. No token price was available.

For [fixed ballots](../../tests/scenarios/results/r1_pytest_values_20261226/v2/fixed.jsonl), endorsing all public rows recovered 0/16 → 16/16 links in each cohort. Withholding the dependency vote left zero links and all other voted failures intact in both arms. All 48 adversarial ballot expectations per arm passed in each cohort. All 32 default-v5 envelopes matched their respective baselines byte for byte.

Both targeted candidates met the [registered precision and recall thresholds](../../tests/scenarios/results/r1_pytest_values_20261226/v2/gates.jsonl). In the final candidate 16 occurrences had evidence for the root-candidate role. The other 32 independent defect claims retained unresolved causality. The external mutation labels establish that all 48 were seeded roots. This targeted comparison leaves general R1 qualification open. The 128-character literal limit, ambiguous calls and unsupported return types still bound attribution.

## Offline verification

The private operator archives include the plans, source trees, historical replay, packets, raw answers, load receipts, scores and a standard-library verifier. Extract each archive separately and run `python -I -B verify.py` at its root. This recomputes the scores and checks the evidence without sending requests or executing the subjects.

| Archive | SHA-256 |
| --- | --- |
| `skills-r1-pytest-values-33937e0-20261226.zip` | `6512cf38d258749dc20f725182b902e4a5cf7b1e5ad97154299f52e32a8df9a9` |
| `skills-r1-pytest-values-bce55bf-20261226.zip` | `3210d4d6ac6d2c870384de6931368fc296c51526b795fa5d7785fd7026c1265c` |

[General R1 qualification on six held-out projects](r1-general.md) checks the extended ballot on full repository snapshots.
