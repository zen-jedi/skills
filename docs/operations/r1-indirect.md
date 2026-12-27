# Blind R1 replay of indirect calls and dense tests

The [preceding study](r1-three.md) left three missed components. Arrow had already shown intermittent availability. A new paired run can distinguish retention from an actual increase. All three are development cases. Fresh transfer results are reported separately.

## What the observer can establish

* **Arrow.** Pytest can spend most of the deadline rewriting assertions in tests it will never run. For the opt-in v6 [pytest observer](../../profiles/python-public-api/pytest_probe.py), a paired file containing more assertions than the 100-item replay limit and at least one direct check uses native Python assertions. The tests, collection order, replay count and timeout stay fixed. Direct evidence still requires a matching traced call, source assertion and failure. Rich pytest introspection can be lost on this path. It is not a license to infer an outcome from the test name.
* **Unidecode.** A literal string doctest can call an exported alias. The [observer](../../scripts/lib/example_probe.py) requires the name in the example and the documented function to resolve to the same function object. The returned frame, file, qualified name and displayed representation must agree. A second function documenting the same alias is not credited for a call it did not receive.
* **Tabulate.** A two-statement example builds a record and compares a consumer's output to a string. The assertion alone says only that the equality is false. For a bounded pair of nested named tuples, the observer looks for a unique discrepant field with a peer carrying the supplied string. The consumer must reproduce the mismatch, return the required output with just that field changed, and reproduce the original mismatch on restoration. Ambiguous cases within this check stay unresolved. This demonstrates a dependency on the field under that input. It does not prove every failure downstream of a factory belongs to that factory.

The [v6 ballot](../../scripts/lib/review_packet.py) displays the observed and expected strings and the field change. Matching observations on two isolated replays and a valid vote are still required. The released v5 default is unchanged.

## Pre-run commitments

The chat recorded [registration](../../tests/scenarios/results/r1_indirect_20261228/registration.json) for `skills-r1-blind-indirect-v1` at 2026-12-28 02:14:02 UTC+05:00, SHA-256 `daf353b11c7e0b7eba9ed60a53c6c77b52dfd8cd03153d44df823ca780b288d3`. The [plan](../../tests/scenarios/results/r1_indirect_20261228/plan.json) binds engines `793b646` and `089d782`, order, sample, protocols, client and budgets.

Each reviewed tree is a single root commit without a remote, parent, reference tree or change list. The scoring harness separately tested clean behavior, each isolated edit, joint edits, off-path inputs and no-op controls. The review receives only the current project and its own executable checks. No previous packets or votes were reused.

* The development panel contains 47 seeded edits on 49 snapshots from 19 previous projects. One paired seed was used.
* The new panel contains five seeded edits in three original releases (python-utils, webcolors and dateutil) and five in three controlled projects (mintlabels, spoolformat and flagvault). None of the six projects appeared by name in earlier panels. These were purposively chosen examples, with sources visible to the designer. The three controlled projects target the mechanisms under study. They are not additional upstream releases.
* The new panel has 18 clean, no-op and joint snapshots. Each version uses one fresh sealed packet per snapshot. Two paired seeds reuse that packet to measure voting stability. Slots within each pair were shuffled. The unit of transfer is an edit, not a vote.
* Bubblewrap isolated Pi 1.12.0 with no tools, extensions, Ponytail, credentials or prior conversation. The broker checked the corporate service endpoint, model, queue and load before each sequential call to `deepseek-v4.1-flash`. The packet budget was eight modules and eight seconds per replay. The reply cap was 2,048 tokens.
* A hit requires a replayed primary finding on the correct component inside the edited function. The registered precision denominator includes unmatched claims on clean and no-op trees. The [intervention records](../../tests/scenarios/results/r1_indirect_20261228/causes.json) separately check whether the exact behavior appears on the relevant single edit and joint input only. A surfaced candidate alone earns no credit.

## Transfer to new projects

Both seeds (915181 and 915191) produced these same per-seed component counts. Precision uses the distinct primary component claims within each slot, summed across fault, clean and neutral slots. Multiple examples of one component in a slot count once.

| Panel | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | ---: | ---: | ---: | ---: |
| Three upstream releases | 4/5 | 4/5 | 4/13 | 4/13 |
| Three controlled projects | 3/5 | 5/5 | 3/3 | 5/5 |
| All six | 7/10 | 9/10 | 7/16 (43.75%) | 9/18 (50%) |

The two gains are the exports in mintlabels. Both engines already recovered both spoolformat edits and the flagvault edit. There is no observed gain on the three new upstream releases. Both found the two changes each in python-utils and webcolors. Both selected the upstream `dateutil.utils` module but offered no defect for `within_delta`. The upstream suite includes `test_utils_within_delta_with_negative_delta`. File selection succeeded and the vote had no candidate to accept. The aggregate diagnostics do not identify the precise cause for this one test.

The nine unmatched claims per seed occur on the same components and snapshot types before and after. Three concern `to_str` returning bytes, three concern the error message of `html5_parse_simple_color`, and two concern the quotation marks in `normalize_hex` exceptions. These discrepancies also occur on unmodified code. On the edited webcolors snapshot the distinct case-normalization error is supported by a failing assertion. The remaining claim is a caller, `apply_recursive`, displaying keys produced by a changed callback. All nine remain charged against precision. None proves a new defect in an unmodified release.

