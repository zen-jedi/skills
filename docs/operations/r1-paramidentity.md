# Parameterized boolean identity checks in blind v6

## Selection and replay

The [python-decouple test](https://github.com/HBNetwork/python-decouple/blob/0573e6f96637f08fb4cb85e0552f0622d36827d4/tests/test_strtobool.py#L10-L12)
calls an imported function with a parameter and tests its result against
the False singleton. The module lacked an executable docstring, and
neither test names nor ordinary literal equality connected this check
to its owner. On c638c96 the blind plan was empty on all three trees.
The earlier [forced pair](r1-dictloop.md) established that this assertion
could reveal six failures on the edit.

Direct literal identity can now use a free file slot in blind v6 after
the existing pairs and spare families. This preserves earlier owners,
their test budgets and their ballot IDs. The default and preservation
paths retain their prior selection. The new observer reuses the item
trace to check parameter identity, function binding, actual return,
assertion frame and line. Only a direct call of a named function with
parameter arguments on the left and a boolean literal on the right
qualifies. Both replays must agree. The comparison uses Python identity.
For example, 1 equals True but fails an assertion requiring the True
singleton. Missing returns, opaque objects, xfails and an assertion
raised inside the API supply no new claim. A discrepancy alone leaves
the cause unresolved.

On the historical edit all six failing item IDs match the native pytest
log. All six corresponding items passed on each control. The other
seven tests in the file lie outside this comparison. No additional
credit is given for multiple failures on the same component.

## Precommitted checks

The development protocol was posted on 1 January 2027 at 01:34:47 UTC
with SHA-256 395473cb378a86436209fc3812b8d1e3a6864a2f3553bc480337bdf445d74c37.
At 01:35:15 UTC a pre-run amendment separated the diagnostic label
from the existing doctest identity message. Its SHA-256 was
42490ef324a4321c014d88eee69829bdfee43654cc1be3270aa2162ded2dd643.
All 32 baseline results returned after rollback. Seven synthetic
comparisons yielded the predicted outcome and 22 yielded no new claim.

The [transfer registration](../../tests/scenarios/results/r1_paramidentity_20270101/registration.json)
was published at 01:39:48 UTC before scoring or inference with SHA-256
3baf51cc89468ac32355abaf0968d5d0556bdb73818722a696e9e172926481c7.
The three new constructed packages test a capacity boundary, a suffix
and a numeric stand-in for a boolean. Each clean, neutral and faulty tree
was a single root without a reference. Stock pytest confirmed exactly
one failure per edit. Two seeds reversed version order on each matched
input. Pi 1.12.0 ran without extensions or tools in isolated clients
with deepseek-v4.1-flash. All 42 replies expanded offline. Nine distinct
mismatches were reproduced on the controlled edits and absent on clean
trees. The single and joint reconstructions coincide for a single edit.

| Panel | Votes | Hits | Confirmed controls | Tokens | Packet seconds | Client seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Transfer before | 18 | 0/6 | 0/12 | 10137 | 3.655 | 10.952 |
| Transfer after | 18 | 6/6 | 12/12 | 13420 | 9.666 | 10.152 |
| Historical after | 6 | 2/2 | 4/4 | 4974 | 3.450 | 3.672 |

Packet times count one build per tree and version. Client time excludes
load checks. Median client latency on transfer was 0.605 s before
and 0.561 s after. More packet time and tokens were needed. The old
version returned 18 gaps and made zero defect claims, leaving precision
undefined. The candidate scored 6/6 for precision on transfer. Neither
version produced a false control claim, refusal, invalid answer or false
demotion. The two seeds check stability. The historical panel was used
for development and is separate from the three transfer tasks. General
R1 qualification remains open. The [replay tests](../../tests/scenarios/test_r1_replay.py)
check the commitments, matched order and votes.
