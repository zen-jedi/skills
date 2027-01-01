# Empty list assertions on consumed generators in blind v6

## Reproduced gap

The previously selected [visie test](https://github.com/ESultanik/visie/blob/158f6f0ca2f6de34108171403feca4b231cb27c5/test/test_variants.py#L22-L23)
compares an empty list with the result of consuming a public generator.
The [earlier review](r1-dictloop.md) reported the paired tests unavailable.
The targeted investigation on c19e8f7 varied only the observer plugin
in the same pytest invocation, exposing captured output in both arms.
Pytest collected all six items on each of the three trees. The observer
removed all six and pytest returned 5. Without the observer both controls
passed. Only the edited snapshot failed, in test_empty_word at line 23.
The previous schedule already included the correct file and API module.

## Limits of the fallback

Only a blind v6 suite with zero previously selected items may try this
case. The file pair, budget and first choices stay fixed. The matcher
requires a single direct unittest statement comparing an empty list to
a built-in list constructed from a named generator with one literal
string or integer argument. A static line only enables observation.

The observer checks the bound function, actual argument, test frame and
generator code location. Only normal completion followed by the standard
unittest list comparison supplies values. Suspension, partial consumption,
substitution of the list constructor, exceptional exits and opaque results
do not count. At most eight short strings or bounded integers can be
reported. Values are read from the real comparison. The observer never
iterates the generator independently. Both isolated replays must agree.
These observations append to free ballot positions and do not enter
causal interventions. A disagreement leaves responsibility unresolved.

The fallback intentionally misses another comparison in a file already
containing a selected item. It cannot recover nonempty expectations,
other iterator consumers or the remaining five items in the historical
suite. Keeping the earlier execution order and budget takes priority.

## Registered checks

Posted in the approved chat on 1 January 2027 before each stage, in UTC.

| Stage | Time | SHA-256 |
| --- | --- | --- |
| Directed pytest diagnosis | 04:34:35 | ca48376b71ca09fa9a188527cb74f16a4e207c27d17f00e64b8219b253bbe55c |
| Development | 04:58:05 | 617135d3d4d8f9a30a1403b34e26e106c509525ce3f7903869f945a3ef6ce305 |
| [Transfer](../../tests/scenarios/results/r1_genempty_20270101/registration.json) | 05:01:30 | 1130cbf0156de879be6548970039bdaff89189ce8f57430cb60b269c2af8df4d |

All 24 development cases matched the registered outcomes, including
20 abstentions. Exact reversal restored all 24 baseline results. In
visie each tree retained all three original pairs, three observations
and two options. The new item passed on both controls. On the edit it
collected a list containing a three-space string. The earlier historical
scans took 8.41 seconds and the candidate took 13.68 seconds. Separate
sessions and instrumentation limit this timing comparison.

After freezing 1e2da2f, three newly constructed projects exercised a
deadline boundary, character filtering and a stepped interval. Each
project had three single-root trees without history or a reference.
Stock pytest verified one expected failing item per edit. Two seeds
reversed version order per tree. The project is the independent unit.
The historical case informed development and is reported separately.

| Panel | Component hits | Precision | Verified controls | Packet seconds | Client seconds | Tokens |
| --- | --- | --- | --- | ---: | ---: | ---: |
| Transfer before | 0/6 | undefined | 0/12 | 12.30 | 32.34 | 10,126 |
| Transfer after | 6/6 | 6/6 | 12/12 | 18.71 | 35.74 | 14,024 |
| Historical candidate | 2/2 | 2/2 | 4/4 | 18.69 | 20.66 | 5,136 |

Each panel used isolated Pi 1.12.0 without extensions or tools and
deepseek-v4.1-flash through the approved service. The [votes](../../tests/scenarios/results/r1_genempty_20270101/votes.jsonl)
contain 42 unique requests. Four load checks stopped the client before
submission. No submitted request was repeated. The first and last sends
were at 05:22:29 and 05:39:07 UTC. Client seconds exclude preflight and
queue waits. Individual client times ranged from 0.68 to 3.11 seconds
before and 0.70 to 3.58 seconds after. Packet times count each preparation
once across seeds. The method costs more tokens and preparation time.

The baseline yielded 18 gaps and no supported claim. No response was
invalid or refused. There were no false component claims or demotions.
All four [discrepancies](../../tests/scenarios/results/r1_genempty_20270101/causes.json)
disappeared on clean trees and reproduced on the single edit and its
reconstruction. These results concern the observed assertion. They
leave general R1 qualification open. Revert this wave to undo the change.
