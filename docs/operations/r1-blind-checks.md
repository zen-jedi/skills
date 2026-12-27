# Single-snapshot R1 file selection and test discovery

## Behavior under a fixed budget

In blind ballot v6, a module with executable assertions now competes with documented modules in the same queue. [Discovery](../../scripts/lib/discovery.py) counts distinct public functions reached by examples plus the extra functions covered by the best single paired test file. At equal breadth, documentation retains priority. Repetition of the same assertion cannot buy additional places. The existing filename fallback remains available. No file slots, probe time or test slots were added.

The [static inventory](../../scripts/lib/review_map.py) and [isolated pytest worker](../../profiles/python-public-api/pytest_probe.py) share a [single-line equality recognizer](../../scripts/lib/boundary_probe.py). Resolved calls in differently named tests can now lead to a pairing, including unittest equality checks and imported aliases. Setup calls, shadowed parameters, private targets and nested calls do not qualify for this new static path. A direct call observed at the failing assertion takes priority over an adjacent assignment to a different API.

A link only nominates a test for execution. The worker checks the runtime file, top-level definition, source line and actual test outcome. Ambiguous repeated calls provide no new direct result. For additional passing checks it requires an exact scalar return, excluding None because the profiler can also emit that value on exception unwinding. The host still requires a matching replay before admitting evidence. Missing dependencies and unexecuted paths remain gaps. The released v5 ballot is unchanged.

## Registration and sampling

The operator chat recorded [skills-r1-blind-checks-v1](../../tests/scenarios/results/r1_blind_checks_20261227/registration.json) on 27 December 2026 at 12:06:31 UTC+05. The first send was at 12:07:00. Registration SHA-256 including the newline is `66ccd92c842ab36b803b0d004b5c8cca86d3365fe2a1f5f874d763fdc34fbe41`. The external message supplies the timing reference. The [plan](../../tests/scenarios/results/r1_blind_checks_20261227/plan.json) binds both engine SHAs, upstream commits, snapshots, single-line edits, test IDs, oracle results, seeds, order, limits and criteria.

We froze the candidate before selecting cases from previously unused releases. This is a purposive test of discovery where an upstream check exists. It does not measure the incidence of bugs in production, general blind recall or model training overlap. Of 12 proposed edits across eight projects, two were excluded during oracle construction. A Marshmallow test required simplejson and Requests could not load a certificate file in isolation. No test was added or modified. For the ten retained edits, the selected tests passed on pristine sources, each isolated edit failed just its designated check and the joint failures were the union.

Each engine saw the same single-commit trees, one pristine and one jointly changed per project. No history, reference revision, diff, labels or oracle IDs were provided. Both ran blind v6 with eight files, eight seconds per probe and one paired test module per source file. A single sealed packet per engine and snapshot was reused for seeds 791759 and 791801. The 56 scheduled turns were paired in randomized order. Two seeds measure stability on ten distinct defects. The model could only vote on the evidence it received.

Selection success required more targets in the eight-file budget without losing any existing target. End-to-end success required more confirmed targets on both seeds, all previous hits retained and no increase in off-target claims. Count at most one primary defect per component per attempt, only within the edited function span, after expansion. Keep off-target claims on both clean and faulty runs in the precision denominator. Keep every failed attempt in the recall denominator. The release thresholds of 85% recall and 90% precision also require coverage and independent confirmation.

## Where targets were lost

| Upstream release | Planted targets | Rank before → after | Replayed defect candidates before → after |
| --- | --- | --- | --- |
| Boltons 24.0.0 | first, clamp | 1 → 1, 6 → 6 | 2 → 2 |
| distlib 0.3.9 | ensure_slash, path_to_cache_dir | 4 → 1 for both | 0 → 0 |
| Faker 33.1.0 | unidecode | outside budget → 5 | 0 → 1 |
| h11 0.14.0 | bytesify | 1 → 1 | 1 → 1 |
| MarkupSafe 3.0.2 | escape | 1 → 1 | 0 → 0 |
| Marshmallow 3.23.2 | merge_errors | 6 → 2 | 1 → 1 |
| w3lib 2.2.1 | replace_escape_chars, resolve_encoding | 1 → 2, 3 → 3 | 2 → 2 |

[Faulty snapshot packets](../../tests/scenarios/results/r1_blind_checks_20261227/packets.jsonl) contain 4 → 5 targets in the first position, 4 → 7 within two files, 7 → 8 within four and 9 → 10 within eight. These are target counts across projects. Two functions can occupy a single file. Prefix counts describe rank only. We ran the ballot only at eight files. In w3lib one target moved down by one position. The eight-file selection criterion passed with all original targets retained.

