# Blind R1 and two-column numeric pytest checks

## Where the signal was lost

The [duration panel](r1-timedelta.md) missed the same injected sign
error in gitlab-duration-parser on both seeds. All three registered
trees and their external observations were reproduced. The public
[package export](https://github.com/florczakraf/gitlab-duration-parser/blob/e81edef491e7db8eff9ef92aea88aefff76f615a/gitlab_duration_parser/__init__.py)
and the [parser](https://github.com/florczakraf/gitlab-duration-parser/blob/e81edef491e7db8eff9ef92aea88aefff76f615a/gitlab_duration_parser/_parser.py#L15-L33)
resolved to the identical function in an isolated check on every tree.
The two unresolved imports in the inventory did not block this path.

The [test](https://github.com/florczakraf/gitlab-duration-parser/blob/e81edef491e7db8eff9ef92aea88aefff76f615a/tests/test_duration_parser.py#L6-L18)
uses one equality for nine rows. The call edge on line 18 reached the
package. Its owner has a different name from the test, and only text
expectations qualified for direct table pairing. There was no link
to the implementation. Forcing the correct pair in the baseline still
gave zero observations because the pytest tracer also required text.

Removing negation on line 31 gives the following isolated observations.
All nine native tests passed on the clean and neutral trees. Two failed
on the edited tree. They describe one defect.

| Input | Clean and neutral | Edited |
| --- | --- | --- |
| subtracted 1h 6s of time | −3606 | 3606 |
| subtracted 4h 30m of time | −16200 | 16200 |
| added 5m 6.54s of time | 306.54 | 306.54 |
| added 6s of time | 6 | 6 |

## Evidence required in v6

The [table reader](../../scripts/lib/contract_probe.py) recognizes
a single direct equality with at most 32 literal rows, string inputs
and bounded finite integer or float expectations. Signed literals
are allowed. A contradictory pair, a boolean, a computed cell, an
indirect parameter or an extra assertion disqualifies the numeric
table. The static signal can select a file. It cannot report a defect.

The [pytest observer](../../profiles/python-public-api/pytest_probe.py)
requires the actual collected pair to occur in the source and both
operands to match the test frame. The traced argument must reach the
reviewed definition. The observer checks builtin numeric values
directly, so 2 equals 2.0 and −0.0 equals 0. The two replayed
comparisons retain their original numeric spellings. Skipped tests,
substituted parameters, opaque returns and a call to a different
definition supply no such evidence for this owner. The offline
text-table fallback, guard, triage and released default stay unchanged.
See the [regression tests](../../tests/unit/test_review_numeric_tables.py).

## Registered comparison

The [plan](../../tests/scenarios/results/r1_numeric_20261231/plan.json)
for `skills-r1-blind-numeric-v1` was registered in the agreed chat
on 2026-12-31 at 06:00:39 UTC+05. Registration SHA-256
`3bf3001984b602877399ccd27e4d6444b29bd7825bc52808120bb6b8a243ef62`.
The baseline was `70cd623861f74646b643f1b25500e7efd0bfa7ce`.
The candidate `dd35fdba0029f9cfbd8a2d51c864926221e16a57`
was committed before examining new subjects.

Both arms used identical single-commit roots without history, remote,
patch, counterpart or scoring key. Each subject had a clean, edited and
neutral tree. Each isolated edit was also reversed. Version order was
shuffled in adjacent pairs. Seeds 1090023 and 1090029 covered all
trees. Seeds 1090031 and 1090043 repeated only the historical case.
A hit requires a distinct replayed primary in the edited function
span. Precision counts all primary claims including controls. An empty
ballot never confirms a control. Votes on one packet measure stability.
All changes were local injections into unmodified upstream sources.

| Subset | Recall before → after | Precision before → after | Explicit control agreement before → after |
| --- | --- | --- | --- |
| gitlab-duration-parser | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
| Public | 2/6 → 4/6 | 2/2 → 4/4 | 8/12 → 12/12 |
| Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
| Fresh | 4/12 → 10/12 | 4/4 → 10/10 | 12/24 → 24/24 |

The historical target was recovered on all four seeds. On each fresh
seed the result was 2/6 → 5/6. No paired hit was lost. There were no
unmatched primaries, incorrect demotions or unverified findings. Every
credited component had an independent single-edit reproduction that
disappeared when the original source was restored. No primary defect
was reported on a control.

**Local criteria passed. General qualification remains open.** Fresh
recall of 10/12 (83.3%) and public recall of 4/6 (66.7%) both missed
85%. Both precision measurements exceeded 90%. These are purposive
examples. Four historical votes cover just one edit and the two public
gains cover a single new project.

- [clock](https://github.com/maybejared/clock/tree/898dec0c420a64702f18ecb42787cb3bf9c117c7)
  already had a paired file through other checks. Replacing rounding
  to even with addition of 0.5 before truncation broke one of 53 tests.
  The valid duration table uses a different name from the API. Both versions
  selected the file. Only the candidate showed the observed return 3
  instead of 2 on input 2.5. Both seeds retained that finding.
- [humansize](https://github.com/sentinel-dev-network/humansize/tree/cc5d4930976191f717388bacb57efa791e8ab355)
  had two sign failures in 54 tests. Both versions selected the module.
  The format and parse files tied on API breadth and distance. The path
  tie-break chose the format file. Forcing the parse file separately
  recovered both failed observations and none on either control under
  both engines. These post-registration diagnostics add no votes.
- [bytefmt](https://github.com/adiegoflorez/bytefmt/tree/64809e528714077e17460ae8c42e9de912a8592f)
  lost a fractional part before multiplication. One of eleven native
  tests failed. Both versions recovered it on both seeds.
- The constructed tagmeter and rankstream tasks cover fractional
  re-exported and signed qualified calls. Their native tests failed
  on two of three and one of three rows, respectively. In droppedcase
  the changed doctest is independent of a skipped table. Both positive
  cases went from zero to two hits. Both versions found the doctest
  error on both seeds. No ballot credited a skipped comparison.

The earlier tideclock abstention remains separate. Slots 24 and 60
of the duration panel used one packet with different votes. No new
request was made for that project.

## Cost and verification

The budget was 42 packets, eight modules per snapshot, 20 seconds per
probe, and 96 serial Pi submissions capped at 2048 output tokens each.
Pi 1.12.0 ran in a loopback-only bubblewrap client without Ponytail,
extensions, tools or persistent sessions. The broker verified the
shared corporate-ai-vllm endpoint, vLLM 0.35.0 and deepseek-v4.1-flash
before every submission. Temperature was 0.2, top-p 1, thinking off.

| Arm | Input + output tokens | Packet seconds | Client seconds | Included inference seconds | Empty / 48 | Gaps |
| --- | --- | --- | --- | --- | --- | --- |
| before | 46,850 + 2,637 | 107.79 | 129.40 | 10.33 | 24 | 25 |
| after | 56,582 + 3,043 | 157.86 | 122.17 | 9.92 | 0 | 1 |

All 96 replies had distinct receipt IDs. There were no resubmissions,
invalid whole replies, timeouts, failed replays or isolation failures.
Two individual IDs were unknown. In slot 33, clock, the answer included
26. In slot 37, humansize, it included 13. Neither was turned into a
vote. The [independent vote reader](../../scripts/lib/review_packet.py)
left a gap and retained valid IDs, including the clock defect P1.
Twelve pairs had identical packets and request hashes. Two of those
pairs differed in reply bytes and none in confirmed hits.

Coverage remains incomplete. Every clock packet had four probe
errors, twelve per arm across three trees. An unscored check of the
clean candidate isolated the errors to the CLI and app modules.
Both imports raised ModuleNotFoundError there. The parser probe had
no gaps. The repeated errors count as coverage gaps and provide no
finding about the injected rounding change. Each explicit control
agreement covers only a behavior actually observed for the component.

First to last dispatch took 709.96 seconds. Dispatch checks took 92.02
seconds outside client time. Preparation overlapped voting. The
candidate used 10,138 more tokens and 50.07 more aggregate seconds
preparing packets. Client wall time fell by 7.23 seconds. This run
does not establish a speedup. At dispatch, k3s CPU peaked at 25% and
memory at 8%, host load stayed under 28.42 and available memory
at or above 41,121 MiB. Other active requests, queue, preemptions
and KV use were zero. Exact idle time and monetary cost are unknown.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k numeric_table`
to recount the [published observations](../../tests/scenarios/results/r1_numeric_20261231/votes.jsonl).
The private archive `skills-r1-numeric-dd35fdb-20261231.zip` has SHA-256
`5bbb935ccba70fbec2566ebe06f16a0661149a9b84c4c9f7ef8b71a4e7d8d250`. Extract it separately and
run `python3 -I -B verify.py`. Optionally pass the paths of trusted
baseline and candidate checkouts to regenerate prompts and expand
all answers offline.
