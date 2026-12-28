# Blind R1 checks for ranges, object identity and returned fields

The [previous panel](r1-precision.md) missed four edits on both seeds. This follow-up treats the three affected projects as development data. The changes apply to the opt-in v6 observer. The default ballot remains v5.

## What constitutes evidence

* **idna** — A range encoder and a membership check can each be wrong while their composition still works. The [contract observer](../../scripts/lib/contract_probe.py) requires one documented half-open interval and a matching integer packing formula. It checks the encoder on the empty input and two disjoint runs. It separately constructs packed intervals from the documentation for the membership check. Each excluded right endpoint is tested with both included edges and exterior neighbors. Evidence inferred from prose remains a relation requiring an explicit vote. Neither suspect function supplies the other's expected behavior.
* **pytz** — The earlier ballot already contained a failed doctest. The [example observer](../../scripts/lib/example_probe.py) now follows a direct call compared with a named object. It checks the identity of the returned object, the observed boolean and the binding in both namespaces. The [ballot](../../scripts/lib/review_packet.py) states the comparison in full. A rebound name or an inconsistent transcript cannot establish this finding. Changes in model votes alone cannot establish why the earlier model abstained.
* **docstring_parser** — The [pytest observer](../../profiles/python-public-api/pytest_probe.py) can now follow an assignment from a direct literal call across preceding field assertions. The failure must refer to the same returned object, test frame and short string field at the call's return and the failed assertion. Static attribute inspection avoids evaluating a property. Changed fields, replacement objects and unsupported test shapes are withheld.

## Preregistered comparison

The chat recorded `skills-r1-blind-observe-v1` at 2026-12-28 10:13:14 UTC+05:00, before inference. The [registration](../../tests/scenarios/results/r1_observe_20261228/registration.json) has SHA-256 `72137663321e4254700a8091ce4a1aa0ad64926e9fd72e05ed1c8ad5444cab1f`. The [plan](../../tests/scenarios/results/r1_observe_20261228/plan.json) fixes engines `e7973c1` and `3042edb`, inputs, scripts, paired order, thresholds and accounting rules.

Each review received a single root snapshot without diff, prior commit, remote or expected answer. The independent scorer checked original, individual, joint and neutral edits, including off-path controls. It matched replayed primary findings to both a component and a line in its edited span. Precision includes unmatched primary claims on every snapshot. Invalid votes keep their denominators. A later successful reproduction cannot turn a missed vote into a hit.

Each engine prepared a new packet per snapshot with two isolated observations, at most eight modules and eight seconds per replay. The historical panel has 31 projects, 85 snapshots, 67 edits and one seed (917123). The transfer panel has six previously unused projects, 18 snapshots and ten edits. The two transfer seeds (917111 and 917117) share packets within each engine. They measure voting stability on the same edits. Paired order was shuffled before collection. The new projects were selected by source inspection. They are independent of the development cases but do not constitute a random sample.

Pi 1.12.0 ran inside a network-isolated Bubblewrap client without Ponytail, tools, extensions or session history. A broker checked the corporate endpoint, `deepseek-v4.1-flash`, queue and k3s load before each submission. The limit was 242 sequential votes with 2,048 output tokens each and no retries after sending. The client measurements do not attest to server isolation.

## Transfer to previously unused projects

| New panel, each seed | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | ---: | ---: | ---: | ---: |
| Three original releases | 4/4 | 4/4 | 4/4 | 4/4 |
| Three controlled projects | 2/6 | 4/6 | 2/2 | 4/4 |
| Overall | 6/10 | 8/10 | 6/6 | 8/8 |

Each seed gave the same results. Both engines identified the two edits in funcy (2.0), one in python-json-pointer (v3.0.0) and one in jaconv (v0.4.1). There was no measured gain on those releases. Both retained the two stampset findings. The improvement came from the two returned-field assertions in routeforms, including one after a successful channel assertion. A deliberately changed field in a passing test produced no primary claim.

