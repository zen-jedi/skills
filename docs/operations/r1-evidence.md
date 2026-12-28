# Blind R1 evidence for packed ranges, codec arguments and blank lines

The [previous study](r1-observe.md) left five observed misses. They are development cases here. The following changes affect the opt-in v6 review. The default remains v5.

## Failure mechanisms

* **aislebins** — The inventory skipped the entire module despite a documented half-open interval and packing formula. The [inventory](../../scripts/lib/review_map.py) now uses the same layout recognizer as the [isolated observer](../../scripts/lib/contract_probe.py). It can select a module without a doctest. The observer checks the encoder and membership function independently on two intervals. A hint alone earns no finding. Ambiguous layouts, mismatched variables and decorated producers are negative controls.
* **urllib3** — Both previous votes withheld the inferred codec relations. The test suite passes explicit encoding arguments on ASCII data that cannot distinguish the codecs. The observer now changes only the named encoding on one input valid in both codecs. The additional comparison requires exact built-in result types, a passing UTF-8 control, distinct Python codec outputs and identical observed returns. It accompanies a separate Latin-1 mismatch. Fixed-codec documentation is a counterexample. Each inferred relation still requires an explicit vote. The same narrow static signature and direct codec calls can also qualify an unpaired module for inspection.
* **linetidy** — The previous pair disagreed despite identical request hashes. For the narrowly recognized blank-line contract the observer now reports how many empty lines remain between intact anchors. One separator means zero interior empty lines. An input with one empty line must pass first. Conditional prose and changed anchors do not support the comparison. A single new vote cannot establish that future votes will be stable.

## Protocol

The chat recorded `skills-r1-blind-evidence-v1` on 2026-12-28 at 14:04:36 UTC+05:00, before the first inference. The [registration](../../tests/scenarios/results/r1_evidence_20261228/registration.json) SHA-256 is `ab182cbd8299b4e43d1773866292bbee44a2757e20e416f13bdde4e0ef9a3e0f`. The [plan](../../tests/scenarios/results/r1_evidence_20261228/plan.json) binds the baseline `6901da9`, candidate `21a295a`, source trees, scripts, paired order, seeds, budgets and decision rules.

Each review uses a single root snapshot with no parent, remote, diff or supplied answer. The external scorer separately verifies clean, individual, joint and neutral edits with off-path controls. Each version constructs a fresh packet per snapshot, with at most eight modules and eight seconds per replay. A finding requires a replayed primary claim in the correct component and function span. Unmatched claims on all snapshots count against precision. An invalid vote earns no hits and keeps its denominator. Post-vote reproductions cannot rescue missed votes.

The history covers 37 projects, 103 snapshots and 77 changes at seed 918067. The independent panel has six new projects, 18 snapshots and ten changes. It includes python-webencodings v0.5.1, pytimeparse 1.1.9, rfc3986 2.0.0 and three purpose-built projects. The sources were selected by inspection and checked against earlier plans. No transfer packets or votes were reviewed before registration. The two new seeds (918049 and 918059) reuse the same packet per version and snapshot. They measure voting stability on ten edits. The sample is small and non-random.

Pi 1.12.0 ran inside a network-isolated Bubblewrap client without Ponytail, tools, extensions or prior sessions. The broker checked the corporate service endpoint, `deepseek-v4.1-flash`, k3s utilization, host load and queue before each submission. Client telemetry does not attest to server isolation. The cap was 278 sequential submissions with 2,048 output tokens each and no retry after sending.

## Transfer

| Seed | Stratum | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | --- | ---: | ---: | ---: | ---: |
| 918049 | Upstream | 3/4 | 3/4 | 3/33 | 3/34 |
| 918049 | Controlled | 2/6 | 5/6 | 2/2 | 5/5 |
| 918049 | Overall | 5/10 | 8/10 | 5/35 | 8/39 |
| 918059 | Upstream | 3/4 | 3/4 | 3/33 | 3/33 |
| 918059 | Controlled | 2/6 | 6/6 | 2/2 | 6/6 |
| 918059 | Overall | 5/10 | 9/10 | 5/35 | 9/39 |

Both seeds improved recall. The candidate met 85% recall only on the second seed. Precision was 20.5% and 23.1%, below 90% on both. Neither the no-loss nor the no-new-unmatched criterion held on the first seed. R1 remains unqualified. No seed substitution, pooling or new evaluation after observing the results.

