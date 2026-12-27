# Blind R1 follow-up on three missed components

The [previous study](r1-boundary-selection.md) left two missed components in humanfriendly and one in a controlled version decoder. These three are development cases. They do not measure transfer to new projects.

## Evidence available to the reviewer

* For an explicit promise to collapse repeated blank lines, the [contract probe](../../scripts/lib/contract_probe.py) first checks that text with a single interior blank line is preserved. Two interior blank lines should produce exactly that same text. The observer withholds a result for qualified summaries, malformed outputs and failing controls.
* A packed version previously had one control that exercised the high field itself. The probe now checks a mixed word and requires exactly one field to disagree. That discrepancy must recur in isolation, with both other fields passing individually. The documented layout and the three masks are prerequisites. This remains an inferred relation requiring an explicit R vote.
* The [doctest observer](../../scripts/lib/example_probe.py) binds a direct literal call to the documented function, its actual string return and the exact displayed representation. The [v6 ballot](../../scripts/lib/review_packet.py) shows the two values and first differing character, including an early end of string. In the original list example the missing comma follows the first item. The serial-comma option concerns the last separator. The displayed comparison adds no vote and cannot promote an unverified response.

The v5 default is unchanged. The extended observer still needs two matching replays. The reviewer sees one root commit with no remote, parent, reference commit or injected edit list. Expected values from the measurement harness stay outside the review.

## Registered comparison

[Registration](../../tests/scenarios/results/r1_three_20261227/registration.json) for protocol `skills-r1-blind-three-v1` was posted in chat at 2026-12-27 23:39:54 UTC+05:00. SHA-256 `1d25762fdaa1d6a0df3258d48b2e86e1432bf6b144c9457523b3ec6e2c326dbc` binds the [plan](../../tests/scenarios/results/r1_three_20261227/plan.json), engines `6a323c3` and `4d5df0b`, corpus, controls, budgets, decisions, scripts and order. Timestamps and load samples come from the local client.

The transfer sample has five injected edits in three public releases and five in two controlled projects. The designer chose cases to exercise the changed behavior and harder indirect calls. The projects were absent from earlier panels. Each project has clean, no-op and jointly edited snapshots. Separate direct calls checked the clean tree, each edit alone, all edits together and the no-op control before registration. The development panel has 37 edits and 34 snapshots across 14 earlier projects, including unchanged Requests.

The order was shuffled within matched pairs. Two seeds on each new snapshot measure voting stability on a shared packet per version. Each earlier snapshot gets one paired seed. The budget allows eight modules, eight seconds per replay and 2,048 generated tokens per vote. Pi 1.12.0 ran inside Bubblewrap with no tools, extensions, prior session or Ponytail. A host broker checked the service, model, queue and resource limits before forwarding a single request at a time to `deepseek-v4.1-flash`.

A hit requires a replayed primary defect on the edited component within its function span. Precision counts all primary defect claims, including claims on clean and no-op inputs. The [intervention audit](../../tests/scenarios/results/r1_three_20261227/causes.json) checks each candidate against the clean snapshot, each single edit and the complete edit set. The identical behavior must appear only for its own edit and the joint edit. A ballot option alone earns no credit.

## Results

| Panel | Before | After | Interpretation |
| --- | ---: | ---: | --- |
| Three development targets | 0/3 | 3/3 | Two supported public defects and one explicit inferred vote. |
| Other previously supported components | 33/34 | 33/34 | Arrow locale handling absent from both fault ballots. |
| Full development panel | 33/37 | 36/37 | No paired loss. The strict retention condition failed. |
| New public releases, each seed | 3/5 | 3/5 | All three jaraco.text changes detected, both indirect cases missed. |
| New controlled projects, each seed | 2/5 | 5/5 | One additional bitstamp field and two additional linetidy functions. |
| All new changes, each seed | 5/10 | 8/10 | The improvement comes entirely from controlled projects. |

Both seeds produced the same component sets within each arm. All 128 slots had valid responses. Precision was 100% in all four arms. Neither version reported a false primary, false demotion or unverified extra. Explicit guarded votes covered 20/40 new control opportunities per arm and 17/50 historical opportunities per arm. Silence on a control is not positive evidence of preservation.

**The registered decision failed.** Retention required 34/34 earlier components. The paired inputs for Arrow produced byte-identical packets in both versions, SHA-256 `e233e93a3e126ab4a711cbe8a8ecf793fd7ee4df808012f067262211ccfb4438`. The selected file was present, but neither packet contained the earlier locale assertion. The new panel also fell below the separate 85% recall threshold at 80%. These observations support the three narrow fixes. They do not qualify R1 for general use.

Two misses remain on the transfer sample. The doctest for python-tabulate combines format creation with downstream rendering. The ballot contained a replayed Boolean mismatch but neither seed endorsed the defect. In unidecode the example calls an alias. The selected module produced no confirmed candidate for the edited callable. A scorer cannot upgrade either abstention or an unconfirmed result to a finding.

## Cost and reproducibility

| Panel and version | Packets | Votes | Packet seconds | Pi client seconds | Inference seconds | Total tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Transfer before | 15 | 30 | 84.76 | 91.71 | 8.19 | 40,833 |
| Transfer after | 15 | 30 | 86.16 | 93.65 | 8.51 | 42,067 |
| Development before | 34 | 34 | 654.32 | 97.33 | 7.58 | 49,538 |
| Development after | 34 | 34 | 584.11 | 92.76 | 8.73 | 49,949 |

Packet times count each version and snapshot once. Client time includes inference. These are accumulated durations of overlapping stages, excluding load waits. Variable host contention precludes a speedup claim. At submission k3s CPU ranged from 6% to 60% and memory from 11% to 13%. The model queue and preemption counters stayed at zero at every check.

## Independent checks

[Offline tests](../../tests/scenarios/test_r1_replay.py) bind all four registrations, paired inputs and denominators and check the single-edit evidence. For a separate diagnostic after scoring, both engines directly probed the Arrow locale module with its paired test twice per snapshot. Both returned the failing locale assertion twice on the edited tree and zero failures on clean. These eight observations used no model and earned no credit. The full packets do not identify a unique reason for the intermittent omission.

The local archive `skills-r1-three-4d5df0b-20261227.zip` has SHA-256 `b3a10de3285a30cd4313e2e7742258e618c6c1fc701e78492aa4deec86e27ab5`. After extraction, run `python3 -I -B verify.py` to verify the manifest and recount. Supply the absolute paths of trusted checkouts at the before and after commits as two optional arguments to reconstruct all prompts and expand every answer offline.
