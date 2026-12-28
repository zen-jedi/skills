# Blind R1 review of record displays, direct assertions and composed results

The [preceding run](r1-evidence.md) exposed two missed components and repeated unmatched claims in rfc3986. Those examples are regression cases. Only the six projects added here test transfer. The change is confined to the opt-in v6 observer and evidence. The default remains v5.

## Which evidence changes a decision

* The [doctest observer](../../scripts/lib/example_probe.py) checks direct method returns against the full literal field inventory and the actual unquoted display. It withholds a formatting discrepancy only when types, values and rendering agree. In one example the supplied identifier ends in 3985 and the expected path ends in 3986. The same snapshot's parameterized test asserts that path for two other arguments. Both controls reproduce their expected field. This conflict stays open. A similar string, missing control or unrelated assertion alone cannot justify exclusion.
* [Pytest](../../profiles/python-public-api/pytest_probe.py) records bounded inputs to failed string equalities. The [isolated intervention](../../scripts/lib/review_intervention.py) tests an ASCII lowercasing hypothesis only for components with their own observed failures. It checks the unchanged result, the joint substitution, necessity of each participating binding, exact coverage and restoration. [Discovery](../../scripts/lib/discovery.py) requires identical results twice. A fully explained mismatch remains an ambiguity in diagnostics. It earns no extra primary finding or automatic vote. The inference is limited to the observed inputs.
* A failed literal string equality in a doctest needs a direct call of the documented function, a matching bound argument and a real string return. The [ballot](../../scripts/lib/review_packet.py) exposes the first differing character and its code point. The Kelvin sign U+212A must survive ASCII-only folding. An exception, a nested comparison or a computed opposite side alone supplies no such evidence.
* For empty lines the [contract probe](../../scripts/lib/contract_probe.py) reports the numerical mismatch and its direction separately from the passing control. The same three line breaks between fixed anchors represent two empty lines. One is required. The [counterexamples](../../tests/unit/test_review_witness.py) include changed field types and values, extra output, defective controls, coincidence, partial repair and unstable interventions.

## Locked comparison

[Plan](../../tests/scenarios/results/r1_witness_20261228/plan.json) and [registration](../../tests/scenarios/results/r1_witness_20261228/registration.json) for `skills-r1-blind-witness-v1` were bound to SHA-256 `f920e5d0debc5fff3bc4852b11d15b41798c5ff64a2df5a8e8cac1d752e3de89`, posted in chat at 2026-12-28T16:38:17+05:00 before inference. Baseline `0edb513` and candidate `0aedc8d` saw the same single-commit snapshots, without a remote, change list, baseline behavior or edit labels. Clean, isolated, joint, neutral and off-path outcomes were checked externally. An accepted primary claim needs the right component and a line in the changed function. Every unmatched primary claim counts again on each snapshot. Individual witnesses are checked after voting.

The selection was by source inspection. Three upstream releases carry four edits, three controlled projects carry six. Each engine built one packet per snapshot, shared by two fresh seeds. The 43 earlier projects have 87 edits and 121 snapshots with one new seed. Repeated ballots measure stability. The reviewer received at most eight modules, eight seconds per probe, fewer than 58,000 prompt characters and at most 2,048 generated tokens per turn. The maximum was 314 sequential calls and 643,072 generated tokens. No retries after submission.

Pi 1.12.0 ran without Ponytail, tools, extensions or prior sessions in a separate bubblewrap namespace. A broker checked the corporate endpoint, model, version, k3s node pressure, host headroom and serving queue before each request. These checks document client isolation and sampled load. They do not attest to isolation of the shared server.

## Independent transfer

| Seed | Group | Recall before | Recall after | Precision before | Precision after |
| --- | --- | ---: | ---: | ---: | ---: |
| 919031 | Upstream | 2/4 | 2/4 | 2/2 | 2/2 |
| 919031 | Controlled | 4/6 | 6/6 | 4/8 | 6/6 |
| 919031 | All | 6/10 | 8/10 | 6/10 | 8/8 |
| 919039 | Upstream | 2/4 | 2/4 | 2/2 | 2/2 |
| 919039 | Controlled | 4/6 | 6/6 | 4/6 | 6/6 |
| 919039 | All | 6/10 | 8/10 | 6/8 | 8/8 |

Both gains came from direct string assertions in labelpress. The baseline also blamed an unchanged record method and the composed caller in pairnames. The candidate removed those claims while retaining both component failures. The two whitespace edits were already detected on both seeds. There is no independent evidence of increased blank-line recall.