The two remaining misses were `coalesce` and `assigned` in aislebins. Both versions selected zero files on the edited snapshot and supplied the same empty ballot. The module's prose alone did not trigger discovery. Neither interval check reached the voter. This is a file selection gap on a controlled case. There were no unmatched claims, invalid replies or paired losses on the transfer panel. Each seed met the improvement and 90% precision criteria. Recall was 80%, below the registered 85%. This study does not qualify R1 for general use.

## Historical replay and retention

| Measure, seed 917123 | Baseline | Candidate |
| --- | ---: | ---: |
| idna encoder and membership | 0/2 | 2/2 |
| pytz object identity | 0/1 | 1/1 |
| docstring_parser returned field | 0/1 | 1/1 |
| Other previously supported edits | 61/63 | 60/63 |
| All historical edits | 61/67 | 64/67 |
| Unmatched primary claims | 0 | 0 |

The idna encoder omitted the last integer of each run. Its consumer accepted the excluded right endpoint of independently packed ranges. The doctest `FixedOffset(0) is UTC` returned false instead of true. The parser returned `'short description'` where its test required `'Short description'`. All four were missed again by the baseline.

The standard aggregate historical thresholds passed on both engines. The stricter preregistered retention and no-loss conditions failed. The candidate retained 60 of the 61 previous findings that the concurrent baseline reproduced. Two further historical edits were missed by both.

* Slots 105 and 106 used the same packet, seed and exact request for linetidy. The candidate vote abstained on `squash`. The baseline vote accepted it. Both saw zero interior blank lines instead of the required one. The request SHA-256 is `cf49a2c35d9029ea97019e02434b8312198aae9198daef019ebafbee64723abb`. Count the lost vote. The unchanged input offers no evidence of an observer regression in this pair.
* Slots 227 and 228 used the same request for urllib3. Both votes withheld the inferred encoding contracts for `to_bytes` and `to_str` because the displayed documentation did not explicitly establish them. Both other edited APIs in that project were retained. No withheld observation was promoted retrospectively.

## Cost and verification

| Arm | Packets | Votes | Packet s | Client s | Inference s | Tokens | Generated | Gap entries | Explicitly guarded |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| New baseline | 18 | 36 | 144.85 | 88.50 | 7.85 | 43,584 | 2,158 | 12 | 24/40 |
| New candidate | 18 | 36 | 144.13 | 90.06 | 7.58 | 44,188 | 2,142 | 10 | 24/40 |
| Historical baseline | 85 | 85 | 636.56 | 135.16 | 20.04 | 116,898 | 6,166 | 39 | 51/110 |
| Historical candidate | 85 | 85 | 676.37 | 136.33 | 19.96 | 117,668 | 6,035 | 41 | 51/110 |

Each packet is counted once. Inference is included in client time. Generation overlapped voting, varied with host load and paused under load. Timings cannot establish a speedup. Total usage was 322,338 tokens including 16,501 generated. All 242 replies were valid. No unverified extras, secondary votes or false demotions were counted. Peak k3s readings at submission were 42% CPU and 12% memory. There were no queued requests or preemptions at those checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k observe` to check the [packets](../../tests/scenarios/results/r1_observe_20261228/packets.jsonl), [votes](../../tests/scenarios/results/r1_observe_20261228/votes.jsonl) and [scores](../../tests/scenarios/results/r1_observe_20261228/gates.jsonl).

The [single-edit reproductions](../../tests/scenarios/results/r1_observe_20261228/causes.json) corroborated the four targets and the eight distinct transfer hits. Every endorsed discrepancy appeared on its own edit and on the joint snapshot, never on the clean or sibling-only versions. Three observations of the same pointer resolution defect count as one component.

The offline archive `skills-r1-observe-3042edb-20261228.zip` has SHA-256 `8b64d1247fe33e9d8c97236b9a352ec0626c841e00d6a8226db70ce0bc1c78d0`. After extraction, run `python3 -I -B verify.py`. Optionally supply the two absolute checkout paths in baseline and candidate order to reconstruct prompts and expand votes. Both pinned engines matched all recorded expansions. The standalone verifier passed again after extraction.
