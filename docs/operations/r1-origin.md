# Blind R1 review of pytest tables and namespace imports

[The previous run](r1-witness.md) missed two edits on both seeds. They are regression cases here. The changes are confined to opt-in v6. The released v5 default and the ballot format are unchanged.

## Where the evidence was lost

* The static map already resolved the call in `test_transliterate` to the package initializer. Its test name did not identify the API, and the expected value was a parameter. In an isolated diagnostic, pytest collected 133 cases and the owner filter ran none. The [inventory](../../scripts/lib/review_map.py) and [pytest observer](../../profiles/python-public-api/pytest_probe.py) now share a [bounded recognizer](../../scripts/lib/contract_probe.py) for literal, two-column tables. It accepts string, tuple and list parameter names. Only an exact direct comparison can add this link. The observer checks the function file, definition, call frame and both collected operands, then records the actual return. Four different transliterations disagree. All four count as one component. Clean and neutral snapshots have no such disagreement.
* Walking up only through directories with an initializer loaded the standard library module named `functools`. The [doctest observer](../../scripts/lib/example_probe.py) now keeps an implicit namespace above an importable package or a loose module with a standard library name, relative to the root or its conventional src directory. A missing or different module origin still prevents use of its examples. The replacement example for `none_as` expected a string and got no displayed result. An independent call showed the function returned None. Passing a non-null value still worked.

The [regression tests](../../tests/unit/test_review_origin.py) include an unrelated package exporting the same name, reordered parameters, dynamic values, indirect parameterization, skipped tests, rebound functions, relative imports and a loaded module of the wrong origin. Static hints can influence selection. A primary claim requires agreement across isolated observations and an accepted ballot.

## Registered comparison

[Plan](../../tests/scenarios/results/r1_origin_20261228/plan.json) and [registration](../../tests/scenarios/results/r1_origin_20261228/registration.json) for `skills-r1-blind-origin-v1` were bound to SHA-256 `b3c642c0fb34ae481fb54553aa65987c83c63744bd72cd6e2074c28d831aa726`. Published in chat at 2026-12-28T22:50:57+05:00 before the first inference at 22:51:13 local time. Baseline `ac42853` and candidate `132b1d5` reviewed identical root commits with no remote, parent commit, prior behavior, edit list or scoring labels. A hit needs a replayed primary defect in the edited component with a line inside the function. Unmatched claims count on each snapshot. An invalid answer earns no hit. The per-seed denominator includes unselected files. Repeated votes share the packet. Independent changes are counted once per seed.

The six new projects were chosen by source inspection, before examining any transfer packets. Three are pinned upstream releases with one injected edit each. Two share a maintainer and namespace with a target. Three constructed projects cover list and tuple tables, an alias, a skipped assertion and a namespace with a local dependency. The external scorer checked clean, single-edit, combined and neutral outcomes with off-path calls. The regression set is deliberately limited to eight projects and 14 edits. No previous vote or packet was reused.

## Transfer

| Seed | Panel | Before | After | Precision after |
| --- | --- | ---: | ---: | ---: |
| 920021 | Releases | 0/3 | 2/3 | 2/2 |
| 920021 | Constructed | 0/3 | 3/3 | 3/3 |
| 920021 | All new | 0/6 | 5/6 | 5/5 |
| 920023 | Releases | 0/3 | 1/3 | 1/1 |
| 920023 | Constructed | 0/3 | 3/3 | 3/3 |
| 920023 | All new | 0/6 | 4/6 | 4/4 |

Baseline precision on new projects is undefined because the baseline made no primary claims. Candidate coverage rose from zero to five of six edits. The gains in the release panel were concentrated in two other projects in the same namespace. **Neither seed met the registered 85% recall threshold on transfer.** Precision cleared 90% on both small samples. The experiment measures these changes on a selected set. It does not establish general qualification.

* The edited dictionary mapping in jaraco.collections was found on both seeds. Both controlled table edits and the namespaced statistics example also received both votes. Two failing examples in that last case refer to the same edited function. One changes a numerical result from 15 to 9, the other displays 18.0 instead of 18. The second display contributes no additional hit.
* In jaraco.itertools the observer reproduced a list where the example for a single element required its scalar value. One reply accepted it. The other abstained despite the explicit example, claiming that only tuples should be unwrapped. The packet was the same. The candidate also offered an abbreviated Cartesian product as a possible mismatch on all three snapshots. It received no primary votes. A candidate is not a finding.
* Neither engine selected the implementation of `camelize` in humps. The tests reach the implementation through a package re-export. The public alias and the implementation in a different module remain a discovery gap. This miss stays in both denominators.

## Regression panel and cost

In both repeats, votes improved from 12/14 to 14/14. Correct controls rose from 18/28 to 22/28 per seed. All previously detected edits were retained in the paired comparison, including both prefix and suffix edits in funcy. No primary claim was unmatched, no independent edit was demoted, and no invalid slot or unverified extra was counted. Of 42 version pairs with identical packets and request hashes, ten replies differed. The hit sets agreed in all 42 pairs. Re-expanding an original answer with either engine gave the same result for these pairs.

| Group | Packets | Votes | Packet seconds | Pi seconds | Inference seconds | Tokens | Ballot gaps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Transfer before | 18 | 36 | 9.87 | 23.40 | 7.01 | 20,277 | 36 |
| Transfer after | 18 | 36 | 19.94 | 24.88 | 8.34 | 39,376 | 14 |
| Regression before | 24 | 48 | 48.61 | 30.35 | 9.51 | 52,129 | 22 |
| Regression after | 24 | 48 | 52.32 | 30.12 | 9.22 | 55,378 | 10 |

On transfer, the candidate executed more probes and exposed more evidence. It used about twice the packet preparation time and 94% more tokens. The stage sums overlap and exclude pauses before sending. No speedup is established. The 168 calls used 167,160 tokens, including 9,940 generated. Each packet allowed eight modules and eight seconds per probe, with less than 58,000 prompt characters and at most 2,048 generated tokens per turn. No resubmissions or timeouts occurred.

Pi 1.12.0 ran in a separate bubblewrap namespace with no external network, tools, sessions, skills, extensions or Ponytail. The broker verified the corporate endpoint, the served ID `deepseek-v4.1-flash`, vLLM 0.35.0, k3s resources, host headroom and service load before each request. At dispatch k3s CPU ranged from 1% to 3% and memory was 10%. There were no active or queued requests or preemptions at those checks. Only the client isolation is attested here.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k origin` to recount the [packets](../../tests/scenarios/results/r1_origin_20261228/packets.jsonl), [votes](../../tests/scenarios/results/r1_origin_20261228/votes.jsonl), [gates](../../tests/scenarios/results/r1_origin_20261228/gates.jsonl) and [isolated comparisons](../../tests/scenarios/results/r1_origin_20261228/causes.json).

All 12 endorsed comparisons for the two targets and five recovered transfer components reproduced on their respective single changes and failed to appear on clean code. Repeated comparisons are not additional independent edits. The offline archive `skills-r1-origin-132b1d5-20261228.zip` has SHA-256 `80189ec15e3f85e14af340705f0961e0364de090e49a8bac58d6eace59411c1a`. Run `python3 -I -B verify.py` after extraction. Optionally pass the two trusted checkout paths at the registered commits to reconstruct the prompts and expand the recorded answers with both engines. No model calls are required.
