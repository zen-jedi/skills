# Blind R1 checks for missing tests and uncertain attribution

The [preceding panel](r1-indirect.md) missed two components and counted nine unmatched component/snapshot pairs per seed. These came from four APIs. A discrepancy on unedited code can be genuine. Counting it as a newly induced defect would still be wrong. This study keeps both the registered count and the reason for uncertainty.

## Changes to the opt-in v6 observer

* On dateutil, importing the paired suite failed. The isolated import of its timezone dependency failed on the missing `six` module. The [calendar fallback](../../scripts/lib/contract_probe.py) interprets a restricted, undecorated test containing assignments of standard calendar values and a final direct boolean assertion. It calls the bound public function with reconstructed values. It never imports the test module or executes the setup statements. Only an exact boolean disagreement is offered. Collection failure stays visible. With a negative one-day tolerance, `within_delta` returned false where the test required true.
* On urllib3, the old observer had the failing assertion. The displayed transcript cut the call after `guess_`. The [pytest observer](../../profiles/python-public-api/pytest_probe.py) now records bounded literals from the direct call and parametrized membership assertion. The [ballot](../../scripts/lib/review_packet.py) shows that `guess_content_type('notsure')` returned `None` when the required set of alternatives was `['application/octet-stream']`. The baseline vote in this run also accepted the truncated observation. Credit this as retention. The earlier abstention cannot be attributed to truncation alone.
* The [doctest observer](../../scripts/lib/example_probe.py) retains unresolved discrepancies as diagnostics. A matching exception class with different message text does not establish a primary fault here. A bytes/text conflict requires the bytes return annotation, an earlier passing bytes example and an exact UTF-8 payload match. A caller that maps keys through an explicit callback is withheld when the observed key sequence is accounted for by its returns and the structure and payloads match. This does not automatically promote the callback. It needs independent evidence.
* These are deliberately narrow observations. Exact message wording can itself be contractual. An annotation and examples can disagree. A callback can coincide with an unrelated computation. Such gaps warrant review. [Counterexamples](../../tests/unit/test_review_precision.py) keep changes to exception class, payload, and unmapped values visible. The default ballot remains v5.

## Protocol and separation

The chat recorded `skills-r1-blind-precision-v1` at 2026-12-28 08:37:12 UTC+05:00, before inference. The [registration](../../tests/scenarios/results/r1_precision_20261228/registration.json) SHA-256 is `7d4ca7ef10d6d714cb7b207e5c93562f8b3f474167b4a10ff47f04d2ff5dc262`. The [plan](../../tests/scenarios/results/r1_precision_20261228/plan.json) binds versions `09102ac` and `ac54ba9`, snapshots, order, seeds, criteria and collection scripts. All project trees start at one root commit without a remote, parent, reference or supplied diff. Each ballot uses two isolated observations. The scoring harness separately checked unchanged behavior, one edit at a time, joint edits, no-op controls and off-path inputs. It did not supply those results to the observer or voter.

Each version generated fresh blind packets on the same 85 snapshots, eight modules maximum and eight seconds per replay. The 67 historical snapshots cover 57 changes across 25 development projects with one seed (916091). Six new projects contributed 18 clean, no-op and edited snapshots. Both fresh seeds (916077 and 916087) used the same packet per version and snapshot. Paired versions were shuffled. Voting repetitions measure stability, not independent edits.

Pi 1.12.0 ran without Ponytail, tools, extensions or previous sessions inside a network-isolated Bubblewrap client. A broker checked the corporate service endpoint, `deepseek-v4.1-flash`, load and queue before each submission. Maximum 206 sequential requests and 2,048 output tokens each. No retries after sending. Client telemetry cannot attest to isolation on the model server.

## Independent transfer

Selection was by source inspection, without scoring any new packet before registration. The three original releases are pytz (release_2024.2), idna (v3.10) and docstring_parser (0.16). The other three are constructed mechanism tests. None of the six project names appeared in earlier plans. The new inputs are independent of development data but do not form a random sample.

| New panel | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | ---: | ---: | ---: | ---: |
| Upstream, both seeds separately | 0/4 | 0/4 | undefined | undefined |
| Controlled, seed 916077 | 4/6 | 6/6 | 4/10 | 6/6 |
| Controlled, seed 916087 | 4/6 | 6/6 | 4/9 | 6/6 |
| Combined, seed 916077 | 4/10 | 6/10 | 4/10 | 6/6 |
| Combined, seed 916087 | 4/10 | 6/10 | 4/9 | 6/6 |

