# Blind R1 review of spreadsheet conversions

The [previous panel](r1-cellrefs.md) missed three controlled edits on public projects. Experimental ballot v6 now catches all three on all four seeds. On three different public projects recall and precision both remain 1/3 per seed. **General qualification failed.** The released ballot is unchanged. These are mutations in isolated copies of real releases and commits. The findings do not describe bugs in upstream releases.

## What the reviewer could see

| Original source | Before | Additional observation | Separate scoring example, original → edited |
| --- | --- | --- | --- |
| [int-to-a1](https://github.com/patgarcia/int-to-a1/blob/0df7efec145e13adfe2de5d13b2573775cf05b3c/int_to_a1.py#L3-L24) | No file selected | The column conversion documents one-based A1 notation and permits an uppercase ASCII alphabet. | Position 57 gives BE → EB |
| [pylightxl 1.61](https://github.com/PydPiper/pylightxl/blob/563e616fa122022d168849a3862cc0e486887dd5/pylightxl/pylightxl.py#L2231-L2253) | Module selected, no executable check paired | Both axes are explicitly one-based. The direct helper returns the right letters before the wrapper constructs the wrong address. | Row 15, column 82 gives CD15 → DC15 |
| [python-a1-notation-converter](https://github.com/LauYewHang/python-a1-notation-converter/blob/2c687c71c812200781609ac8a37dfa711595109b/src/a1_notation_converter/a1_converter.py#L66-L100) | Module selected, no executable check paired | An undocumented conversion has a matching inverse and an observed helper. This is an inference requiring a separate R vote. | Column 64, row 19 gives BL19 → LB19 |

The [probe](../../scripts/lib/contract_probe.py) checks A, B, C, Z and AA, then derives the next two columns from the prefix and the first sequence. It requires two consistent reversals. It measures addresses on the first row using the declared argument order. For the new assembly checks it observes one direct local producer returning AB and AC during the two calls. The wrapper must reproduce the incorrect result under observation. An existing profiler, a broken producer or ambiguous calls leave a gap. Observing the helper narrows attribution but cannot prove that the wrapper used its return value.

A name alone cannot establish the inferred contract. The reverse conversion must decode A1, AA1, AB1 and AC1 to exactly the expected pair of integer fields. The [negative tests](../../tests/unit/test_review_sheet_contracts.py) cover ambiguous inverses, invalid controls, duplicate producers and conditional promises. A PUBLIC vote cannot accept the inferred relation. Other conventions and arbitrary column defects remain outside this narrow probe.

## Registered comparison

[Registration](../../tests/scenarios/results/r1_sheetops_20261230/registration.json) for `skills-r1-blind-sheetops-v1` was published in the user-designated chat at 2026-12-30T10:08:08+05:00 with SHA-256 `2117c10f03cda5bc39ca393cfe09e082e31e5f4baca6477b9928e4a00c3c9b41`. The [plan](../../tests/scenarios/results/r1_sheetops_20261230/plan.json) binds baseline `a272dfc`, candidate `3dc7f0b`, all inputs, budgets, criteria and order. Candidate code was committed before inspecting the new project bodies and constructing the new edits. Selection was purposive. Two public projects exercise column conversion and one checks an adjacent date boundary. The other three are constructed cases including a custom reverse order, a limited domain and a tuple inverse. None of these six projects appeared in earlier scored panels.

Each engine received the same 66 single-root snapshots of 22 projects, covering clean, edited and neutral variants. No parent, remote, reference input, scoring label, patch or preservation record was available to the reviewer. A separate isolated scorer checked the edited behavior and an unaffected call. Credit requires a replayed primary defect in the edited component and its line span. Precision counts distinct primary defect claims per slot across all variants. It is undefined with zero claims. Failures stay in the denominator.

The [132 packets](../../tests/scenarios/results/r1_sheetops_20261230/packets.jsonl) used up to eight modules and a 20-second probe limit. Each matched pair was shuffled with seed 1010017. Common seeds were 1010023 and 1010029. Seeds 1010031 and 1010043 add stability checks for the nine target roots. Seeds repeat a packet, so project counts stay fixed. All [300 votes](../../tests/scenarios/results/r1_sheetops_20261230/votes.jsonl) used isolated Pi 1.12.0 without Ponytail, extensions, sessions or tools. The broker checked the service, model and load before each submission to deepseek-v4.1-flash on vLLM 0.35.0. Temperature was 0.2, top-p 1, thinking off and the completion cap 2,048 tokens per request. No sent request was retried.

## Outcomes

| Panel | Before | After |
| --- | ---: | ---: |
| Each target, endorsed on fault roots | 0/4 | 4/4 |
| Primary claims on clean and neutral target roots | 0/24 | 0/24 |
| Previously detected historical edits per common seed | 14/14 | 14/14 |
| Historical edits per common seed | 14/17 | 17/17 |
| Historical panel including extra stability votes | 28/40 | 40/40 |
| Independent public, hits per common seed | 1/3 | 1/3 |
| Independent public, matched claims per common seed | 1/3 | 1/3 |
| Constructed, hits per common seed | 0/3 | 3/3 |
| All six new projects over two seeds, recall | 2/12 | 8/12 |
| All six new projects over two seeds, precision | 2/6 | 8/12 |

The [registered gates](../../tests/scenarios/results/r1_sheetops_20261230/gates.jsonl) require at least 85% recall and 90% precision. Only the updated historical panel passed. There were no paired losses, additional unmatched claims, false demotions, invalid votes, unverified extras or transport timeouts. [Isolated interventions](../../tests/scenarios/results/r1_sheetops_20261230/causes.json) confirmed all seven credited target and new observations. Each was absent on the clean root and present with the single edit and on the combined root. The latter two trees coincide in these seven projects.

### What remains unresolved

- [A1notation](https://github.com/AntoninaG/A1notation/blob/d1c1ea8069f20e8e26640f9441ed397d040705b3/test.py#L15-L22) has an executable unittest assertion on column 28 in a root-level test.py. Neither version selected main.py. No ballot could recover the edit.
- [pyxlsb 1.0.11](https://github.com/willtrnr/pyxlsb/blob/d3abffee8fa57a9a26e9b1fae7574ee05c3820a1/pyxlsb/__init__.py#L13-L25) has the date conversion in the package initializer. Only workbook.py was selected. The bundled workbook tests contain no direct check of this function. File selection alone would leave the contract unresolved.
- [a1col](https://github.com/JaviLianes8/a1col/blob/8e4a4c11128cf944efd725cd6fad98efc3fc43bb/src/a1col/_columns.py#L68-L110) produced the correct primary and two additional claims per seed in both engines. In an exploratory isolated replay, changing only index_to_column changed AB, XFD, IV and $IV$1 into BA, DFX, VI and $VI$1. Reverting that single line restored all four outputs. The neutral variant also matched the original. The extra claims on index0_to_column and r1c1_to_a1 are propagated symptoms in this experiment. This follow-up did not change scores.

## Cost and uncertainty

| Across 150 submissions per engine | Before | After |
| --- | ---: | ---: |
| Input + output tokens | 105,276 + 7,462 | 110,174 + 7,114 |
| Total tokens | 112,738 | 117,288 |
| Original 66 packet builds, seconds | 825.28 | 879.14 |
| Client time, seconds | 428.82 | 431.05 |
| Inference included in client time, seconds | 32.72 | 31.67 |
| Empty selections | 98 | 80 |
| Gap notes | 104 | 84 |

There were 14,576 completion tokens out of the 614,400 cap. Costs reflect a shared host. The first and last submissions were at 10:12:19 and 11:40:03 UTC+05. The broker logged two pre-send pauses and also waited between slots. At submission, host load1 ranged from 13.39 to 46.82, k3s node CPU from 4% to 51% and memory from 7% to 10%. The service had at most one other running request, no waiting requests and zero recorded preemptions.

Only 28 of 104 control components received explicit agreement per engine, including zero of 24 on targets. Silence cannot certify correctness. Across 110 pairs with identical packet and request hashes, 44 replies differed in bytes. Offline expansion in both engines reproduced every saved decision and agreed on hits across all 110 pairs. Each engine had 18 probe errors on xlwt and XlsxWriter combined. These remain coverage gaps.

## Verification on the updated base

During collection, main advanced through PRs #236 and #237. The integrated base was `fbdc01d` and the integrated candidate was `387fd74`. Rebuilding both sides on all 66 roots reproduced all 132 packets and prompts without resubmitting votes. The strict comparison including diagnostics failed on one of 132 builds. The original candidate logged one `intervention_unavailable` on the edited rfc3986 root. The integrated build and a further isolated run of both candidates omitted this diagnostic. Prompts, packets and both credited components remained identical. The underlying cause is unresolved. The archive preserves the strict comparison and the original and differing records.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` for [the public recount](../../tests/scenarios/test_r1_replay.py). The separate evidence archive `skills-r1-sheetops-3dc7f0b-20261230.zip` has SHA-256 `9206298211e3ad8aaf7778a2e1c5d4792e86e5687f14f82eb74e1a635ca119be`. Extract it and run `python3 -I -B verify.py` from its root. Supply trusted checkouts of the registered versions or of the integrated pair as two additional arguments to regenerate prompts and re-expand all saved replies offline.
