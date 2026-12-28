# Blind R1 package exports and singleton returns

## What the reviewer sees

In the opt-in v6 ballot, an explicit same-name import at module scope in a package initializer can connect a public assertion to its implementation. Discovery follows at most eight such edges. Each transition must remain within the same regular Python package. It leaves the original static graph intact and uses the resolved module only for pairing. Star imports, renamed exports, conflicting bindings and unresolved destinations do not qualify. A runtime trace must still reach the public function, two isolated observations must match and the voter must accept the finding.

For a direct doctest call with a literal one-element list or tuple, the observer can distinguish the scalar from the container in either direction. It checks the owner, direct return, exact built-in types and values and the complete expected and observed displays. It emits a typed comparison only when the two results differ in precisely that way. A voter can still withhold the finding. The [regression tests](../../tests/unit/test_review_export.py) cover rebound APIs, ambiguous imports, proxies, noisy output, bool versus int, unchanged containers and abstention. The released v5 profile stays unchanged.

## Registered design

[Plan](../../tests/scenarios/results/r1_export_20261229/plan.json) and [registration](../../tests/scenarios/results/r1_export_20261229/registration.json) for `skills-r1-blind-export-v1` have registration SHA-256 `f52570c43b985f2abcbfbc6097ee576db9ab6931102dd198a301879966b68424`. Published in chat at 2026-12-29T00:16:53+05:00 before the first request at 00:17:15 local time. Baseline `272dedc` and candidate `dd33f8e` reviewed identical one-commit snapshots without remotes, a parent, previous behavior, patches or scoring labels. The independent scorer checked clean, single-edit, joint and neutral results with off-path calls. A hit requires a replayed primary defect within the edited function. All unmatched primary components count against precision, including those on clean and neutral snapshots. Missing or invalid replies receive no credit.

Each new project was chosen by source inspection before making transfer packets. Each has one injected edit. The three pinned releases and three constructed projects are separate strata. Historical cases include both misses from the [previous transfer panel](r1-origin.md) and eight other edits in six projects. Each engine produced one fresh packet per snapshot and used two common seeds. Only the two historical fault packets received six further matched votes per engine. These votes measure repeatability on a fixed packet. They add no independent projects.

## Independent transfer

| Seeds 930037 and 930041, each | Recall before | Recall after | Precision before | Precision after |
| --- | ---: | ---: | ---: | ---: |
| Releases | 1/3 | 1/3 | 1/7 | 1/7 |
| Constructed | 2/3 | 3/3 | 2/2 | 3/3 |
| Combined | 3/6 | 4/6 | 3/9 | 4/10 |

Both seeds yielded the same counts. Only the constructed facade in archsigns added a hit. Both versions found the edit in python-case-converter and both directions of the singleton change in jettylabels and grainpack. **Neither version meets the 85% recall and 90% precision thresholds on transfer.** The selected panel cannot establish general qualification.

