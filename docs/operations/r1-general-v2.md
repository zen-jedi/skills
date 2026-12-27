# General R1 qualification on a second held-out sample

**R1 did not qualify.** Blind review found the same five of 24 planted regressions on both passes. Seven were outside the selected files, ten more lacked a replayed defect option and two received explicit abstentions. A perfect vote on every available defect option would still reach only 7/24 (29.2%). Keep the ballot opt-in. This study changes no runtime behavior.

## Decision rule and timing

The operator chat recorded [skills-r1-general-v2](../../tests/scenarios/results/r1_general_v2_20261227/registration.json) on 27 December 2026 at 15:58:03 UTC+05, SHA-256 `2b0330069af3b8e320bbfa99a1365b8a0a37313c224dff6f7487e807840209bb`. The [plan](../../tests/scenarios/results/r1_general_v2_20261227/plan.json) pins engine `912cedf5e5dde8cffba7d008bd58fb5314d99495`, cohort, edits, inputs, expected outputs, scripts, budgets, scoring and order.

The first local invocation stopped before sending anything because the runner lacked a binding for the broker module. A [launcher](../../tests/scenarios/results/r1_general_v2_20261227/launch.py.txt) supplied the pinned module. Its SHA-256 `17dc7e080ed1f737148ecb90abdf3dd80a46efd34140c2780c0e21eb066fe7da` was posted at 15:59:06 UTC+05. The registered files, packets and slots stayed unchanged. The first request went out at 15:59:19. The chat is the external timestamp record. Local receipt clocks alone cannot establish priority.

The [two registrations](../../tests/scenarios/results/r1_general_v2_20261227/cells.jsonl) each require micro recall of at least 85% and precision of at least 90%. General qualification also requires full blind coverage, verified explanations and independent human confirmation. Named review is diagnostic only. Unverified answers, missing votes and omissions earn no hits. All scheduled targets stay in the denominator. There was no independent human adjudication.

## Projects and controls

The six public Python projects were absent from the recorded prior cohorts. Screening included 14 previous plans and available earlier candidate lists. Bottle was excluded at intake because it had appeared on an earlier list. There were no substitutions after registration. This convenience sample measures recovery of planted regressions in real code. It cannot establish performance on naturally occurring bugs, other languages or projects unseen in model training.