Both engines found the two jaraco.classes edits. Neither selected the text-unidecode initializer. Both selected the jaraco.functools initializer but recorded a module origin mismatch and proposed no defect. These two misses stay in both denominators. Each seed met the 90% precision threshold and missed the 85% recall threshold. **General qualification remains open.** The small selected sample does not estimate prevalence or a population-level improvement.

## Historical replay and disagreements

| Measurement | Baseline | Candidate |
| --- | ---: | ---: |
| Candidate coverage of seeded components | 86/87 | 87/87 |
| Voted recall | 86/87 | 85/87 |
| Precision | 86/116 | 85/85 |
| Unmatched primary claims | 30 | 0 |
| Previously supported edits retained | 85/85 | 83/85 |

* **rfc3986** — In the preceding study the two seeds produced 31 and 30 unmatched primary claims. In this new paired run the baseline emitted ten per snapshot. The candidate retained both faulty normalizers and had zero unmatched claims. The clean and neutral snapshots each had 17 display discrepancies and one conflicting example. The joint snapshot had 16 display discrepancies, one conflicting example and two unresolved delegations. Pre-registration diagnostics with each fault alone yielded just the corresponding normalizer. No model vote is inferred from those diagnostics.
* **ascii_lower** — The baseline emitted no defect option. The candidate supplied the literal comparison, which was accepted. The separately replayed mismatch was absent on clean code and present after the single edit. The inequality with a computed right side remained an example error.
* **stanzas** — In the preceding study one seed missed this option. Here both engines offered it and both votes accepted it. The observed output contained two interior empty lines where the contract required one. The comparison reproduced with the stanzas change alone and jointly, and disappeared on clean code and on the unrelated paragraphs edit. This is retention in the paired run.
* **funcy** — The candidate lost both cut_prefix and cut_suffix votes on slots 153–154. The packet and broker request hashes, model and seed matched. The candidate-side reply disputed the displayed slices. The actual slices yield `lex` and `nam`, exactly as observed. An offline diagnostic expanded each original response with both pinned engines. All 139 pairs with identical requests and packets gave the same expansion per answer across engines. The raw replies differed in 32 such pairs and the hit set differed only for funcy. This localizes the loss to the answers in this pair. Its frequency and cause on the server are unknown.

The historical numeric gate passed for the candidate. The stricter retention and paired-loss conditions failed. All ten endorsed target or transfer comparisons passed their [single-change checks](../../tests/scenarios/results/r1_witness_20261228/causes.json). No invalid slot, unverified extra or false demotion was observed. The absence of false demotions does not establish causal accuracy on arbitrary callers. Unresolved delegation is an abstention about ownership.

## Cost and reproduction

| Group | Packets | Calls | Packet seconds | Pi seconds | Inference seconds | Total tokens | Generated | Ballot gaps | Controls |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Transfer baseline | 18 | 36 | 69.44 | 67.55 | 8.25 | 25,570 | 1,640 | 18 | 16/40 |
| Transfer candidate | 18 | 36 | 69.34 | 68.41 | 7.48 | 25,372 | 1,636 | 21 | 16/40 |
| Historical baseline | 121 | 121 | 1,108.56 | 274.52 | 28.80 | 165,685 | 8,477 | 52 | 69/150 |
| Historical candidate | 121 | 121 | 1,147.69 | 267.18 | 28.73 | 161,723 | 8,358 | 55 | 69/150 |

The 314 submissions used 378,350 tokens, including 20,111 generated. Packet preparation overlapped with the voting queue. The times are sums per stage and exclude pauses before dispatch. They support no speedup claim. Sampled k3s CPU was 6–37% and memory was 10–12%. At dispatch there was at most one active request, zero waiting requests and zero preemptions.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k witness` to check the [packets](../../tests/scenarios/results/r1_witness_20261228/packets.jsonl), [votes](../../tests/scenarios/results/r1_witness_20261228/votes.jsonl) and [gates](../../tests/scenarios/results/r1_witness_20261228/gates.jsonl).

The separate archive `skills-r1-witness-0aedc8d-20261228.zip` has SHA-256 `8c6f6b84ec702aaf201512d1738699c995f2667cda2e2a85f168ae7e1756e058`. Run `python3 -I -B verify.py` in the extracted directory. Supply the two trusted checkout paths as additional arguments to replay prompt generation and expansion. The additional cross-expansion diagnostic uses `python3 -B cross.py before` and `python3 -B cross.py after` with those checkouts at `before/` and `after/`. No model calls are needed.
