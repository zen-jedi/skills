# Blind v6 review of saved string returns

## Evidence and scope

The [parameterized html2text test](https://github.com/Alir3z4/html2text/blob/5cf85510a2498546d5b48ad1bf7d75b146aac591/test/test_html2text.py#L220)
reads a file into an API call. It saves the result, obtains an expected
string through a separate helper and compares both after rstrip.
The previous blind plan omitted the implementation. All 43 parameter
cases now replay on each of the clean, neutral and edited trees.
The 29 disagreements on the lowercasing edit match the failing pytest
item IDs exactly. Both controls have 43 matches. The ballot retains
16 failing examples for one component. The remaining 13 stay in the
diagnostics count. Repeated examples do not increase component recall.

Only the explicit v6 blind path may use spare capacity after existing
pairs. The observer checks the file read, the live function bindings,
the test and helper frames, the two exact string returns, both built-in
receivers, the assertion location and the actual pytest result. Two
replays must agree, including the raw operand hashes. Prior options,
witness IDs and causal interventions keep their budgets.

Changing a function and changing a stored expectation can produce
identical final files from different starting points. The ballot
therefore records the observed mismatch with causal role unresolved.
It cannot identify which input changed. An API exception, string
subclass, reassignment, different normalization or skipped test gives
no credit. Of 23 development fixtures, four yielded the registered
comparison outcome and 19 yielded no new claim. Reversing the patch
restored all 26 development outputs including the three historical trees.

## Preregistered transfer check

On 1 January 2027 the development protocol was published at 00:10:22 UTC
with SHA-256 d5b21607a8d5925d20324173ef465649109df71e744a609f7bb640f9c1d1b040.
The [transfer registration](../../tests/scenarios/results/r1_rstrip_20270101/registration.json)
followed at 00:19:51 UTC with SHA-256
8f5dd16a40f200b0deba8cb97a69d73a88336ca4ea34ca6bd9f3661292bdfa2c.
It pins the input trees and order, code, resource limits and rules
before measurement. Each worker saw one root without a reference.
Stock pytest independently confirmed one failure per edit and none
on the clean and neutral controls in each new package.

The three new constructed packages cover padding, Unicode normalization
and fragment removal. Two seeds reverse version order on identical
snapshots. They measure stability. The historical panel uses the
candidate alone and stays separate. Pi 1.12.0 ran without extensions
or tools through an isolated client with deepseek-v4.1-flash.

| Panel | Votes | Hits | Confirmed controls | Tokens | Packet seconds | Client seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Transfer before | 18 | 0/6 | 0/12 | 10127 | 3.488 | 10.753 |
| Transfer after | 18 | 6/6 | 12/12 | 13848 | 9.646 | 9.949 |
| Historical after | 6 | 2/2 | 4/4 | 7640 | 4.257 | 3.512 |

Packet time counts one build per tree and engine. Client time excludes
resource checks. The old ballots carried 18 gaps and zero defect claims,
so their precision is undefined. Candidate precision was 6/6 on transfer.
There were no invalid replies, refusals, unsupported claims or false
demotions. All 19 distinct defect examples were independently re-observed
on the controlled edit and absent on the clean tree. Each project has
one edit, so the single and joint reconstructions have identical trees.

Use the saved text tests in [the replay suite](../../tests/scenarios/test_r1_replay.py)
to check panel accounting. The measurement archive includes the raw
replies, exact expansions, replay witnesses and offline verifier.
The added work costs more tokens and packet time. These cases test
one narrow pattern. General R1 qualification remains open.
