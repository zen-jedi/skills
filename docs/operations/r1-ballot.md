# Independent votes in blind R1 review, 26 December 2026

The final v6 comparison recovered 44 of 48 seeded root occurrences, up from 38. It correctly separated 24 of 32 propagated failures. The remaining eight stayed visible and counted against precision. **Precision was 44/52 (84.6%), below the 90% gate.** Keep v6 opt-in. The R1 qualification remains open.

## How to interpret the output

Generate a fresh blind packet with `review packet --ballot-version 6 --ref <sha> --budget 8 --timeout 8`. Expand a response against its own packet with `review expand`. New packets bind the voting guidance and intervention records to their identity. The default remains v5.

* A wrong packet ID, invalid envelope or duplicate JSON key prevents expansion. A malformed ID in a v6 list becomes a gap. An omission of an unknown ID blocks implicit approval via `PUBLIC`. Explicit votes on unrelated rows survive. Conflicting decisions on one row do not authorize it.
* The packet supplies the observation behind every accepted ID. Raw model additions stay in `unverified_extra` or the gaps. A sampled W row records an executed result with a reviewer judgment. It supplies no independent oracle for attribution.
* A `root_candidate` is supported for a particular input. Two fresh snapshot processes must agree that the caller and dependency reproduce the original failures, changing one result to its independent expected value restores the caller, and restoring the original call reproduces the failure. Both observations need accepted votes. The evidence and caller move together into `secondary_symptoms`. A missing vote, competing oracle, chain, timeout or unsupported expression leaves causality unresolved.
* The intervention worker accepts direct Python calls with scalar literal oracles, including one consumed assignment. It handles up to 64 observations within two extra runs of up to two seconds each. Optional input sampling follows publication of the completed public checks. The timeout applies per probe, so total packet time can exceed it.

## Registration and controls

The [three plans and receipts](../../tests/scenarios/results/r1_ballot_20261226) pin the order, inputs, mutations, counterexamples, scoring rules and client hashes. Each registration digest was posted outside Git before sending its first request. Times use UTC+05. All three baselines are `d1f2758` with v6. Each row uses a disjoint set of eight exercises.

| Stage | Candidate | Posted | First send | SHA-256 of registration |
| --- | --- | --- | --- | --- |
| [1](../../tests/scenarios/results/r1_ballot_20261226/v1/registration.json) | `59fa62f` | 18:04:21 | 18:05:33 | `76ea9c49c69046c2e54bbd5f6db038a315fb9e86650f47621ba0071c60ee9149` |
| [2](../../tests/scenarios/results/r1_ballot_20261226/v2/registration.json) | `950cf45` | 18:08:57 | 18:10:03 | `8af74d8f4d9ba3df174073998ad1e60f3680ebedc59f76f3f6dcae85b04445c9` |
| [3](../../tests/scenarios/results/r1_ballot_20261226/v3/registration.json) | `1aabe31` | 18:15:27 | 18:16:42 | `6449631fc6bb806b97b707081c271d9893465642cc84ee45529de05dc105125f` |

