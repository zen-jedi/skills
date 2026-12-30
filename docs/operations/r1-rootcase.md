# Root unittest discovery in blind R1

The [earlier spreadsheet comparison](r1-sheetops.md) missed an edit to
[A1notation](https://github.com/AntoninaG/A1notation/blob/d1c1ea8069f20e8e26640f9441ed397d040705b3/main.py#L12-L17).
This report covers **experimental ballot v6**. The edits below are controlled
changes in isolated copies. They do not describe defects in upstream projects.

## Why the check disappeared

On a fresh single-commit copy the baseline selected no file. A separate
unscored path experiment kept the assertion and implementation fixed.
Renaming the file to `test_examples.py` or `test_main.py`, or moving it
unchanged into the tests directory, restored the correct candidate only
on the edited snapshot.
There were three snapshots per path including the original `test.py`.

The [inventory](../../scripts/lib/review_map.py) now looks for direct
assertions in undecorated test methods of classes with an imported unittest
TestCase base in a root `test.py`. [Discovery](../../scripts/lib/discovery.py)
passes the resolved test to replay even when the ordinary test list is empty.
The file's general role, guard, triage, released ballot and named review
stay unchanged. Static evidence alone earns no credit.

[Line 20 of the test](https://github.com/AntoninaG/A1notation/blob/d1c1ea8069f20e8e26640f9441ed397d040705b3/test.py#L20)
expects AB from `convert(28)`. Reversing the concatenation at line 17
returns BA twice under observation. The replay identifies
[the convert function](https://github.com/AntoninaG/A1notation/blob/d1c1ea8069f20e8e26640f9441ed397d040705b3/main.py#L12)
at its definition on line 12. A separate scorer checks 109 (DE becomes ED)
and unaffected input 9. Reverting the single edit removes the failure.
No second implementation or prior revision is needed to find it.

## Two separate decisions

Both trials started from `b9c5f9286acd4f22e195692445e24e0478d857d8`. Each
version received the same clean, edited and neutral trees in shuffled pairs.
Each tree had one commit, no remote and no parent. The reviewer saw one
snapshot without an answer key, reference, history or diff. The plans and
scoring examples stayed outside the review input. The agreed chat held each
registration digest before its first submission on 2026-12-30 (UTC+05).

| Trial | Candidate | Registered | Registration SHA-256 | Packets | Votes |
| --- | --- | --- | --- | ---: | ---: |
| [rootcase v1](../../tests/scenarios/results/r1_rootcase_20261230/plan.json) | `9cb24be` | 13:48:54 | `874ee27fa57932ab38a7ca0a15e2eebc2ea6d2018b762d2f4b9380eaf3e5ba96` | 72 | 156 |
| [roottext v1](../../tests/scenarios/results/r1_roottext_20261230/plan.json) | `b6778e9` | 19:14:17 | `ae0941519c553e3c7584af88fc1fc3b797fd44a43fc657483c3f7a37eb281186` | 42 | 96 |

Two seeds per tree measure stability. Only the three A1notation trees
got two more seeds. Counts include all votes on each edit. They are not
counts of independent projects. A hit needs a replayed primary defect in
the edited function with a line inside its span. Precision includes every
primary claim on clean and neutral controls. No claims means undefined
precision. An empty vote never counts as explicit agreement.

A local correction requires four target hits, zero primary claims on the
eight target controls, no lost paired hits, new unmatched claims, false
demotions or unverified credit. The second trial also requires both earlier
HTML parser hits, no claims on `html()` after and retention of the earlier
edited candidates offline. Qualification separately requires recall ≥85%
and precision ≥90% on the fresh panel and on its public subset.

### Trial 1 — reject

| Subset | Recall before → after | Precision before → after | Explicit control agreement before → after |
| --- | --- | --- | --- |
| New public | 0/6 → 2/6 | 0/2 → 2/6 | 0/12 → 4/12 |
| Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
| Historical, including A1notation | 8/14 → 12/14 | 8/12 → 12/16 | 4/28 → 12/28 |
| A1notation alone | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |

Both seeds gained the edited parser on
[python-htmlelements](https://github.com/augustomonoo/python-htmlelements/tree/58a41902d9b8f4246d7c9e8ff4b7b93ac27b9e7b)
and the constructed paperband and treepaths edits. Both kept clearclock.
[durationpy](https://github.com/icholy/durationpy/blob/98eb26b1d33747a0a119c277fbb9d6124b7f3e45/test.py)
uses computed expectations and
[fibonacci-calculator](https://github.com/irajtaghlidi/fibonacci-calculator/blob/05d7b1283f3cd87e6de0ace2fae27369b3d66387/test.py)
asserts on a saved list. Neither engine selected their modules. The native
root tests on all four public projects including A1notation passed on both
controls (35 tests each) and failed on every edited tree. No model vote
could recover a missing candidate. The historical pyxlsb miss and four
unmatched a1col claims across two seeds persisted in both arms.

The unchanged `html()` example already appeared in both ballots. The
first candidate added an unmatched claim in three pairs (baseline slot
20 versus 19, 42 versus 41, 43 versus 44) and removed one elsewhere.
The aggregate grew from two to four. Accepting that trade would violate
the registered paired rule. Of 46 identical packet/request pairs, 21
returned different reply bytes. None changed a confirmed hit.

### Why a second trial

The real [example](https://github.com/augustomonoo/python-htmlelements/blob/58a41902d9b8f4246d7c9e8ff4b7b93ac27b9e7b/htmlelements/utils.py)
documents unquoted markup. A direct check reproduced the same text on
all three trees while doctest compared its quoted representation.
The [probe](../../scripts/lib/example_probe.py) records a
`representation_only` gap for a short direct call with literal arguments,
a verified function identity, a plain string exactly matching that text
and an exact observed repr. A valid Python expression such as `7` might
specify another type and stays eligible for replay. Ambiguity receives
neither a defect nor a pass.

Regenerating 36 candidate packets offline preserved every observed edited
component. Only the three HTML snapshots lost a defect candidate. Two
pylightxl controls differed in timeout diagnostics without changes to
their claims. This check did not add votes to either trial.

### Trial 2 — local correction only

| Subset | Recall before → after | Precision before → after | Explicit control agreement before → after |
| --- | --- | --- | --- |
| New public | 0/6 → 4/6 | undefined → 4/4 | 0/12 → 8/12 |
| Constructed | 2/4 → 4/4 | 2/8 → 4/4 | 4/8 → 8/8 |
| Historical, including A1notation | 0/6 → 6/6 | 0/2 → 6/6 | 0/12 → 8/12 |
| A1notation alone | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 4/8 |

Both seeds found the two edited conversions in
[decamelize](https://github.com/abranhe/decamelize/tree/b3ce4a84321fdb4dd5c72780dbadcdcab527fed5)
and [tocamelcase](https://github.com/abranhe/tocamelcase/tree/685b7178680c5a5a3917b55671daaac8cb122ae0).
These share an author and count as one family. The baseline selected neither.
Both versions missed [truncate](https://github.com/pombredanne/truncate/blob/402ab41ca32c829c51add38a61c050e3f4a1e1be/truncate.py),
which replaces its module with a callable. No file reached the ballot.
Both native tests fail with the edit. All four native tests across the
three new public projects passed on each set of controls.

Both seeds retained the integer-to-string error in daycount, found the
independent padding error in signaltext and retained the HTML parser edit
from trial 1. Six unrelated heading claims and two HTML display claims in
the baseline fell to zero. No confirmed hit was lost. Of 12 identical
packet/request pairs, four replies differed in bytes, zero in hits.

The A1notation neutral packet selected `main.py` but recorded
`replay_failed` on the second probe. Four votes shared that empty packet.
They are unknown, with zero passing credit. Native unittest and the
earlier offline run on the same tree succeeded. The packet does not
identify the cause of the failure. Neither diagnostic replaces those
votes. The other four controls received explicit agreement.

Fresh recall rose from 2/10 to 8/10 and precision from 2/8 to 8/8.
The local correction passed. **General qualification failed** on recall,
including the public subset at 4/6. No default switch is justified.

## Cost and verification

Serial Pi 1.12.0 without Ponytail, tools, extensions or saved sessions
ran in a clean bubblewrap client with loopback only. A broker checked
the endpoint, deepseek-v4.1-flash on vLLM 0.35.0 and load before each send.
This is client isolation on a shared service. Both plans used temperature
0.2, top-p 1, thinking off, at most 2,048 output tokens per request,
eight modules and 20 seconds per probe. Each trial used its own seeds.
There were no invalid votes, model refusals recorded as errors, duplicate
submissions, false demotions or unverified credits.

| Trial and arm | Input + output tokens | Packet seconds | Pi seconds | Included endpoint seconds | Empty votes | Gaps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| First baseline | 53,004 + 4,122 | 563.388 | 390.754 | 20.110 | 58/78 | 59 |
| First candidate | 68,468 + 4,687 | 619.874 | 355.712 | 20.754 | 30/78 | 38 |
| Second baseline | 27,574 + 2,199 | 152.503 | 232.110 | 10.995 | 34/48 | 34 |
| Second candidate | 38,914 + 2,448 | 378.978 | 219.634 | 10.535 | 10/48 | 14 |

First-to-last submission spans were 19,432 and 3,692 seconds. Packet
preparation overlaps voting. Pi time excludes the inner load check
(1,464 and 488 seconds total, including waiting). Other delays include
waiting for capacity, startup and scoring. Exact idle time and any
monetary cost are unknown. Nine and three blocked dispatches respectively
stopped before sending. At submission k3s used at most 49% CPU and 14%
memory. Load averages were below 48, with at most one other inference,
no queue or preemptions and under 10% KV occupancy. Wall times under
these changing loads cannot establish a speedup.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k root_`
to check the published packets, response hashes, denominators, paired
claims and witnesses. The two separate local evidence archives include
raw responses, packet data, native diagnostics and manifests. After
checking each SHA-256, extract separately and run `python3 -I -B verify.py`.
Pass the absolute paths of both pinned Git checkouts as positional
arguments to regenerate the prompts and expand every reply offline.

| Evidence archive | SHA-256 |
| --- | --- |
| `skills-r1-rootcase-9cb24be-20261230.zip` | `a8fc80bacb86b553a1e04f8f7c9e35ce49c606223ea65af19992533b7c9e9452` |
| `skills-r1-roottext-b6778e9-20261230.zip` | `ee9a8e2762f326cecd4b296ebc57a0b124f437eb2adae7efe258c9c48d8dc2d7` |