| Pinned release | Scope inspected / remaining | In selected files | Offered | Blind hits / claims, each seed | Named hits / claims, seed 1 | Named hits / claims, seed 2 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Arrow 1.3.0](https://github.com/arrow-py/arrow/tree/87a1a774aad0505d9da18ad1d16f6e571f262503) | 21 / 0 | 4 | 2 | 0 / 0 | 2 / 4 | 3 / 5 |
| [isort 5.13.2](https://github.com/PyCQA/isort/tree/c655831799765e9593989ee12faba13b6ca391a5) | 80 / 33 | 1 | 0 | 0 / 0 | 3 / 3 | 3 / 3 |
| [Rich v13.9.4](https://github.com/Textualize/rich/tree/43d3b04725ab9731727fb1126e35980c62f32377) | 80 / 110 | 3 | 3 | 3 / 3 | 2 / 3 | 2 / 3 |
| [tqdm v4.67.1](https://github.com/tqdm/tqdm/tree/0ed5d7f18fa3153834cbac0aa57e8092b217cc16) | 67 / 0 | 2 | 0 | 0 / 0 | 1 / 2 | 1 / 2 |
| [urllib3 2.3.0](https://github.com/urllib3/urllib3/tree/2f68c5363ef632d73dd4d9300289d7ce5ff275b4) | 80 / 3 | 4 | 2 | 2 / 2 | 4 / 4 | 4 / 4 |
| [wheel 0.45.1](https://github.com/pypa/wheel/tree/7855525de4093257e7bfb434877265e227356566) | 59 / 0 | 3 | 0 | 0 / 0 | 3 / 5 | 2 / 4 |

Each project has four targets per seed, so recall is hits divided by four. Zero claims leave precision undefined. Scope counts are per snapshot and agree between clean and faulty copies. The 146 outstanding entries across three projects independently prevent qualification.

Snapshots retained upstream tracked files and tests without Git history. Identical version metadata was supplied to both copies for urllib3 and isort. No labels, fixtures or test wrappers were added. For each changed function the plan specifies one affected input and one counterexample that should still work. An isolated Python 3.14 oracle evaluated eight inputs per project on the clean tree, four single-edit trees and the combined tree. All 288 results matched the plan. Each single edit changed only its own case among those inputs. The joint edits preserved all controls.

## Procedure and scores

A seeded shuffle (580987) scheduled 24 blind turns before 12 named turns. Seeds 581029 and 581041 each reused the same 18 prepared packets. The 48 target opportunities per route represent 24 distinct defects clustered in six projects. Repeated votes measure consistency. Treating them as independent would overstate the evidence.

Blind review received no targets, history, diff, oracle or expected answers. Scope used `review start --polyglot` with budget 80. The sealed v6 ballot used budget 8 and timeout 8. Stock `review expand` had to reproduce a primary defect on the faulty snapshot in the correct function with a line inside its span. Each claimed component counts once per snapshot and seed. Clean claims count against precision. A clean guard covers a function and may exercise a different input from the oracle.

Named review received numbered function code and eight shuffled contracts on the faulty tree, without observed outputs or truth labels. Credit required both the affected case and the exact edited line. The different evidence, scoring and controls preclude attributing the score difference to any one change.

| [Gate](../../tests/scenarios/results/r1_general_v2_20261227/gates.jsonl) | Recall | Precision | Misses | Controls guarded | Prompt + output tokens | Client total / median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Blind | 10/48 (20.8%) | 10/10 (100%) | 38 | 16/48 | 47,312 + 2,558 | 43.85 s / 1.50 s |
| Named | 30/48 (62.5%) | 30/42 (71.4%) | 18 | 41/48 | 15,598 + 692 | 13.26 s / 1.08 s |

Blind precision rests on five unique findings in just two projects. There were no clean defect claims, false merges, secondary demotions or unverified additions. Named review found 15/24 per seed, with 14 in common and 16 in the union. Five misses cited the wrong line, including `tqdm.cast` twice. Thirteen classified the failing input as working. Seven working inputs drew false alarms, including the `wheel.safe_name` control twice.

## Where the blind route lost evidence

* **Outside selected files (7).** isort `parse`, `remove_whitespace`, `naturally`, Rich `escape`, tqdm `cast`, `tenumerate` and wheel `parse_version`.
* **In selected files without a defect option (10).** Arrow `iso_to_gregorian`, `get_locale`, isort `normalize_line`, tqdm `disp_len`, `disp_trim`, urllib3 `to_str`, `to_bytes` and wheel `safe_extra`, `safe_name`, `normalize`. For example, the urllib3 guards exercised other inputs. The [packet diagnostics](../../tests/scenarios/results/r1_general_v2_20261227/packets.jsonl) include exhausted budgets, unavailable tests, unstable observations and probe errors. Aggregate counts do not identify which step lost each case.
* **Abstentions (2).** Both Arrow ballots questioned whether the contract excludes booleans and specifies the timestamp divisor. The existing tests explicitly reject `is_timestamp(True)` and require milliseconds to be divided by 1,000. Both seeds recorded those uncertainties and two further gaps on boundary samples in Rich and urllib3, eight gaps in all.
* **Credited (5).** Rich `set_cell_size`, `decimal`, `parse_rgb_hex` and urllib3 `guess_content_type`, `format_multipart_header_param`.

After voting, the [attribution audit](../../tests/scenarios/results/r1_general_v2_20261227/causes.json) ran each of the seven cited upstream pytest nodes on the clean tree and each individual edit in isolation. In 35 runs, each assertion failed at the cited test line only for its corresponding edit. That supports all five credited components and both Arrow misses. The audit supplied no information to the voter and changed no scores.

## Execution and replay

Pi 1.12.0 ran serially inside fresh bubblewrap namespaces with no Ponytail, extensions, tools, saved sessions or direct network access. The broker checked the served ID `deepseek-v4.1-flash` and vLLM 0.35.0 before use. This identifies the service without attesting model weights. Context was 65,536 tokens, generation capped at 2,048 per call, temperature 0.2, top-p 1, thinking disabled, transport timeout 90 s and outer timeout 180 s.

The [36 receipts](../../tests/scenarios/results/r1_general_v2_20261227/votes.jsonl) record distinct response ID hashes. No retries, timeouts, invalid replies or missing slots occurred. Total usage was 66,160 tokens. No tariff was available. Client totals exclude load checks and include inference of 7.68 s blind and 3.02 s named. Inventory, blind and named packet preparation took 34.75, 308.83 and 6.26 seconds respectively.

At send time k3s peaked at 39% CPU and 11% memory. Host load averaged at most 36.05 over one minute with at least 26,789 MiB available. Queue, existing requests, preemptions and KV usage were zero at the checks. The plan required CPU below 75%, memory below 80%, more than 8 GiB available, load below 48, at most one active request, no queue or preemption and KV below 10%. Preparation used the tighter CPU and load limits in the plan.

Run `python -B -m pytest -q -p no:cacheprovider tests/scenarios/test_r1_general.py` to [recompute both studies](../../tests/scenarios/test_r1_general.py) offline from their public receipts. The private archive includes raw packets, replies, replay checks and witness outputs. Its SHA-256 is `27db9a2283208ec0e55b6629e507be394770dfacca5ce13d0cc7e80f8f099cc7`. After extraction, run `python3 -I -B verify.py` or pass a trusted checkout of the pinned engine to re-expand the votes.

Prioritize tracing the ten in-file losses through discovery, execution and ballot selection. Track file selection and Arrow abstentions separately. This panel is now regression material. Differences from the [first study](r1-general.md) cannot establish a change in quality because the subjects and client version changed.

The [in-file replay study](r1-infile.md) separates the ten missing options from their recovery under an explicit preservation contract.
