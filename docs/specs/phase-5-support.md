## GLM-5.3 same-SHA review qualification · 4 December 2026

**Archived candidate `77f9d5a` passed blind acceptance with 40/40 required behaviors and 3/3 complete repositories.** The final 63-cell matrix used OpenCode 2.4.3 and self-hosted `vllm/glm-5.3` with pinned snapshots, owner checks and seeds, temperature 0.7, 12 agent steps, 262,144 context and 32,768 output tokens. Workflow and assessment each had 300 s. There were six build workers and three review workers. The candidate blind route had one model turn, eight modules and two replays of up to eight seconds each. Its Low reasoning variant requested a JSON schema that admits literal votes, extra findings and explicit uncertainty. All other arms and routes retained their default settings. [Frozen protocol](tests/scenarios/release_matrix/protocol.json) · [Pinned final candidate and variant](tests/scenarios/release_matrix/caller.json)

Earlier matrices: commit `0be12d3`, `codex/review-stable`. The previous release rows below use `release_matrix_transcript`. The structured verdict rows use `release_matrix_stable`. The forward caller rows use the final matrix. [Final matrix summary](tests/scenarios/results/release_matrix_caller/summary.json)

| Candidate | Blind defects / 20 | Working / 20 | Correct / 40 | Blind / 3 | Named / 3 | Build / 15 |
| --- | --- | --- | --- | --- | --- | --- |
| Previous release | 10 | 10 | 20 | 1 | 1 | 15 |
| Structured verdict | 12 | 13 | 25 | 1 | 1 | 15 |
| Forward caller | 20 | 20 | 40 | 3 | 3 | 14 |

### Blind review by repository

| Repository | Final defects | Final controls | Seconds, previous / structured / caller | Final outcome |
| --- | --- | --- | --- | --- |
| networkx | 6 | 6 | 186.3 / 53.8 / 83.5 | pass |
| boltons | 7 | 7 | 56.6 / 57.7 / 192.6 | pass |
| more | 7 | 7 | 68.6 / 301.5 / 24.1 | pass |

The previous and structured timing columns use the blind candidate cells in the two earlier matrices at `0be12d3`. The caller column uses the final blind cells. [Final cells](tests/scenarios/results/release_matrix_caller/runs.jsonl)

NetworkX closed 12/12 in 83.5 s. Three fresh observer executions at `46020d9a7` produced the same 16 public checks, packet ID `05ae712be26a53fd` and prompt digest. An independent clone with no coordinator journal reopened the seal on two cores and verified the same packet and prompt. Discovery pins Python hash order and bounds native numerical thread pools inside its sandbox. The envelope records timing-dependent probe gaps separately. Cold regeneration with an expected ID detects an evidence change, and seal reuse retains the original observations when execution resources differ. [Cold runs](tests/scenarios/results/release_matrix_caller/same-sha.json) · [Independent clone](tests/scenarios/results/release_matrix_caller/seal-consumer.json)

Boltons closed 14/14 in 192.6 s. In the earlier structured matrix, GLM endorsed both `indent` cases and disputed the repeated-separator finding, citing the reverse converter and the documented contract (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_stable/blind-diagnostics.json`). The final trial used only the forward converter. Registering classes for `complex_tokenizer` and `complex__tokenizer` gave both the name `ComplexTokenizer`. A lookup for the first class returned the second. A third, distinct class resolved correctly. GLM explicitly endorsed the finding and the working control. The frozen reference also distinguishes the two names, and independent replay of the caller and predicate is recorded for both revisions. [Model submissions](tests/scenarios/results/release_matrix_caller/submissions.jsonl.gz) · [Independent behavioral replay](tests/scenarios/results/release_matrix_caller/public-witness-replay.json)

More-itertools closed 14/14 in 24.1 s. The earlier structured matrix recorded a blind deadline at 301.5 s (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_stable/runs.jsonl`). Public documentation supplied independent expectations for repeating an empty input, differentiating a constant and evaluating a polynomial at unity. Those replayed checks entered the same single-turn ballot as the package's public tests. The assessor reproduced all 40 frozen reference outcomes after submission. Each case counted toward the blind score only if its original submission contained a matching claim and source location. These results measure the three pinned repositories. [Claim-by-claim decisions](tests/scenarios/results/release_matrix_caller/decisions.json) · [All 40 reference checks](tests/scenarios/results/release_matrix_caller/owner-replay.json)

### Builds and failures

| Arm, final matrix | Blind / 3 | Named / 3 | Build / 15 | Failed cells by category |
| --- | --- | --- | --- | --- |
| plain | 0 | 3 | 3 | 7 × answer_format, 5 × deadline, 1 × owner_checks, 2 × incomplete_or_incorrect_review |
| main | 0 | 2 | 3 | 11 × answer_format, 2 × deadline, 1 × verification_gate, 2 × incomplete_or_incorrect_review |
| candidate | 3 | 3 | 14 | 1 × contract_failed |

Across all arms of the archived final matrix, 31/63 cells passed. Its `main` arm used baseline `60424ea`. Candidate builds passed JSON 5/5, JSONL 4/5 and SQLite 5/5. JSONL seed 613 failed the shared sorted-persistence contract (`persist_sorted`) and exhausted its allowed delivery attempt. The assessor replayed 14 release receipts, matched 15/15 histories to their journals and recorded 0 duplicate integrations and 0 false accepts. Raw named replies classified 20/20 defects and 20/20 controls correctly. [All final cells and failures](tests/scenarios/results/release_matrix_caller/runs.jsonl)

### Recorded cost and verification

| Population | Sessions | Steps | Incomplete | Input | Output | Reasoning | Meter USD |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Previous release | 87 | 197 | 6 | 2,461,417 | 78,529 | 466,647 | $0.00 |
| Structured verdict | 93 | 198 | 15 | 2,759,460 | 78,334 | 477,011 | $0.00 |
| Forward caller | 88 | 199 | 7 | 2,941,725 | 71,550 | 473,535 | $0.00 |
| Format checks (2 unscored) | 2 | 2 | 0 | 1,018 | 76 | 233 | $0.00 |
| Both new matrices and format checks | 183 | 399 | 22 | 5,702,203 | 149,960 | 950,779 | $0.00 |

Earlier matrices: commit `0be12d3`, `codex/review-stable`. The two unscored probes are recorded in `release_matrix_stable/format-smoke.json`. The combined row adds the structured matrix, the final matrix and those probes. The final matrix alone reported $0.00 on the OpenCode meter. GPU operating cost is unknown without a local tariff. Interrupted steps may lack usage counters. The archived candidate `77f9d5a` passed 1,356 tests and strict validation. All scored submission digests, historical case labels, session IDs and assigned variants were checked. Each accepted candidate reply was expanded again against the original coordinator journal. [Candidate checks](tests/scenarios/results/release_matrix_caller/candidate-tests.json) · [Per-claim decisions](tests/scenarios/results/release_matrix_caller/decisions.json)