Each exercise starts from a reference solution and an existing assertion in [Exercism Python](https://github.com/exercism/python/tree/c4eebb0e0865861062feaf4eab57110db8608c87/exercises/practice). The unmodified upstream tests passed in isolation (87, 96 and 95 respectively). Synthetic callers make causality observable. Test all eight combinations of an upstream mutation, a separate defect in a caller and an independent mutation in another API. Restoring only the upstream implementation fixes the two pure symptoms. The mixed caller still fails. Later stages include an overwritten result and a conditional control. Each stage covers four pytest and four doctest subjects. The shared generator and the small number of families limit generalization.

Each arm reviews the same clean and triple-fault trees under two seeds in randomized paired order. Each of 24 distinct roots, 16 symptoms and 48 clean components appears twice. The seeds measure repeatability. A unique defect component still in findings counts as a claim even if unresolved. Only an exact mutated component earns credit. A wrong cause or suppressed independent defect is a false merge. A missing observation, abstention or rejected answer earns zero hits for missing rows. The live comparison includes prompt, packet and expansion changes. The fixed offline ballots test expansion separately.

Pi 1.10.0 ran in a fresh bubblewrap namespace without Ponytail, tools, sessions or extensions. A relay checked the served ID `deepseek-v4.1-flash`, vLLM 0.35.0, endpoint and load before each serial request. No queued requests or preemptions were allowed, with at most one other running request and KV usage below 10%. The k3s CPU and memory limits were 75% and 80%. Observed maxima were 9% and 10% across sends. The server ID identifies the service, without an independent weights digest. Context was 65,536 tokens, output up to 2,048, temperature 0.2, top-p 1, thinking disabled. Transport timeout was 90 seconds inside a 180-second cell limit. All 192 turns returned verified replies. No retries after sending.

## Outcomes by stage

The before and after counts refer to the same subjects within each row. Only stage 3 measures the final change on an untouched set. No pooling across revisions.

| Stage | Hits / 48 | Misses | Claims | Precision | Explained / 32 | False merges | Invalid answers / 32 | Correct clean / 96 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 42 → 47 | 6 → 1 | 70 → 63 | 60.0% → 74.6% | 0 → 16 | 0 → 0 | 2 → 0 | 96 → 84 |
| 2 | 24 → 27 | 24 → 21 | 40 → 27 | 60.0% → 100% | 0 → 18 | 0 → 0 | 4 → 0 | 96 → 96 |
| 3 | 38 → 44 | 10 → 4 | 64 → 52 | 59.4% → 84.6% | 0 → 24 | 0 → 0 | 0 → 0 | 92 → 92 |

In stage 1 the model disputed passing pytest assertions in Darts. The first method recognized only the direct caller. Stage 2 clarified assertion outcomes and extended the check to one assigned value. On its eight faulty packets the stage 1 method found seven links offline and the next method found fourteen. During stage 2 the model sometimes rejected a defect precisely because the output was wrong. A speculative input also stalled Eliud’s Eggs before publication. Stage 3 clarified which classification the vote endorses and deferred speculative samples. A separate [offline replay](../../tests/scenarios/results/r1_ballot_20261226/v3/priorchecks.json) recovered six checks and two links on Eliud’s Eggs. Eight v5 packets matched the baseline byte for byte.

On stage 3 the selected files and snapshot IDs matched for every pair. All options, topics, clues and relations matched except on the faulty Square Root snapshot. There the baseline lost all observations to a timeout and the candidate retained five. On the other 15 snapshot pairs alone the result was 38/42 → 40/42 hits and 38/64 → 40/44 precision. The full denominator remains 48. See the [packets](../../tests/scenarios/results/r1_ballot_20261226/v3/packets.jsonl), [votes](../../tests/scenarios/results/r1_ballot_20261226/v3/votes.jsonl) and [gates](../../tests/scenarios/results/r1_ballot_20261226/v3/gates.jsonl).

The remaining four misses are two repetitions each of Trinary and Square Root. Their API names equal the corresponding module stem. The filter in [blind packet generation](../../scripts/lib/review_packet.py) skips that name. Both pure symptoms per family remain unresolved even when the caller fails reproducibly. The final 52 defect claims include 12 root candidates and 40 unresolved observations. Only the independent mutation labels establish which of those 52 are real roots. The next check should distinguish a same-named function with a replayed assertion from a module-level example.

## Counterexamples and costs

Six fixed ballots per faulty packet cover invalid vote elements, duplicate IDs, ambiguous bulk consent, a conflicting decision, an invented extra and an incorrect packet ID. Exact outcomes were 24/48 → 48/48, 23/48 → 44/48 and 23/48 → 48/48. Stage 2 had no options for Eliud’s Eggs in either arm. Four expectations requiring IDs were impossible and remained failures. In [stage 3](../../tests/scenarios/results/r1_ballot_20261226/v3/challenges.jsonl) the baseline rejected 25 of 40 untampered ballots and lost 33 expected votes. The candidate rejected none and lost none. Both rejected all eight wrong packet IDs. No unsupported extra entered the results. A separate historical replay of Inflection slot 03 changed from full rejection to 43 backed decisions and two reported ID errors. This older reply contributes no independent trial.

| Stage | Total tokens | Pi seconds | Median seconds | Inference seconds | Packet preparation seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 31,767 → 32,303 | 23.45 → 26.16 | 0.695 → 0.803 | 7.16 → 10.13 | 16.13 → 16.89 |
| 2 | 30,651 → 31,938 | 27.71 → 29.75 | 0.825 → 0.854 | 7.78 → 9.49 | 22.48 → 23.67 |
| 3 | 28,572 → 31,882 | 28.15 → 31.61 | 0.869 → 0.962 | 6.21 → 8.04 | 26.22 → 34.33 |

Pi time includes inference and excludes the relay’s load checks. Those checks and waits took 43.11 → 15.56 seconds in stage 3. Packet preparation counts 16 reusable packets per arm. Stage 3 prompt/output tokens were 27,356/1,216 → 29,922/1,960. No monetary rate was supplied. The final candidate met 85% recall but missed 90% precision. None of the six cells met both thresholds.

The operator archive `skills-r1-votes-1aabe31-20261226.zip` has SHA-256 `afdeea292d8a22bd7ed33a706bbcb8d06b6320204c315b2f90e1696e070fec4d`. After extraction, run `python -I -B verify.py` at its root to check the pins, snapshot trees, load receipts, answer hashes, recorded attempts, scores and evidence links offline. The check reads the recorded outputs without executing the subject code.
