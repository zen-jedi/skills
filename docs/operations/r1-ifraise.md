# Conditional assertion failures in blind R1

## The missed test

The [coverage panel](r1-coverage.md) missed the same edit at slots 24
and 61. In [ci-tests](https://github.com/jesusvasquez333/ci-tests/blob/a49af67214f483babdcddaa59f80c102b2cba5b7/tests/test_subtract.py#L5-L10)
the test compares `m.subtract(15,7)` to 8 at line 9 and explicitly
raises `AssertionError()` at line 10. Changing subtraction to addition
returns 22. The original test passes on the unmodified tree and on a
neutral edit.

At `b67dfef` blind v6 selected no file on any of these trees. Forcing
the test pair produced seven samples on the edit, with no observed test
failure. An earlier diagnostic on `4396014` changed only the conditional
to a direct assertion. The link and the failure then appeared. The
scored trial kept the upstream test unchanged.

## What earns a row

The existing fallback for [saved comparisons](r1-savedexpected.md)
also admits a module-level, undecorated, zero-argument pytest test.
After an optional docstring it must consist of a single conditional.
The condition compares a direct call to a small scalar with `!=`.
The call takes one to four literal positional arguments. A module
alias is allowed. The only branch statement must be a direct
`raise AssertionError()` on a separate line.

The observer checks the executing test and API bindings, file,
function, definition and call lines, exact parameter types and values,
and the actual scalar return. A defect needs a mismatch, a failed test
and a traceback ending at the explicit raise in that test frame.
A passing observation needs a matching value. A skip, expected failure,
substitution, opaque return or exception inside the product supplies
no such evidence. The observer never runs the call a second time to
construct the reported operands. Discovery replays the isolated test
independently before retaining evidence.

The lead remains secondary to regular pairs. The default ballot,
reference comparisons and snapshot budget retain their existing
behavior. The inventory key covers the contract observer source.
The implementation adds no module import.

## Prospective comparison

We registered [skills-r1-blind-ifraise-v1](../../tests/scenarios/results/r1_ifraise_20261231/registration.json)
at `2026-12-31T17:02:35+05:00` before inference.
SHA-256 `a2d08b8446c820486a1f6b53170f75184e65c4be3ac7f0fb57dce85037556504`.
We froze `2e5cf82` before selecting the fresh subjects. We compared it
to `b67dfef` on the same 21 single-root Git snapshots. The observer
received no patch, reference, history or grading labels. Each project
contributed one original tree, a single fault and a neutral edit.
The native check selected for each project failed only on its edited
tree. We ran focused checks and make no claim about full upstream suites.

The [plan](../../tests/scenarios/results/r1_ifraise_20261231/plan.json)
pairs version order randomly within subject, snapshot and seed.
Two seeds cover the six fresh projects. The historical project uses
four. Repeat votes measure stability. They do not add independent
projects. Each packet allows eight observations and each isolated
probe has 20 seconds. Each of the 96 serial slots has a completion
cap of 2,048 tokens. An unanswered request consumes its slot.

| Subjects | Hits / seeded | Hits / primary claims | Explicit agreements on controls |
| --- | --- | --- | --- |
| ci-tests | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
| New public | 2/6 → 2/6 | 2/2 → 2/2 | 4/12 → 4/12 |
| Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
| All fresh | 4/12 → 8/12 | 4/4 → 8/8 | 8/24 → 16/24 |

All four edited history votes identify `subtract` at line 6 with
`subtract(15, 7) -> 22 (expected 8)`. No control received a primary
claim. The two new transfers are constructed. Both seeds recovered
the direct three-argument call in riverfees and an aliased Unicode
comparison in milecode. The ordinary decoycase check remained visible.
Its skipped and inert conditions supplied no findings. No existing hit
was lost. There were no invalid answers, unmatched claims or false
demotions. In 24 paired slots with identical requests the response text
differed 14 times and detection agreed every time.

The registered local repair criteria passed. The new public projects
retained their existing hits with four misses. Neither 8/12 overall
fresh recall nor 2/6 public recall reaches the 85% qualification floor.
The 90% precision requirement is met on the claims observed here.
These small panels cannot establish general performance.

## Remaining misses

We found no independent public project with the exact single-branch
shape in the bounded search. The public cases test retention and expose
wider limits. They provide no estimate of the prevalence of this form.

- In [luhn](https://github.com/mmcloughlin/luhn/blob/c26e5c61fbc23006f265a71b9f87dac229e6ed99/luhn.py)
  the documented example for `append` detects the displaced check
  digit in both versions.
- In [haversine](https://github.com/mapado/haversine/blob/23e751988e45d88a5dc465c956b84c7720a52409/tests/test_haversine.py#L14-L25)
  the factory assigns the test to `test_kilometers`. Both versions
  selected the implementation and paired file but had no observable
  check. The current upstream revision required an unavailable BLAS
  dependency through NumPy. The trial pinned the pure Python release
  v2.1.2 before registration.
- In [python-semver](https://github.com/python-semver/python-semver/blob/4090b942ae5fbbd980cd4716b45dc34409341951/test_semver.py#L300-L302)
  reversing the comparison changed the prerelease ordering. The paired
  observer supplied other checks, with none for this failing call.

In twelve separate, unscored observations we changed just the test
binding or function name, leaving the API and assertions untouched.
Using `test_haversine_kilometers` or `test_compare_rc_builds` recovered
one defect on each fault and only passing checks on the controls.
The 51 example errors in semver persisted across all six probes.
This isolates sensitivity to test naming in the paired observer. It
does not establish a fix for unnamed owners, a precise root cause
for the documentation errors or a new vote. The archive preserves
these observations separately in `residual.json`.

## Cost and reproduction

| Version | Input + completion tokens | Packet seconds | Client seconds | Inference within client | Empty ballots | Gaps |
| --- | --- | --- | --- | --- | --- | --- |
| Before | 29,478 + 2,602 | 48.12 | 63.89 | 11.30 | 30 | 40 |
| After | 35,012 + 2,372 | 82.09 | 71.30 | 18.48 | 6 | 16 |

Probe calls rose from 12 to 30 across the 21 trees. The maximum on
one tree was four. All baseline calls remained in the same order.
The extra coverage costs more. Packet generation overlapped inference.
The first and last dispatches were 373.24 seconds apart, including
67.74 seconds of pre-dispatch checks across the run.

Pi 1.12.0 ran without Ponytail, tools, extensions, checkouts or direct
network access. Before each dispatch the broker verified corporate-ai-vllm,
vLLM 0.35.0, deepseek-v4.1-flash and resource limits. Node CPU ranged
from 15 to 27%, memory from 10 to 11%. The queue and preemption count
were zero at every dispatch. All 96 scheduled responses have distinct
receipt IDs. No slot was resubmitted.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k ifraise`
for the [public evidence](../../tests/scenarios/results/r1_ifraise_20261231/plan.json).
The private archive `skills-r1-ifraise-2e5cf82-20261231.zip` includes
the original responses and a manifest. In a clean extraction run
`python3 -I -B verify.py` offline. Append the two trusted engine paths
at the registered commits to re-expand every response.

Archive SHA-256 `cccff54c24f3cf8f749b9d90eb30b63efaa0f1dc1c9144010cbd5b4f667d219d`.