* Both engines found the two edits in rfc3986 and the pytimeparse sign change. Both selected the webencodings initializer but produced no option for `ascii_lower`. Two example errors were recorded. Their presence alone does not establish the cause.
* All gains came from the controlled projects. The two dockslots interval edits and two wireletters codec edits were recovered on both seeds. The baseline retained both versewrap edits. At slot 33 the candidate withheld `stanzas` despite evidence of two interior empty lines where one was required. The other seed accepted it. Displaying counts does not guarantee a correct decision.
* All unmatched primary claims came from rfc3986. There were ten distinct URIBuilder methods with existing output discrepancies including quoting and line wrapping. Every clean and neutral snapshot produced ten unmatched claims. The edited snapshot produced nine or ten builder claims and one more on the unedited caller `normalize_uri`. Its test actually failed on a mixed-case URL, but this is insufficient to attribute an independent primary edit to the caller. All these claims stay in the denominator. Thirty or 31 unmatched component/snapshot pairs per seed involve just eleven distinct APIs.
* The paired request hashes for rfc3986 match for every snapshot within each seed. On the first seed the candidate also accepted `URIBuilder.extend_query_with` on the edited input. Count this additional unmatched claim, even though the request did not change. The measured precision describes attribution to seeded edits. It cannot establish that every underlying discrepancy is spurious.

## Historical comparison

| Set, seed 918067 | Baseline | Candidate |
| --- | ---: | ---: |
| aislebins | 0/2 | 2/2 |
| urllib3 encoding pair | 2/2 | 2/2 |
| linetidy squash | 1/1 | 1/1 |
| Other previously supported edits | 72/72 | 72/72 |
| Total | 75/77 | 77/77 |

Only the two aislebins findings are paired gains. The baseline did not select the module. The candidate received separate votes for the encoder losing the last element and the membership check accepting the excluded endpoint on independently packed inputs. In urllib3 both the UTF-8 and Latin-1 calls returned the UTF-8 answer even though the standard codecs gave distinct results. In linetidy the observed output had zero interior empty lines, while the declared contract required one. The baseline recovered these three earlier misses in the present run. The results cannot establish a causal improvement in voting for those three APIs.

No unmatched claims or paired losses occurred in the historical panel. All five historical targets and the nine distinct new components accepted by at least one candidate vote had [corroborating interventions](../../tests/scenarios/results/r1_evidence_20261228/causes.json). The same observation appeared on its individual edit and on the jointly edited version. It was absent on the clean and sibling-only versions. Multiple examples of one component count once per vote. An intervention on a later accepted observation does not backfill a missing vote.

## Resources and replay

| Arm | Packets | Votes | Packet s | Client s | Inference s | Tokens | Generated | Gap entries | Explicitly guarded |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| New baseline | 18 | 36 | 156.80 | 105.68 | 8.79 | 48,480 | 2,572 | 24 | 12/40 |
| New candidate | 18 | 36 | 165.69 | 106.05 | 9.16 | 50,270 | 2,582 | 21 | 12/40 |
| Historical baseline | 103 | 103 | 1,182.42 | 265.59 | 24.52 | 139,612 | 6,956 | 43 | 63/130 |
| Historical candidate | 103 | 103 | 1,157.35 | 272.52 | 24.91 | 140,362 | 6,998 | 42 | 63/130 |

Total usage was 378,724 tokens, including 19,108 generated. All 278 replies were valid. There were no unverified extra rows, false demotions or secondary votes. The absence of secondary votes does not establish successful root-cause separation, as the rfc3986 caller illustrates. Inference is part of client time. Packet construction overlapped voting and paused under load. Each packet is counted once. These timings do not establish a speedup. At submission, peak k3s CPU was 52% and memory 13%. No queued requests or preemptions were reported at those checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k evidence` to check the [packets](../../tests/scenarios/results/r1_evidence_20261228/packets.jsonl), [votes](../../tests/scenarios/results/r1_evidence_20261228/votes.jsonl) and [thresholds](../../tests/scenarios/results/r1_evidence_20261228/gates.jsonl).

The separate archive `skills-r1-evidence-21a295a-20261228.zip` has SHA-256 `32e2dac3276a0a08fd6e12305f6a66ec8c573b1e13ae95fcf2389e7ae9f76208`. Run `python3 -I -B verify.py` after extraction. Supplying the absolute baseline and candidate checkout paths as two additional arguments reconstructs each prompt and expands its vote through its pinned implementation. All comparisons passed for both engines, and the standalone checks passed after extraction.