* In tomli-w, the new link selected [the writer implementation](https://github.com/hukkin/tomli-w/blob/a8f80172ba16fe694e37f6e07e6352ecee384c58/src/tomli_w/_writer.py). Paired tests were unavailable. A separate isolated collection check of [the style tests](https://github.com/hukkin/tomli-w/blob/a8f80172ba16fe694e37f6e07e6352ecee384c58/tests/test_style.py) failed at its first line because the distribution interpreter lacks `tomli`. The miss stays in the denominator.
* The emoji initializer uses star imports. Neither version reached the edited `emoji_count` assertion. Both attributed defects to `demojize` and `emojize` on all three snapshots. The examples include a missing prefix, a Unicode presentation selector and trailing prose. These mismatches predate the edit. They cost six unmatched primary claims per seed per engine, covering two distinct components. This score measures attribution to the intervention, without deciding whether upstream should fix its documentation.

## What failed in the first candidate

[The upstream test](https://github.com/nficano/humps/blob/dc56af8dff5c1f3a6421f2d8ed55940df820ec58/tests/test_humps.py) line 7 reached [the camelize implementation](https://github.com/nficano/humps/blob/dc56af8dff5c1f3a6421f2d8ed55940df820ec58/humps/main.py) and twice returned `jackinthebox` instead of `jackInTheBox`. The old packet had no test for this owner. For `maybe_single(['a'])`, the recorded return was the list `['a']` while the executable example required the string `'a'`. The baseline sometimes inferred an exception for lists. The new ballot names the direct return and both types.

On the eight matched votes, humps went from 0/8 to 8/8, and maybe_single from 2/8 to 8/8. Discordant pairs for the latter dropped from 12/28 to 0/28. The other eight historical edits retained all sixteen hits across the two common seeds. However, a neighboring `self_product` example abbreviates a list of pairs with `...`. Its full expansion was offered as a defect on every snapshot. On the edited snapshot the baseline endorsed it once and the candidate eight times. Historical precision fell from 18/19 to 32/40. This candidate failed the precision gate. No controls gained a primary claim.

The [original votes](../../tests/scenarios/results/r1_export_20261229/votes.jsonl) retain the adverse result. Among 60 pairs with byte-identical packets and request hashes, seven reply hashes differed, with no change in confirmed hits. Matching seeds do not guarantee identical text.

## Corrective comparison

The corrective observer records an evidence gap when an interior, unquoted ellipsis separates matching literal ends of the same list or tuple type. It requires the visible syntax and types to agree, a nonempty middle and no explicit prohibition of ellipsis matching. It does not infer either success or failure from the abbreviated example. A real mismatch in the displayed ends remains eligible. This rule was motivated by the earlier result and evaluated separately.

[Second plan](../../tests/scenarios/results/r1_export_v2_20261229/plan.json) and [registration](../../tests/scenarios/results/r1_export_v2_20261229/registration.json) for `skills-r1-blind-export-v2` were published under SHA-256 `2e2f5af4506abff3cb482648555ae4c8a88bbc82a766e2f0e8719a63e78b051b` at 2026-12-29T00:45:21+05:00, before the first request at 00:45:32 local time. The original baseline and corrective engine `b7322a6` received 72 new paired requests on the two historical targets and two fresh constructed examples. Shoregrid pairs a singleton tuple with an unrelated abbreviated list. Plumcodes exports an implementation alongside a same-name decoy. The seeds differ from the first experiment.

| Corrective comparison | Original main | Final candidate |
| --- | ---: | ---: |
| humps accepted | 0/8 | 8/8 |
| maybe_single accepted | 3/8 | 8/8 |
| Discordant maybe_single pairs | 15/28 | 0/28 |
| Unmatched claims on all snapshots | 0 | 0 |
| New constructed edits on each common seed | 1/2 | 2/2 |

All three final snapshots for jaraco.itertools and shoregrid record the abbreviated example as a gap. Only the singleton defect remains on each fault ballot. No hit was lost. These are eight votes on one fault packet per target, so they demonstrate repeatability under the recorded conditions. They cannot guarantee deterministic behavior. The two baseline results for maybe_single differ across the two sets of seeds.

The corrective engine independently rebuilt the 18 transfer packets from the first experiment in 170.99 seconds. All 18 were byte-identical, including prompts. The [hashes](../../tests/scenarios/results/r1_export_v2_20261229/transfer.json) connect these outputs to the first experiment. No extra votes were counted. The six other historical projects were measured only in the first experiment.

## Package boundary after the comparison

The first CI run caught an extra budget entry for an initializer importing from an unrelated top-level module. The merge candidate restricts traversal to descendants of the outermost regular package, so imports from siblings outside it cannot consume review slots. The original [budget test](../../tests/unit/test_paired_plain_modules.py) is unchanged. The live results above refer to the pinned experiment commits. The boundary correction is a subsequent change.

## Cost and checks

| Experiment and engine | Requests | Prompt tokens | Completion tokens | Packet seconds | Pi seconds | Inference seconds | Reported gaps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| First baseline | 96 | 100032 | 6562 | 348.97 | 242.73 | 22.26 | 46 |
| First candidate | 96 | 109494 | 6646 | 374.33 | 249.93 | 22.06 | 31 |
| Corrective baseline | 36 | 44384 | 4127 | 39.64 | 85.04 | 13.25 | 43 |
| Final candidate | 36 | 49294 | 3070 | 50.61 | 81.25 | 8.74 | 16 |

Pi times include inference. Packet generation and serial voting overlapped. Sums exclude scheduling delays between requests. Host load varied considerably, so these timings do not establish a speedup. A diagnostic probe before registration exceeded eight seconds under load. Both registered comparisons allowed 20 seconds per probe and eight modules per snapshot. All 264 replies were valid, with no retries, timeouts, unverified extras or false demotions. Gaps are individual explanations or abstentions, including packets without candidates. No price per token was assumed.

Pi 1.12.0 ran in a network-isolated Bubblewrap client without Ponytail, sessions, extensions or tools. A broker verified the approved service, vLLM 0.35.0, the sole served ID `deepseek-v4.1-flash`, load and queue before sending each request. Node CPU at submission ranged from 5% to 39%, memory from 11% to 12%, with no queued requests or preemptions. This verifies client isolation and the reported service identity. Server hardware isolation and model weights were not attested.

The [offline scenario tests](../../tests/scenarios/test_r1_replay.py) reconstruct the counts from registered cells, printed ballot IDs and votes. Separate post-vote checks confirmed the accepted target and transfer observations disappeared on clean input and returned with only the changed line. See the [first witnesses](../../tests/scenarios/results/r1_export_20261229/causes.json) and [corrective witnesses](../../tests/scenarios/results/r1_export_v2_20261229/causes.json).

The local evidence archives contain raw packets, replies, verification scripts and manifests. After extraction, run `python3 -I -B verify.py` offline. Passing the two corresponding pinned checkouts also regenerates prompts and expands the responses.

| Local archive | SHA-256 |
| --- | --- |
| `skills-r1-export-dd33f8e-20261229.zip` | `b84c065f3baafd85f61af8f3b85398453ac050cefc851339f824aedb8eb20269` |
| `skills-r1-export-v2-b7322a6-20261229.zip` | `7b16213a3c45723d2f14879884fcbeafb5d5afcb17866f97a7a8c0dcf458f647` |