The gain is confined to two calendar assertions in journey. Both engines detected the two membership failures in waystation. In keycraft, the updated observer withheld the dependent caller and retained both the independent callback failure and a separate value corruption. The distinct primary component count includes all claims on clean and no-op snapshots. Empty claim sets have undefined precision.

All four misses on the original releases remain in both denominators. The selected files included the affected modules. No defect option was produced for either idna range function or the docstring_parser parser. In pytz, the option on `FixedOffset(0) is UTC` was present but neither version obtained a primary vote. The overall 90% precision bar was reached on six claims, all controlled. Overall recall was 60%, below the required 85%. There is no general qualification or production-default recommendation.

## Historical results

| Outcome on paired snapshots | Baseline | Candidate |
| --- | ---: | ---: |
| Dateutil negative tolerance | 0/1 | 1/1 |
| urllib3 content type | 1/1 | 1/1 |
| Other previously supported edits | 55/55 | 55/55 |
| Overall recall | 56/57 | 57/57 |
| Overall precision | 56/65 (86.15%) | 57/57 |
| Unmatched primary claims | 9 | 0 |

The baseline reproduced exactly the nine prior component and snapshot combinations. Both engines retained the independent wrong-value finding on the edited `normalize_hex` function.

| API | Original unmatched cases | Candidate | Reason for withholding |
| --- | ---: | ---: | --- |
| python-utils `to_str` | 3 | 0 | The annotated bytes result agrees with a passing bytes example and encodes the exact expected text. Other examples request text. |
| webcolors `html5_parse_simple_color` | 3 | 0 | Same exception class, different wording. |
| webcolors `normalize_hex` | 2 | 0 | Quotation changes in error messages on clean and no-op snapshots. |
| python-utils `apply_recursive` | 1 | 0 | The key differences follow the supplied callback. The independent callback mismatch was retained. |

The candidate met the two recovery and 55 retention requirements without a paired loss, new unmatched claim or false demotion. [Interventions](../../tests/scenarios/results/r1_precision_20261228/causes.json) reproduced both historical failures and all six accepted new failures only on their respective single edit and joint snapshot. The pytz failure also reproduced independently, but it was not endorsed. It remains a miss. Uncertainty is not counted as successful protection.

## Cost and verification

| Arm | Packets | Votes | Packet s | Client s | Inference s | Tokens | Generated | Gap entries | Explicitly guarded |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| New baseline | 18 | 36 | 183.82 | 90.77 | 8.99 | 31,006 | 2,364 | 30 | 20/40 |
| New candidate | 18 | 36 | 180.25 | 97.63 | 8.14 | 29,847 | 2,163 | 31 | 20/40 |
| Historical baseline | 67 | 67 | 643.65 | 115.88 | 14.46 | 102,587 | 4,718 | 24 | 41/90 |
| Historical candidate | 67 | 67 | 580.82 | 120.22 | 15.64 | 101,685 | 4,774 | 24 | 41/90 |

Each packet is counted once. Inference is part of client time. Preparation overlapped voting and host load varied. These timings do not establish a general speedup. All 206 replies were valid. There were no unverified extra findings, false demotions or secondary votes. At submission the peak k3s CPU and memory readings were 37% and 13%. No waiting requests or preemptions were reported. Total usage was 265,125 tokens including 14,019 generated.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k precision` to check [packet evidence](../../tests/scenarios/results/r1_precision_20261228/packets.jsonl), [votes](../../tests/scenarios/results/r1_precision_20261228/votes.jsonl) and [scores](../../tests/scenarios/results/r1_precision_20261228/gates.jsonl).

The separate archive `skills-r1-precision-ac54ba9-20261228.zip` has SHA-256 `d9087ce783dcedd7b7eb350f6e9255c06597a3530d7f0044a0df8d374b0c1270`. After extraction, run `python3 -I -B verify.py` inside it. Supply the absolute baseline and candidate checkout paths as two additional arguments for prompt reconstruction and vote expansion. Both pinned engines matched every corresponding recorded expansion. The standalone checks passed again after extraction.
