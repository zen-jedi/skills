# R1 blind review of documented inputs

The [previous comparison](r1-callers.md) missed three controlled edits before the vote. This change gives the experimental v6 observer three additional ways to check a single snapshot. It does not change the default ballot. Upstream links identify unmodified releases. All faults were introduced in separate review snapshots.

## What changed

* **Terminal modes.** The [colorama 0.4.6 manual](https://github.com/tartley/colorama/blob/3de9f013df4b470069d03d250224062e8cf15c49/README.rst#L315-L319) names the operation and documents a mode before the command letter. Both engines selected [the module](https://github.com/tartley/colorama/blob/3de9f013df4b470069d03d250224062e8cf15c49/colorama/ansi.py#L18-L22). The candidate matches the action in the manual to the public function, then checks explicit modes 0, 1, 2 and the default. On the edited snapshot the default mode 2 and every explicit mode produced the sequence for 0. The command letter comes from the manual. An unused argument alone provides insufficient evidence.
* **Files passed directly.** The two observed directory tests in [pyflakes 3.4.0](https://github.com/PyCQA/pyflakes/blob/59ec4593efd4c69ce00fdb13c40fcf5f3212ab10/pyflakes/test/test_api.py#L115-L128) passed in both versions. The [generator contract](https://github.com/PyCQA/pyflakes/blob/59ec4593efd4c69ce00fdb13c40fcf5f3212ab10/pyflakes/api.py#L96-L112) and [explicit-file test](https://github.com/PyCQA/pyflakes/blob/59ec4593efd4c69ce00fdb13c40fcf5f3212ab10/pyflakes/test/test_api.py#L212-L219) distinguish files from directories. The candidate uses the documented promise to yield non-directories unchanged. Inside an isolated temporary directory it creates two real files with the same basename. The bare filename passed. The nested file lost its parent component.
* **Inline examples.** The baseline omitted [the formula module in xlrd 2.0.2](https://github.com/python-excel/xlrd/blob/3a19d22014d7b3f3041b7188d21a653c18c709bf/xlrd/formula.py#L2100-L2107). A complete scalar table in a public docstring now contributes to selection. The candidate reproduced the documented 7 to H control. Input 27 returned BA instead of AB. The parser accepts two to eight bounded literal pairs and never executes a documentation expression.

The [counterexamples](../../tests/unit/test_review_documented_inputs.py) cover duplicate inputs, expressions, ambiguous or oversized manuals, symlinks, partial mode changes, failed controls, conditional path promises, wrong output types and extra yields. Scope remains narrow. Other documentation conventions, prompts without a corroborating control and inconsistent sources can remain unresolved.

## Registered comparison

The SHA-256 of the [registration](../../tests/scenarios/results/r1_docinputs_20261229/registration.json) for `skills-r1-blind-docinputs-v1` was published in chat at 2026-12-29T18:44:11+05:00 as `777ad62748d6365b92ec6d4ce98f4bedc3b70c62f47e11a339379e1911cfb20d`. The first submission was at 18:44:35 UTC+05. The [plan](../../tests/scenarios/results/r1_docinputs_20261229/plan.json) binds both revisions, all inputs, scoring, counterexamples and the randomized order.

Baseline `0247c66` and candidate `44c9df9` each received 51 single-commit roots. Each of 17 projects supplied a clean snapshot, an edited snapshot and a neutral statement change. No remote, parent, reference input, patch, edited span or scoring metadata reached the reviewer. The external scorer verified each isolated edit and an unaffected input. The new panel consists of three previously unscored releases and three constructed projects. Eleven historical releases cover the three targets and nine other edits.

Two common seeds (980023 and 980029) cover every snapshot. Two further seeds (980031 and 980043) cover the nine target snapshots. Repeats measure stability and add no independent projects. All 102 packets were built afresh with at most eight modules per snapshot and 20 seconds per isolated probe. The budget allowed 240 serial submissions of 2,048 generated tokens each. Submitted slots were never retried.

Pi 1.12.0 ran inside Bubblewrap with loopback only, without Ponytail, extensions, tools or session history. The broker checked endpoint identity, deepseek-v4.1-flash, vLLM 0.35.0, queue, host and k3s resources before every submission. Sampling temperature was 0.2 with thinking disabled.

A hit requires a replayed primary defect on the edited component within its function span. Each distinct component counts once per vote. Claims on clean and neutral inputs enter the precision denominator. Missing or invalid votes retain their denominators. The repair requires four hits per target with no lost paired hit, unmatched target claim, new unmatched primary claim, false demotion or unverified credit. General qualification requires at least 85% recall and 90% precision on the new panel.

## Independent transfer

Both common seeds produced these counts. The denominators are per seed.

| Stratum | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | ---: | ---: | ---: | ---: |
| Upstream releases | 1/3 | 1/3 | 1/1 | 1/1 |
| Constructed projects | 0/3 | 3/3 | Undefined | 3/3 |
| Combined | 1/6 | 4/6 | 1/1 | 4/4 |

**General qualification fails.** Recall was 66.7% on this small purposive panel. All gains came from the designed examples. There is no observed gain on the three new releases, and the four confirmed cases give limited precision evidence. Keep v6 experimental.

The [packet inventory](../../tests/scenarios/results/r1_docinputs_20261229/packets.jsonl) distinguishes selection failures from ballot decisions.

* Both versions caught a fixed foreground color in [termcolor 3.4.0](https://github.com/termcolor/termcolor/blob/798e7f2b1108e32547ff9f4ee1582e796aee881f/src/termcolor/termcolor.py#L283-L294). Two distinct tests supported the same component.
* Neither version selected the utility module containing [the XlsxWriter 3.3.7 column conversion](https://github.com/jmcnamara/XlsxWriter/blob/c111f6cd1c484381ec1423c9fd7b42fcdccd3204/xlsxwriter/utility.py#L198-L231). The edit reversed letter order. Each fault packet also recorded three probe errors on the selected files. These errors do not establish what the omitted module would have produced.
* Neither selected a file for [pyproject-hooks 1.3.3](https://github.com/pypa/pyproject-hooks/blob/184c9f56a87ede1276a5b33f5024204adb792cd2/src/pyproject_hooks/_impl.py#L118-L136). The edit dropped an intermediate directory when constructing an absolute backend path.

The constructed cases covered a mismatched scalar table, loss of a nested filename prefix and an ignored display mode. No secondary claims arose from a duplicate table key, a conditional path promise or conflicting manual entries.

Across the 36 votes per version on new projects, token use rose from 23,487 to 24,468. Building 18 packets took 314.47 and 292.01 seconds respectively. Client time was 129.63 and 128.48 seconds, including 7.92 and 8.58 seconds of inference. Shared host activity limits timing comparisons.

## Historical targets

| Edited component | Baseline | Candidate | Unmatched target claims on controls |
| --- | ---: | ---: | ---: |
| colorama clear_line | 0/4 | 4/4 | 0 |
| pyflakes iterSourceCode | 0/4 | 4/4 | 0 |
| xlrd colname | 0/4 | 4/4 | 0 |

Each common seed yielded 9/12 historical hits before and 12/12 after. All nine retained edits survived both paired comparisons. Including all additional target votes gives 18/30 before and 30/30 after, with greater weight on the three repaired targets. Neither arm made defect claims in the 24 target control votes. Only the candidate historical panel passed its [gate](../../tests/scenarios/results/r1_docinputs_20261229/gates.jsonl).

## Cost and limitations

The [vote ledger](../../tests/scenarios/results/r1_docinputs_20261229/votes.jsonl) contains 120 matched pairs. There were no unmatched primary claims, false demotions, invalid votes, client timeouts or unverified extras. Every vote without an expanded finding had an empty ballot. Only 28 of 84 control components per arm received explicit agreement. Silence on a control does not establish correctness.

| Measurement | Baseline | Candidate |
| --- | ---: | ---: |
| Votes | 120 | 120 |
| Input + generated tokens | 90,906 + 6,072 | 93,834 + 5,816 |
| Total tokens | 96,978 | 99,650 |
| Three targets including controls, tokens | 22,965 | 24,658 |
| Building 51 packets, seconds | 833.64 | 801.22 |
| Client time, seconds | 297.96 | 294.82 |
| Inference included in client time, seconds | 24.39 | 24.54 |
| Empty ballots | 74 | 60 |
| Gap notes | 76 | 62 |

Total tokens increased by 2.8%. These sums exclude scheduling and load waits. From 18:44:35 to 19:19:24 UTC+05, k3s node CPU ranged from 7% to 43%, memory from 7% to 8%, and host load1 stayed below 48 at submission checks. The model server had at most one other running request, zero waiting requests and zero preemptions at those checks.

Both versions recorded nine probe errors across the three XlsxWriter snapshots and twelve unstable observations across the three jaraco.itertools snapshots. Those gaps remain open. No probe timed out. Among 74 pairs with identical packet and request hashes, 21 differed in reply hash. All 74 agreed on confirmed hits when expanded offline in both engines.

## Independent checks

[Post-vote interventions](../../tests/scenarios/results/r1_docinputs_20261229/causes.json) corroborated all eight endorsed observations across seven components on the target and new panels. Each was absent on the clean snapshot and present with its edit alone and in the combined tree. These seven projects each contain one edit, so the last two states coincide. Two observations in termcolor count as one component. The other nine historical edits were retention checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` for the [offline recount](../../tests/scenarios/test_r1_replay.py). The separately retained archive `skills-r1-docinputs-44c9df9-20261229.zip` has SHA-256 `f0371c338b7019e2e0d8476f353663ef6b4ac7c5dedbfe35bed298475ce31ab1`. Extract it and run `python3 -I -B verify.py` in its root. Supplying trusted baseline and candidate checkout paths as two additional arguments regenerates the prompts and expands every saved answer without model access.
