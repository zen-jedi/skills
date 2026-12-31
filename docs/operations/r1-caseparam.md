# Blind v6 review of a parameter comparison behind a None guard

## The missed assertion

In [isodate](https://github.com/gweis/isodate/blob/17cb25eb7bc3556a68f3f7b241313e9bb8b23760/tests/test_datetime.py#L141)
the test called test_parse imports parse_datetime through the package.
The expected parameter selects an exception branch when it is None.
For the other cases the test compares the return of one call with
the expected parameter. The previous file plan used two of eight
slots and omitted the implementation. Even forcing the pair left
zero of 28 collected items after owner filtering.

The change is restricted to the explicitly selected blind v6 profile.
The default and reference paths receive no new leads. A resolved
test call can use a free file slot after primary and additional
pairs. Existing collected items keep priority under the 100-item
limit. Existing ballot choices, including predicates, also go first.

The static condition is a single comparison in the else branch
of an identity check against None. Its right operand must be the
guarded parameter. Inputs must be separate parameters. The observer
checks the actual test object, parameter identities, function binding,
source frame, argument identities and return. A failure must be an
AssertionError at that exact assertion in the same caller. The
observer requires the same evidence twice. It does not infer a
result for the exception branch, an indirect input, an xfail, a
decorated API or an arbitrary comparison object.

For exact datetime results the observer uses local date and clock
fields to corroborate the actual pytest outcome without recalling
project timezone methods. A timezone-only difference with equal
wall times is left unresolved. Scalar evidence uses the existing
bounded literal checks and requires the same concrete type.

## Historical diagnosis

The [source](https://github.com/gweis/isodate/blob/17cb25eb7bc3556a68f3f7b241313e9bb8b23760/src/isodate/isodatetime.py#L18)
was evaluated on three single-root snapshots. Only the faulty
snapshot resets the parsed minute to zero. The engine never saw
another snapshot, the grading key or a reference revision.

| Input | Native target cases | Original blind rows for parse_datetime | Candidate blind rows for parse_datetime |
|---|---|---:|---|
| Clean | 14 passed | 0 | 13 guarded |
| Neutral | 14 passed | 0 | 13 guarded |
| Edited | 13 failed, 1 passed | 0 | 13 defects |

All 13 failing item IDs match the native failures at line 148.
They represent one defect. The remaining case expects an exception.
Both existing duration observations survived. Five of eight slots
were used. Two other pairs, strftime and parse_time, yielded no
verified owner and earned no credit. Reversing the product patch
restored all three original reports, calls and ballots byte for byte.

This project was already used during development. Only the candidate
received six additional historical votes. Both fault votes selected
the correct API and all four controls avoided a defect claim.

## Independent comparison

The [registration](../../tests/scenarios/results/r1_caseparam_20261231/registration.json)
binds both engines, inputs, ordering and thresholds. Its SHA-256
was published before any transfer result or request on 31 December
2026 at 20:38:19 UTC.

`9cbcbf3ac77a5690fec3dbe89ecb2af7e29b47fc8d78c6a72122d00606153e77`

Three fresh constructed projects cover rounding a freight charge,
a date rollover and Unicode case folding. Each unchanged suite passed
all three cases on the clean and neutral snapshots and failed one
case on the single edit. The two seeds reverse engine order within
each pair. They are repeated measures of three independent projects.

| Transfer result | Original | Candidate |
|---|---:|---:|
| Distinct altered projects detected | 0/3 | 3/3 |
| Correct primary votes | 0/6 | 6/6 |
| Misses | 6 | 0 |
| False primary votes on controls | 0/12 | 0/12 |
| Correct guarded votes | 0/12 | 12/12 |
| Precision | Undefined | 6/6 |
| Invalid replies, refusals, false demotions | 0 | 0 |
| Input and output tokens | 10,093 | 13,690 |
| Preparation for nine packets, seconds | 6.33 | 15.71 |
| Client time for 18 votes, seconds | 27.05 | 26.95 |

Historical votes consumed another 9,006 tokens. The 42 isolated Pi
requests used no tools, extensions, skills or previous session.
No request was retried. Across these requests k3s node CPU ranged
from 3% to 12%, memory was 9%, and there was no queued inference
or preemption at the checks. The preparation increase comes with
additional execution. Timings do not establish a speedup.

The [recount](../../tests/scenarios/test_r1_replay.py) verifies
registration digests, outcomes, order and credited items. Run
`python -m pytest -q tests/scenarios/test_r1_replay.py -k case_parameter`.
This is evidence for the specific comparison shape. General R1
qualification, the saturated validators selection and html2text's
separate assignments and file-based expectation remain open.
