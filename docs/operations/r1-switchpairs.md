# Blind v6 checks of an uncovered boolean mode

The [num2words ordinal edit](https://github.com/savoirfairelinux/num2words/blob/07814cb114157f582c40a00119c2e9faba8dcee2/num2words/__init__.py#L100-L119)
exposed two different gaps in [the earlier panel](r1-dictloop.md).
The selected test_am suite and the lexical alternative test_ar both
passed on the edit. Neither exercised the inverted flag. In test_fr_ch
a multiline comparison failed before the supported single-line check.
Collapsing that first assertion alone, with an unchanged AST and native
test outcomes, recovered one of two failed items in a directed probe.
The other used a loop. This diagnostic is excluded from blind scores.

## When to spend the extra slot

Blind v6 can spend at most one unused slot after all primary and spare
pairs. A second suite must call the same public function with an explicit
boolean keyword opposite its declared default. Skip a setting already
seen in the primary suite's direct literal checks. Two different test
methods must start with distinct single-line unittest equality inputs.
Prefer more distinct direct inputs, then more distinct entry checks.
Break remaining ties by source, suite, function and keyword. An integer
alias for a boolean cannot qualify. Default generation, partial snapshots
and preservation use their previous scheduling.

The static signal only schedules work. Only matching entry lines on the
traced owner with two identical replays can add evidence. A discrepancy
requires an observed return and a failed comparison. The extra rows fill
remaining ballot capacity after earlier decisions and stay outside the
causal intervention budget. Their cause remains unresolved.

On 832dfb1 the four earlier calls produced 28 choices on each tree.
All four calls, 33 observations and 28 choices survived. The fifth call
selected [test_sl](https://github.com/savoirfairelinux/num2words/blob/07814cb114157f582c40a00119c2e9faba8dcee2/tests/test_sl.py#L25-L60)
on each tree. Six of its nine tests failed only on the edit. Lines 27,
40 and 57 yielded confirmed mismatches. One multiline assertion and
two exception checks remain outside this rule. The unavailable test
pair on base.py predates the change. The initial audit flagged this gap
and comparison to all three archived baselines isolated it to a different
module. The new pair was available throughout. Historical scans took
11.24 seconds in the prior run and 13.87 seconds in this run. Different
run times and instrumentation limit this comparison.

## Registered evidence

The following digests were published in the user chat on 1 January 2027
before their respective stages. Times are UTC.

| Stage | Time | SHA-256 |
| --- | --- | --- |
| Directed diagnosis | 02:49:57 | ccf6cc3bb0d7e99648d70774a159a981936f6dfdf1cad46454627a94bace3493 |
| Development | 02:56:21 | 8968d40d3d0bb6eb728b2b119141af546e3c7fd0cbabd539065eb5e629672042 |
| [Transfer](../../tests/scenarios/results/r1_switchpairs_20270101/registration.json) | 03:00:59 | 8e16b7956c9780925ee821c224bcd7771e85f01ce44591a9bfff9ec6750f331b |

All 18 development fixtures matched their predictions. Reversing the
patch restored the baseline tree and results. After freezing a193de6 we
constructed three new projects testing integer rounding, zero stripping
and signed subtraction. Each had clean, neutral and faulty single-root
snapshots with no reference. Native pytest failed exactly one specified
item per faulty tree. Two seeds reversed the version order per tree.
They measure repeatability. There are only three independent transfer
projects. The real project had already informed development.

| Panel | Component hits | Precision | Controls | Packet seconds | Client seconds | Tokens |
| --- | --- | --- | --- | ---: | ---: | ---: |
| Transfer before | 0/6 | undefined | 12/12 | 10.01 | 10.94 | 12,756 |
| Transfer after | 6/6 | 6/6 | 12/12 | 15.69 | 11.43 | 14,956 |
| Historical candidate | 2/2 | 2/2 | 4/4 | 16.01 | 4.28 | 18,444 |

The [votes](../../tests/scenarios/results/r1_switchpairs_20270101/votes.jsonl)
used isolated Pi 1.12.0 without extensions or tools and the approved
DeepSeek endpoint. There were 42 distinct sends, no refusals, invalid
answers, false component claims, demotions or retries. Packet times cover
one preparation per tree and version. Client times sum both seeds and
exclude the preflight waits. All six [witnesses](../../tests/scenarios/results/r1_switchpairs_20270101/causes.json)
were absent on clean snapshots and reproduced on both the single edit
and its reconstruction. These are discrepancies. Project-wide recall and
causal attribution remain open. Revert the wave to restore prior costs.
