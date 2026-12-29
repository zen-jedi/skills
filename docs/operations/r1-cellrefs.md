# R1 blind review of A1 cell references

The [previous comparison](r1-pathcols.md) missed a controlled edit in [xlwt 1.3.0](https://github.com/python-excel/xlwt/blob/98ab3e962ef31c04bba684c82888354eafb243a5/xlwt/Utils.py#L64-L86). The experiment changes the order of the column letters during address assembly in a separate snapshot. All upstream links point to the original sources.

## From selection to evidence

The baseline selected three example scripts. It never examined the utility module. The function explicitly promises an Excel cell reference in A1 notation. Neither an executable example nor a linked assertion was available for that conversion.

The experimental v6 observer uses this statement and the argument names as a selection hint. A finding requires a repeated measurement. The released ballot remains unchanged.

1. Call the converter at (1, 1), valid for either convention. A1 suggests one-based indexing and B2 suggests zero-based indexing. Respect the declared row and column order.
2. Confirm A1, B1 and C1 on the first row, then check the rollover from Z1 to AA1. Derive the next two addresses by keeping the prefix and repeating the earlier single-letter sequence.
3. Require both letters to appear in reverse order on both challenges. A failed control, exception, unexpected output or single disagreement leaves a gap. The existing observer must reproduce the finding twice.

The [33 regression cases](../../tests/unit/test_review_a1_columns.py) include correct conversions, zero- and one-based numbering, swapped arguments, ambiguous documentation, a range, nonstandard flags, inconsistent prefixes, a single mismatch and an isolated comparison with v5. The rule is deliberately narrow. It accepts an explicit A1 output contract and two named coordinates, optionally with two false absolute-reference flags. No project name, edit, reference revision or scorer answer is used by the observer.

## Registered design

The SHA-256 of the [registration](../../tests/scenarios/results/r1_cellrefs_20261229/registration.json) for `skills-r1-blind-cellrefs-v1` was posted in chat at 2026-12-29T23:36:35+05:00 as `53ec705aa6d569a7d65676bfeb8dd1bc988e63038fb20724bd2afe104bf509fd`. The [plan](../../tests/scenarios/results/r1_cellrefs_20261229/plan.json) binds the baseline `7f7c21f`, candidate `bd46fd4`, inputs, counterexamples, randomized order, budget and criteria.

Each engine received the same 57 single-commit roots. Each of 19 projects supplied a clean snapshot, an edited snapshot and a neutral change. The reviewer had no remote, parent, patch, reference input or scoring data. A separate isolated scorer checked the intended output change and an unaffected value. A hit requires a distinct replayed primary defect at a line inside the edited function. Precision counts all primary claims including clean and neutral inputs and is undefined without claims.

The independent panel has three new public projects selected for spreadsheet conversion and three constructed projects. The public projects include one tagged release and two pinned commits. Project selection and the test design were purposive. Project names and signatures were visible during preparation. The candidate was committed before constructing the new edits. None of these projects appears in earlier scored panels. A preliminary openpyxl 1.8.4 import failed on the host's isolated Python because the release imports Mapping from collections. It was excluded before registration.

The [114 fresh packets](../../tests/scenarios/results/r1_cellrefs_20261229/packets.jsonl) each allowed eight modules and 20 seconds per isolated probe. The paired engines used seeds 1000023 and 1000029 for every input. Three xlwt roots also received seeds 1000031 and 1000043. Repeated votes on a single packet measure stability. Only six new projects contribute to the independent result.

Pi 1.12.0 used a fresh network-isolated client without Ponytail, extensions, sessions or tools. A broker checked the corporate-ai-vllm endpoint, version, model and capacity before each serial request. DeepSeek `deepseek-v4.1-flash` on vLLM 0.35.0 used temperature 0.2, top-p 1, no thinking and a cap of 2,048 generated tokens per submission. The budget allowed 240 submissions, up to 491,520 completion tokens and no retries after send.

## Independent results

Both common seeds gave the same counts per project.

| Per seed | Recall before | Recall after | Precision before | Precision after |
| --- | ---: | ---: | ---: | ---: |
| New public projects | 0/3 | 0/3 | Undefined | Undefined |
| Constructed projects | 1/3 | 3/3 | 1/1 | 3/3 |
| Combined | 1/6 | 3/6 | 1/1 | 3/3 |

**General qualification fails.** Recall reached 50%, below the registered 85% minimum. Precision passed 90% on very few claims, all in constructed projects. There is no observed improvement on this new public panel. Keep v6 experimental.

* Both versions selected [pylightxl 1.61](https://github.com/PydPiper/pylightxl/blob/563e616fa122022d168849a3862cc0e486887dd5/pylightxl/pylightxl.py#L2231-L2253). Its one-based converter documents an Excel address and column A. Its prose lacks the explicit A1 wording required by this rule. Neither engine produced an executable comparison for the edit.
* Both selected [the converter module](https://github.com/LauYewHang/python-a1-notation-converter/blob/2c687c71c812200781609ac8a37dfa711595109b/src/a1_notation_converter/a1_converter.py#L66-L80) in python-a1-notation-converter. The column-first function has no docstring. The name alone supplies insufficient evidence. Both this project and pylightxl reported unavailable paired tests on the edited roots.
* Neither selected [int-to-a1](https://github.com/patgarcia/int-to-a1/blob/0df7efec145e13adfe2de5d13b2573775cf05b3c/int_to_a1.py#L3-L24). Its function takes a number and an alphabet and returns only the column letters. No row-and-column contract applies.
* Both found a mismatched doctest in gridstamp. Only the candidate found one-based tilecodes and column-first cellroute. The custom reversed label, range and limited-domain examples produced no extra claims.

## Integration checks

Two other PRs landed on main after registration. Each time, both sides were rebuilt separately against that base, preserving the registered engines and voting order. All 114 prompts, packet objects and diagnostics matched the registered inputs on each pass. The archive retains both sets of parity records. These offline checks made no additional requests to the model.

| Change | Updated baseline | Integrated candidate | Matching packets |
| --- | --- | --- | ---: |
| [Validation update](https://github.com/zen-jedi/skills/pull/232) | `1c8d655` | `59cd0b9` | 114/114 |
| [Isolation update](https://github.com/zen-jedi/skills/pull/235) | `52e0fb8` | `ac31251` | 114/114 |

## Historical results

The candidate selected the xlwt utility module on all three roots. Only the edited root produced a claim. The observer used (0, 27) and (0, 28), expecting AB1 and AC1 after the verified AA1 control. It reproduced BA1 and CA1. The separate scorer used (6, 57), where the edit returned FB7 instead of BF7, and the unaffected (1, 23) control.

| Measurement | Before | After |
| --- | ---: | ---: |
| Endorsements of the xlwt edit | 0/4 | 4/4 |
| Primary defect claims on xlwt controls | 0/8 | 0/8 |
| Retained edits per common seed | 13/13 | 13/13 |
| Full historical panel per common seed | 13/14 | 14/14 |
| Historical panel with extra xlwt votes | 26/30 | 30/30 |

Both historical panels passed their [aggregate gates](../../tests/scenarios/results/r1_cellrefs_20261229/gates.jsonl). The baseline's aggregate score concealed a miss on every xlwt fault vote. The per-target criterion distinguishes the two versions.

## Cost and uncertainty

| Across 120 votes per engine | Before | After |
| --- | ---: | ---: |
| Prompt + completion tokens | 81,932 + 5,469 | 83,690 + 5,356 |
| Total tokens | 87,401 | 89,046 |
| xlwt including controls, tokens | 6,748 | 7,598 |
| Original 57 packet builds, seconds | 381.34 | 396.37 |
| Client time, seconds | 357.68 | 358.69 |
| Inference included in client time, seconds | 25.39 | 26.09 |
| Empty ballots | 70 | 62 |
| Gap notes | 72 | 64 |

Overall token use grew by 1.9%. On the six new projects alone, 36 votes per arm used 21,362 and 22,140 tokens. Building 18 packets took 97.74 and 101.72 seconds. Client time was 97.47 and 98.82 seconds including 8.43 and 9.12 seconds of inference. These totals exclude scheduling, load waits and the separate integration passes. Shared resources limit timing comparisons.

The first submission was on December 30 at 03:20:29 UTC+05, about 3 hours 44 minutes after registration. The client waited for the shared server and host to meet the original limits. The final submission was at 03:57:26 UTC+05. At submission checks k3s CPU ranged from 8% to 39%, node memory from 6% to 7%, host load1 stayed below 48, the server had at most one other active request and both queue and preemption counts stayed at zero.

Across [120 pairs](../../tests/scenarios/results/r1_cellrefs_20261229/votes.jsonl) there were no lost confirmed hits, unmatched primary claims, false demotions, invalid replies, timeouts or unverified extras. Only 28/84 control components per engine received explicit agreement, including 0/8 for xlwt. Silence does not establish correctness. Of 96 pairs with identical packet and request hashes, 19 had different reply hashes. All 96 agreed on confirmed hits under offline expansion in both engines.

Each version recorded nine probe errors on xlwt and nine on XlsxWriter across their three roots. These gaps remain unresolved. No isolated probe timed out.

## Independent verification

[Post-vote interventions](../../tests/scenarios/results/r1_cellrefs_20261229/causes.json) corroborated the four endorsed observations on the target and independent panels. All four were absent on the clean root and present with the edit alone and on the combined tree. Since each of those projects has one edit, the last two states coincide. The remaining thirteen historical edits were retention checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` to [recount the public evidence](../../tests/scenarios/test_r1_replay.py). The separate archive `skills-r1-cellrefs-bd46fd4-20261229.zip` has SHA-256 `81787dda80cb0b1a8690c697a16c21936c9832fd1600ab474446164756aee3d0`. Its filename uses the registration date. Extract and run `python3 -I -B verify.py` in the root. Supplying trusted checkouts of the registered baseline and candidate as two additional arguments regenerates the prompts and expands the saved answers offline.
