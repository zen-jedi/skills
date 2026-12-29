# R1 blind review of literal test loops and nested paths

The [previous panel](r1-docinputs.md) missed two edited functions before voting. This change affects the experimental v6 observer only. The linked releases identify the unmodified sources. The faults were introduced in separate snapshots for this comparison.

## Why the two functions were missed

* **XlsxWriter 3.3.7.** The [test](https://github.com/jmcnamara/XlsxWriter/blob/c111f6cd1c484381ec1423c9fd7b42fcdccd3204/xlsxwriter/test/utility/test_xl_col_to_name.py#L22-L49) has a different filename from [the module](https://github.com/jmcnamara/XlsxWriter/blob/c111f6cd1c484381ec1423c9fd7b42fcdccd3204/xlsxwriter/utility.py#L198-L231). It calls the function in a loop and passes the result to a later assertion. The baseline omitted the module. The candidate follows the call edge from a literal integer-to-text table. At runtime it verifies the function, caller frame, current input, unchanged result object, expected value and actual failing `TestCase.assertEqual` frame. The table's input 254 required `IU`. The edited function returned `UI` twice. The scorer used a different input, 54.
* **pyproject-hooks 1.3.3.** The baseline selected no module. The [function's contract](https://github.com/pypa/pyproject-hooks/blob/184c9f56a87ede1276a5b33f5024204adb792cd2/src/pyproject_hooks/_impl.py#L118-L136) requires an absolute version of the requested relative path under the source tree. In a fresh temporary directory, the candidate creates three existing directories with the same last component. The shallow control resolved correctly. Both `left/leaf` and `right/leaf` resolved to `root/leaf` in the edited version. A single mismatch, an invalid output or a failed control leaves a gap. Paths shown here use a symbolic root for stable replay.

The [regression cases](../../tests/unit/test_review_table_paths.py) cover both argument orders, transformed values, an unrelated failing helper, duplicate or computed rows, a failed shallow control, a single collision and conditional documentation. The observer handles bounded two-column tables with 2–32 unique integer inputs and string outputs. Nested path checks require a narrow two-argument signature and an explicit promise. These limits can miss other valid contracts.

## Registered comparison

The [registration](../../tests/scenarios/results/r1_pathcols_20261229/registration.json) for `skills-r1-blind-pathcols-v1` was published in chat at 2026-12-29T20:42:36+05:00 with SHA-256 `b1948f630456b44423d2c9d42de875c4c065344674915861a6db4dc99dcf92e9`. The [plan](../../tests/scenarios/results/r1_pathcols_20261229/plan.json) binds baseline `9d0127e`, candidate `cd34e7f`, inputs, counterexamples, order, budgets and scoring.

Each engine received the same 48 single-commit snapshots across 16 projects. Every project supplied a clean root, an edited root and a neutral statement change. Each review saw only its snapshot without a remote, parent, patch, reference, labels or scorer inputs. A separate isolated scorer checked that each edit changed its intended output and preserved an unaffected case. An endorsed primary defect counted once per edited component and vote only if replayed within the function's span. Precision counts all primary claims across all roots, including controls.

The [96 fresh packets](../../tests/scenarios/results/r1_pathcols_20261229/packets.jsonl) allowed eight modules and 20 seconds per isolated probe each. The randomized pairs shared seeds 990023 and 990029. All six target roots also received seeds 990031 and 990043. These are repeated judgments on the same packets. The independent sample consists of six new projects selected deliberately, including three constructed to exercise the observers. Only the three previously unscored public releases measure transfer to unfamiliar upstream code.

Pi 1.12.0 ran in a fresh network-isolated namespace with no Ponytail, extensions, sessions or tools. A broker checked the approved corporate-ai-vllm endpoint, model and capacity for each serial submission. DeepSeek `deepseek-v4.1-flash` on vLLM 0.35.0 used temperature 0.2, top-p 1, no thinking and a 2,048-token completion cap. The budget allowed 216 submissions, at most 442,368 generated tokens and no retries after send.

## Independent results

Both common seeds gave the same component counts.

| Per seed | Recall before | Recall after | Precision before | Precision after |
| --- | ---: | ---: | ---: | ---: |
| Public releases | 2/3 | 2/3 | 2/2 | 2/2 |
| Constructed projects | 1/3 | 3/3 | 1/1 | 3/3 |
| Combined | 3/6 | 5/6 | 3/3 | 5/5 |

**General qualification fails.** Candidate recall was 83.3%, below the registered 85% minimum. Observed precision passed 90% on a small denominator. The two gains came from constructed projects. Keep v6 experimental.

* Both engines caught the loss of leading whitespace handling in [iniconfig 2.3.1](https://github.com/pytest-dev/iniconfig/blob/316fbfaf2752d89326e1e75b45cd070f5b5ace9a/src/iniconfig/_parse.py#L158-L160). Two failing examples counted as one component. Both detected loss of the parent expression in [jmespath.py 1.1.0](https://github.com/jmespath/jmespath.py/blob/6ff419a8b171d055a9bfc6904605bceb8b7a80ef/jmespath/__init__.py#L11-L12).
* Both missed the reversed column letters in [xlwt 1.3.0](https://github.com/python-excel/xlwt/blob/98ab3e962ef31c04bba684c82888354eafb243a5/xlwt/Utils.py#L64-L86). Neither selected the utility module. Each selected three examples with probe errors. The new loop check needs a linked test and cannot infer a spreadsheet convention from the function alone.
* Both found the doctest mismatch in leafmark. Only the candidate caught the literal loop mismatch in ranktiles and nested directory loss in branchroute. No extra primary claims arose from the counterexamples.

## Historical results

| Target | Before | After | Primary defect claims on controls, before and after |
| --- | ---: | ---: | ---: |
| XlsxWriter, xl_col_to_name | 0/4 | 4/4 | 0/16 |
| pyproject-hooks, norm_and_check | 0/4 | 4/4 | 0/16 |

For each common seed, the historical score improved from 9/11 to 11/11. All nine retained edits survived both paired comparisons. Including the extra target votes weights those two functions more heavily and yields 18/26 before and 26/26 after. Only the candidate historical panel passed its [gate](../../tests/scenarios/results/r1_pathcols_20261229/gates.jsonl).

## Cost and uncertainty

| All 108 votes per engine | Before | After |
| --- | ---: | ---: |
| Prompt + completion tokens | 74,138 + 4,860 | 78,158 + 4,713 |
| Total tokens | 78,998 | 82,871 |
| Two targets including controls, tokens | 13,471 | 16,566 |
| Building 48 packets, seconds | 417.77 | 434.72 |
| Client time, seconds | 202.78 | 205.07 |
| Inference included in client time, seconds | 19.71 | 19.50 |
| Empty ballots | 62 | 50 |
| Gap notes | 62 | 50 |

Total token use rose by 4.9%. On the **new projects alone**, 36 votes per arm used 23,754 and 24,515 tokens. Building 18 packets took 122.35 and 138.04 seconds. Client time was 79.03 and 78.09 seconds including 6.50 and 6.27 seconds of inference. Timing excludes scheduling and load waits. Packet builds overlapped with voting on a shared host. The first submission was at 20:42:54 and the last at 21:03:45 UTC+05. Submission checks recorded k3s CPU at 10–53%, memory at 8–13%, load1 below 48 and zero other active requests, waiting requests and preemptions.

The [vote ledger](../../tests/scenarios/results/r1_pathcols_20261229/votes.jsonl) contains 108 matched pairs with no lost confirmed hits, unmatched primary claims, false demotions, invalid answers, client timeouts or unverified extras. Explicit agreement covered only 28/76 control components per arm, including 0/16 for the two targets. Empty ballots do not demonstrate correctness. Of 72 pairs with matching request and packet hashes, 15 differed in reply hash. Offline expansion in both engines agreed on confirmed hits in all 72 pairs.

Each version recorded nine probe errors on XlsxWriter and nine on xlwt across their three snapshots. Both had incomplete boundary sampling on the edited pyflakes snapshot. These gaps remain unresolved. Neither version recorded a probe timeout or isolation failure.

## Independent checks

[Post-vote interventions](../../tests/scenarios/results/r1_pathcols_20261229/causes.json) confirmed all eight endorsed observations across seven components on the target and new panels. Each was absent on the clean snapshot and present with its edit alone and in the combined tree. Each project here contains one edit, so the last two states coincide. Two iniconfig assertions support the same component. The remaining nine historical edits were retention checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` to [recount the public evidence](../../tests/scenarios/test_r1_replay.py). The separate evidence archive `skills-r1-pathcols-cd34e7f-20261229.zip` has SHA-256 `62315e089e0ca116d0879c27a5bcd6bbb2ebcf8d8b829c92a0a8f74a7c02d96d`. Extract it and run `python3 -I -B verify.py` in its root. Two additional arguments pointing to trusted checkouts of the pinned baseline and candidate also regenerate the prompts and expand every saved answer offline.