The 85% recall threshold was reached on the combined panel. The 90% precision threshold and the zero-unmatched-primary requirement failed. The same misses and unexpected claims persisted across both seeds. There is no evidence here to promote v6 to the default.

## Historical recovery and its limits

| Edited component | Baseline | Candidate | Deciding evidence |
| --- | ---: | ---: | --- |
| Arrow `get_locale` | missed | found | The paired assertion from `test_custom_locale_subclass` reached the ballot. Other Arrow hits stayed at three. |
| tabulate `simple_separated_format` | missed | found | Both packets offered the failure. Only the new one had a string comparison and the intervention on `tsv.datarow.sep`. |
| unidecode `unidecode_expect_ascii` | missed | found | Only the new packet offered the failure through the public alias. |
| Other 44 previously supported edits | 43/44 | 43/44 | Both versions abstained on the same urllib3 claim. |
| Full historical panel | 43/47 | 46/47 | Precision 43/43 and 46/46. No matched hit lost. |

Both engines supplied the exact same urllib3 packet (SHA-256 prefix `90e972245b`) as in the preceding panel. This time both votes declined `guess_content_type` because the compared list and input were not visible in the row. A previous vote accepted it. The all-44 retention criterion therefore failed even though there was no paired regression. The old vote was not substituted. A change of voting seed and run prevents attributing this difference to one particular factor.

Exploratory Arrow module timings in seconds, before registration, on the same sandbox and inputs (baseline first, two observations per condition):

| Input | Baseline | Candidate |
| --- | --- | --- |
| Edited | 6.85, 7.41 | 2.38, 2.33 |
| Clean | 7.21, 6.00 | 2.23, 1.98 |

The baseline sometimes did expose the assertion. This is consistent with sensitivity to the eight-second replay deadline. The registered edited Arrow **whole packet** took 49.50 s and 48.81 s respectively, including unrelated modules. The module times do not predict a general speedup.

## Cost and completeness

| Panel and arm | Packets | Votes | Packet s | Pi client s | Model s | Total tokens | Generated tokens | Gap entries | Guarded controls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| New, baseline | 18 | 36 | 263.71 | 106.89 | 7.98 | 61,513 | 2,595 | 8 | 28/40 |
| New, candidate | 18 | 36 | 272.89 | 106.86 | 8.21 | 58,354 | 2,678 | 11 | 28/40 |
| Historical, baseline | 49 | 49 | 814.92 | 155.30 | 11.69 | 70,963 | 3,720 | 22 | 27/70 |
| Historical, candidate | 49 | 49 | 802.99 | 155.79 | 11.75 | 71,617 | 3,748 | 21 | 27/70 |

Packet cost is counted once per snapshot and arm. Model time is contained in client time. Preparation and voting overlapped, so the columns are not additive elapsed time. The 170 submissions consumed 262,447 tokens including 12,741 generated. At submission, the highest sampled k3s node CPU and RAM readings were 53% and 13%. No manager reported a queued request or preemption. No invalid replies, extra findings outside the ballot or false demotions occurred. Neither arm classified a finding as a secondary symptom, including the caller noted above. Guarded controls count only explicit positive protection, not all abstentions on unedited inputs.

## Independent checks

After the votes, the exact candidate behaviors for all three historical targets were absent on the unmodified snapshot, present with just their own edit and present with the edits together. Arrow raised `ValueError` for the custom locale. The tabulate consumer emitted spaces in place of tabs. The unidecode example lost its final space. All nine new hits in each seed also had at least one individually supported behavior. Two voted exception-message examples under `normalize_hex` were already present without edits. They do not support attribution even though a separate assertion in the same function does.

The post-vote callback check changed only the callable passed to `apply_recursive`. The key from `camel_to_underscore` changed from `spam_eggs_and_bacon` to `spam-eggs-and-bacon` on the edited tree. With `str.lower` the result was `spameggsandbacon` in all three snapshots. This supports treating the caller's failure as a symptom for this input. These additional checks did not change the registered scores.

* Recount [packet evidence](../../tests/scenarios/results/r1_indirect_20261228/packets.jsonl), [votes](../../tests/scenarios/results/r1_indirect_20261228/votes.jsonl) and [gate results](../../tests/scenarios/results/r1_indirect_20261228/gates.jsonl) with `python -m pytest -q tests/scenarios/test_r1_replay.py -k indirect`.
* The separate archive `skills-r1-indirect-089d782-20261228.zip` has SHA-256 `978aefb89f6b32259100ed12cf80b81f1bb68b319d6b6a9935f94633ed5336e0`. After verifying and unpacking it, run `python3 -I -B verify.py` inside it. Supply the absolute baseline and candidate checkout paths as two additional arguments to reconstruct every prompt and expand votes with the corresponding pinned engine. Both checks passed offline. The archive includes receipts and witnesses. It excludes checkouts and service credentials. Local timestamps and load samples are client observations.
