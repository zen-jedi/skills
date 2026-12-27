# R1 boundary selection on a single snapshot

The [previous study](r1-single-snapshot.md) left seven missed components. All seven were outside the eight selected modules. The current study keeps the budget, the v6 opt-in and the released v5 default. The review receives one commit with no remotes, parents, clean commit object, edit list or behavior reference. The scorer holds the labels and interventions separately.

## What changed

The [inventory](../../scripts/lib/review_map.py) extracts bounded hints from the committed AST. [Selection](../../scripts/lib/discovery.py) gives at most one unit of priority to boundary checks and eligible literal tables. A module with two distinct tested APIs still outranks a module with only a hint. A hint cannot establish a finding. The [isolated observer](../../scripts/lib/contract_probe.py) runs a control before a challenge. Repeated observations must match. The [ballot](../../scripts/lib/review_packet.py) requires an explicit vote for an inferred relation.

| Development target | Evidence in the reviewed commit | When to withhold attribution |
| --- | --- | --- |
| isort comment parsing | The documented split of a Python import and its comment disagrees with the token boundary when the comment contains a second hash. | Non-import syntax, an unsupported result shape or a failed single-comment control. |
| isort whitespace removal | A blank line containing a form feed changes the internal normalized string. A selected sibling compares the two normalized strings under the ignore-whitespace flag. | Without a matching imported helper and comparison the observer records a gap. The caller citation is static. |
| isort natural sorting | A documented natural ordering reverses the numeric order of two positive suffixes despite passing a single-digit control. | Exclusions in the summary or a failure to preserve the input elements. |
| Rich markup escaping | A paired upstream assertion exercises an escape character at the end of a string. The suffix check affects selection only. | No replayed assertion failure. |
| tqdm boolean conversion | The help output advertises a bare boolean switch. An explicit true value succeeds. The bare switch reaches the converter and raises directly on an empty value. | A different failing frame, argument, help declaration or explicit-value control. |
| tqdm enumeration | Enumerating a list with an explicit nonzero start conflicts with the documented equivalence to the built-in. | Unsupported shapes and broken zero-start controls. No claim about arrays. |
| wheel packed version | The local field description gives a 16/8/8 layout. Decoding by bytes disagrees with the function when the middle byte is populated. | Missing layout or masks, failed control, or no explicit vote for the inferred relation. |

The scorer replays each accepted target on clean, each single edit and the joint snapshot. A recovery requires the same component, source line, behavior and defect status on exactly the target edit and joint tree. The scorer repeats the interventions after voting. A second seed reuses the same packet and measures voter stability. It adds no independent edit.

## Registrations

The operator chat contains the following preregistrations before the first model request of each stage. The digest binds the plan, scripts, input trees, order, limits, criteria and four cell registrations. All timestamps use UTC+05:00. The local receipts do not attest the remote model weights.

| Protocol | Registration time | Candidate | SHA-256 |
| --- | --- | --- | --- |
| [Boundary selection](../../tests/scenarios/results/r1_surfaces_20261227/registration.json) | 2026-12-27 22:05:33 | `36379b4` | `517e305dfb89c7b5f9dab6a27b343b143bfa56666df14cba7b7a0728cfb8cc42` |
| [Forwarding](../../tests/scenarios/results/r1_surfaces_v2_20261227/registration.json) | 2026-12-27 22:13:30 | `603a8b5` | `8c18ed24fb8412bf0ebf709e4e780863f10724d1d5df54b6d809eb3858dacbc8` |

Both paired comparisons use `4dfabe1` as the baseline. Pi 1.12.0 ran without Ponytail, extensions, tools or sessions inside a fresh Bubblewrap namespace. A broker verified the endpoint, served ID `deepseek-v4.1-flash`, vLLM 0.35.0, memory and load before each submission. Request limits were temperature 0.2, top-p 1, 2,048 output tokens, 58,000 prompt characters, a 90-second transport timeout and no resubmission. Each module replay had eight seconds. Packet preparation waited for k3s CPU below 70%, memory below 80% and host load below 33. The send gate also checked the inference queue, concurrency, preemptions and cache. Only one request could be outstanding from this runner.

Stage one used 86 slots and 56 fresh packets. Two previously unused upstream releases provided three planted edits. Three constructed projects provided seven more. The authors of the probes could see the source while designing the edits. No packets or votes had been generated for these projects. Clean and neutral versions of every new project remained in the false-claim denominator. Historical projects were development data throughout.

Stage two used 80 new slots and two new controlled projects with three edits. The first panel became a retention check. The 28 original baseline packets were pinned by hash and 40 packets were generated afresh. The two stages share the same historical inputs. Earlier votes never replace later omissions.

## Why a second stage was needed

Stage one recovered all seven historical targets and retained the seventeen previously established components. The matched baseline missed the intermittent Arrow locale observation. This explains the difference of eight between 16 and 24. Only seven changes count as target recoveries.