Faker's test_out_of_bounds checks a character outside the translation table. The new pairing connects that assertion to unidecode in the package initializer. The actual test failed twice, yielding a new defect option. Totals increased from six to seven distinct replayable targets. No previous target disappeared.

Three targets remained unconfirmed. Both distlib unittest cases failed in the isolated oracle. A separate direct run of the candidate probe returned passing assertions for both functions on clean code and no matching defect records on the faulty tree. Moving their file to first place could not correct the missing observations. In MarkupSafe the changed escape function returns a Markup subclass outside the scalar capture path. Both routes reported the unchanged wrapper escape_silent instead. A [separate check](../../tests/scenarios/results/r1_blind_checks_20261227/countercheck.json) confirmed the wrapper test passes on pristine code and fails with the escape edit alone. We counted both a miss and a false attribution. Two additional Marshmallow tests tracked the same merge_errors edit and earned no extra credit.

The w3lib read_bom and basic_auth_header examples expect text where the observed representation contains bytes. Both appear as discrepancies even on pristine code. They count against precision whenever accepted. These claims and the MarkupSafe symptom are separate from the new Faker discovery.

## Votes, cost and decision

**File selection improved. The stricter end-to-end criterion failed.** Every earlier hit remained and both seeds gained unidecode. On the first seed Pi also accepted read_bom in the changed w3lib snapshot where the baseline abstained. Both packets already contained the discrepancy. With only two votes per packet the additional false attribution cannot be assigned to a change in model behavior. The [turn records](../../tests/scenarios/results/r1_blind_checks_20261227/votes.jsonl) and [gate results](../../tests/scenarios/results/r1_blind_checks_20261227/gates.jsonl) keep that cost in the denominator.

| Measure | Before 59b3792 | After e9143d9 |
| --- | ---: | ---: |
| Hits per seed | 6/10, 6/10 | 7/10, 7/10 |
| Recall across both passes | 12/20 (60%) | 14/20 (70%) |
| Precision across both passes | 12/21 (57.1%) | 14/24 (58.3%) |
| Missed target occurrences | 8 | 6 |
| Off-target claims on clean / changed | 4 / 5 | 4 / 6 |
| Explicit passing checks on control targets | 14/20 | 18/20 |
| Gaps after expansion | 10 | 8 |
| Input + output tokens | 59,016 + 2,621 | 59,026 + 2,598 |
| Packet preparation, total seconds | 280.65 | 284.07 |
| Client seconds, total / median | 69.61 / 2.43 | 67.67 / 2.49 |

In baseline turn 53 the reviewer sent the unknown ID `28`. Expansion kept it as one of the ten gaps and retained the other valid votes. No replacement or correction was supplied.

The two engines produced 27 and 30 reports of unavailable paired tests respectively across 14 packets each. There were two unstable observations each, two probe errors before and none after. Unavailable probes did not remove any targets. There were no timed-out model requests, unverified extra claims, false merges or resends. Preparation ran under variable host load and partly overlapped inference. The small timing difference does not establish a speedup. No monetary tariff was available.

Pi 1.10.0 ran in fresh isolated bubblewrap clients with no Ponytail, extensions, tools or persisted sessions. The relay checked the served ID deepseek-v4.1-flash, vLLM 0.35.0, endpoint, health and load before each serial request. The served ID does not attest the model weights. Each turn allowed 65,536 context tokens, 2,048 output tokens and 90 seconds of transport time. Temperature was 0.2, top-p 1 and thinking disabled. At send time k3s peaked at 17% CPU and 11% memory with at least 21,577 MiB of available host memory. There was no competing inference request, waiting request, observed cache usage or preemption at those checks.

Keep this ranking in the opt-in v6 profile. R1 remains unqualified. Before considering a change of default, address lost unittest failures, distinguish wrapper symptoms and verify the expected type of doctest values on fresh controls. The seven projects are now regression cases.

Run `python -B -m pytest -q -p no:cacheprovider tests/scenarios/test_r1_replay.py` for the [offline recount](../../tests/scenarios/test_r1_replay.py). The private evidence archive contains all 28 sealed packets, raw replies, expanded decisions, load receipts, acquisition scripts and offline verifier. Re-expanding all 56 replies with their original engines reproduced the recorded decisions. Its SHA-256 is `25e8c38009458cf9aa363abc5bc01a337af13144bd0ea1d668fba0d467f61e02`.

[Follow-up on unittest and text forwarding](r1-unittest.md) traces the three historical misses through replay and voting, with separate independent comparisons.