On each seed the new sample improved from 1/10 to 7/10. Both votes also wrongly identified `humansorted` as a separate primary cause in natsort 8.4.0. The matching direct call to `natsorted` with the documented locale option produced the same wrong order. Both calls returned the documented order on the clean and neutral snapshots. The first candidate therefore scored 7/8 precision and failed the no-false-claim criterion. Its results remain in the [first journal](../../tests/scenarios/results/r1_surfaces_20261227/votes.jsonl).

The [forwarding check](../../scripts/lib/example_probe.py) is narrow. It requires a documented same-module delegation, one traced direct call, a matching input and option binding including defaults, an unchanged returned list of short strings, and the same discrepancy on an independent call with the documented enum option. The wrapper location remains unresolved. This creates no finding on the delegate. Any primary defect there needs its own evidence. A wrong flag, transformed result or disagreement on direct replay keeps the wrapper's own assertion in view.

## Results

Hits count distinct primary components per response, with a line inside the edited function. A second failure of the same component earns no second hit. False claims include primary findings on clean and behavior-preserving edits. Repeated seed results are shown separately. Time and token columns total the rows for both seeds when two are shown. Packet generation is counted once per input, including the original cost of any reused baseline packet.

| Stage and panel | Hits before → after | False primary claims before → after | Tokens before → after | Packet seconds before → after | Client seconds before → after |
| --- | --- | --- | --- | --- | --- |
| 1, two new releases | 0/3 → 1/3 on both seeds | 0 → 1 per seed | 18,114 → 17,742 | 20.79 → 21.19 | 11.48 → 11.31 |
| 1, three new controls | 1/7 → 6/7 on both seeds | 0 → 0 | 13,368 → 14,382 | 14.89 → 15.75 | 14.61 → 13.88 |
| 1, historical | 16/24 → 24/24 | 0 → 0 | 28,735 → 29,346 | 170.68 → 157.06 | 13.15 → 14.58 |
| 2, two new controls | 1/3 → 3/3 on both seeds | 1 → 0 per seed | 9,040 → 8,971 | 28.31 → 29.99 | 33.20 → 31.30 |
| 2, five prior projects | 1/10 → 7/10 | 0 → 0 | 15,677 → 15,984 | 35.68 → 200.30 | 45.31 → 45.81 |
| 2, historical | 16/24 → 24/24 | 0 → 0 | 28,874 → 29,165 | 170.68 → 467.90 | 38.11 → 35.74 |

There were 166 verified replies, 216,933 input and 12,465 output tokens. There were no invalid replies, retries of submitted slots, unverified additions or false demotions. Voters returned 36 gap entries in the first stage and 27 in the second. The final [journal](../../tests/scenarios/results/r1_surfaces_v2_20261227/votes.jsonl) records individual decisions and timings. The service provided token counts without a price. Client time excludes pre-send waiting. The load at submission ranged from 2.83 to 24.80 in stage one and 20.62 to 43.76 in stage two. Baseline generation for the repeated cases occurred under different load. The longer wall times are operational costs and cannot isolate a change in engine speed.

Stage two left the natsort wrapper unresolved and kept the independent natural ordering violation. In Carriage the forwarding wrapper remained unresolved while the underlying failure was recovered. In Postbox the wrapper forwarded the wrong flag. Both that error and the separate enumeration error were recovered on each seed. These cases test the new attribution rule. They do not independently validate all seven types of boundary check.

### Residual misses

On the first five projects, stage two preserved all seven established hits, with 7/7 precision. In the two upstream releases the result was **1/3**. In the three constructed projects it was **6/7**. Three edits still escaped review.

* In python-humanfriendly 10.0 the selected module contained no replay for the changed blank-line condition in `compact_empty_lines`.
* In the same release the voter declined the demonstrated `concatenate` mismatch on both first-stage seeds and on retention. It receives no credit.
* In Packline the major-byte mutation also broke the version probe's control. The probe withheld the claim. The historical middle-byte mutation left that control intact.

The stage-two [gate](../../tests/scenarios/results/r1_surfaces_v2_20261227/gates.jsonl) reports 13/16 when the repeated sample and both new seeds are combined. This mixed denominator measures neither sixteen independent edits nor a new general qualification. The historical gate passed. The targeted study does not establish general recall above 85%.

## Verification

The [offline journal tests](../../tests/scenarios/test_r1_replay.py) bind the registered cells to the plans, replay vote IDs and recount interventions. [Boundary tests](../../tests/unit/test_review_boundary_selection.py) cover the limited budget, controls, unsupported declarations, shadowed callers and incorrect exceptions. [Forwarding tests](../../tests/unit/test_review_delegation.py) cover misrouting, transformed results, ambiguous declarations and direct calls that disagree.

```sh
python -B -m pytest -q -p no:cacheprovider tests/unit/test_review_boundary_selection.py tests/unit/test_review_delegation.py tests/scenarios/test_r1_replay.py
```

The separately retained archive `skills-r1-seven-603a8b5-20261227.zip` has SHA-256 `09bc8e29d33535aa55b36c452d268ac86291f8d6a7d84e8fd9a342d06dbd2713`. After extraction, run `python3 -I -B verify.py` to check the manifests and recount both stages offline. Each stage's README includes the optional check against trusted engine checkouts.
