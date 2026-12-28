# Blind R1 recovery after pytest collection failure

## Scope

The opt-in v6 observer now replays a bounded subset of direct equality assertions when collection fails. The released v5 route is unchanged. The two retained misses from the [prior transfer panel](r1-export.md) both had the correct implementation file selected. Neither had a usable test result.

* The emoji project adds its utilities directory to the pytest search path. The isolated runner ignores project configuration. It cannot import the test helper even though the file exists in the snapshot. The [count assertion](https://github.com/carpedm20/emoji/blob/08c5cc4789d924ad4215e2fb2ee8f0b19a0d421f/tests/test_core.py#L457) is independent of that helper. It requires 2 for two symbols and the edited implementation returns 1.
* The tomli-w [style test](https://github.com/hukkin/tomli-w/blob/a8f80172ba16fe694e37f6e07e6352ecee384c58/tests/test_style.py#L25) imports a parser unavailable in the isolated interpreter. Its empty mapping check needs only the public writer. The incorrect result is a newline instead of an empty string.

The recovery interpreter parses the selected test file as data. It binds explicit imports to the actual loaded public function, including a package attribute only when the function object matches. It accepts small parameterless, undecorated tests containing only assertions, with one scalar or empty-container argument and a literal string, integer or boolean result. It stops at an unsupported dependency or the first disagreement in a test. An exception does not establish a mismatch. At most 32 calls run per recovery. The original collection gap remains. Two isolated observations must agree, and the model can abstain. See the [positive and negative cases](../../tests/unit/test_review_local_assertions.py).

The same snapshot can also contain ambiguous printed examples. All three emoji displays differed on clean, neutral and edited inputs. One expected an extra word prefix on text copied from the input, one omitted a presentation selector, and one appended explanatory prose after a hash sign. For a direct printed string the observer records these narrow patterns as gaps. It does not credit them as successful tests. These are heuristics. An exact return assertion can disambiguate a genuinely required selector or prefix. Ordinary changes to the visible output remain eligible.

## Registered comparison

The [plan](../../tests/scenarios/results/r1_local_20261229/plan.json) and [registration](../../tests/scenarios/results/r1_local_20261229/registration.json) for `skills-r1-blind-local-v1` were bound to SHA-256 `92f5288be828cfa767705a7cd140ebcc26e9b2221d3220612061529b88623151` in chat at 2026-12-29T02:38:40+05:00. The first request was at 02:39:00 local time. Baseline `edd0906` and candidate `ce56d63` saw identical root commits with no parent, remote, diff, reference behavior or answer labels. The external scorer checked clean, single edit, combined and neutral inputs and off-path calls. A hit requires a replayed primary finding in the edited function span. Every unmatched primary component counts against precision on each snapshot. Multiple examples in one component count once per vote.

Each version reviewed 42 snapshots. The two common seeds were 950023 and 950027. Both target projects had two further matched votes per snapshot with seeds 950033 and 950039. Each vote used its own Pi process with a sealed packet shared across seeds. Repeated votes measure consistency, never additional independent projects. The 84 packets had an eight-module budget, a 20-second deadline per isolated probe and a 58000-character prompt ceiling. The cap was 192 serial submissions of at most 2048 generated tokens each, without retries after submission.

## Independent transfer

The six new projects were chosen by source inspection before any transfer ballots were generated. Each has one injected edit. The same counts held separately for both common seeds.

| Panel per seed | Recall before | Recall after | Precision before | Precision after |
| --- | ---: | ---: | ---: | ---: |
| Three upstream releases | 0/3 | 0/3 | Undefined | Undefined |
| Three constructed projects | 1/3 | 3/3 | 1/7 | 3/3 |
| All six | 1/6 | 3/6 | 1/7 | 3/3 |

The gains are confined to constructed projects. Maplepost recovered the empty-mapping check through an alias in a package with a same-name decoy. Glyphcounts recovered a direct count assertion following two passing controls. Two unrelated components had received primary votes on each of its three snapshots before the change. Both versions retained the real printed mismatch in yardticket, where the visible text before the hash sign changed.

Both engines selected the edited files in all three releases. Neither produced a confirmed finding in those functions. In pyiso8601 the suite depends on Hypothesis and the date checks are parameterized. The fallback cannot infer the case data. In python-slugify there was no observed public check for the case conversion change. In tomlkit the snapshot contains an uninitialized gitlink and the observer reported unsupported snapshot entries. No dependency, submodule or substitute test was installed to improve these scores. These are misses. **The new panel fails the 85% recall threshold.** The overall 90% precision threshold was met after the change on just three independent hits per seed. No claim of general qualification follows.

## Historical checks

| Observation across matched votes | Before | After |
| --- | ---: | ---: |
| emoji count, fault only | 0/4 | 4/4 |
| tomli-w writer, fault only | 0/4 | 4/4 |
| Unmatched primary claims in emoji, all three snapshots | 24 | 0 |
| Other seven historical changes, two votes each | 14/14 | 14/14 |
| Historical recall | 14/22 | 22/22 |
| Historical precision | 14/38 | 22/22 |

The 24 claims represent two distinct functions, emojize and demojize. Each was named in four votes on each of three snapshots, including 16 claims on clean and neutral inputs. After the change neither target had any primary claim on clean or neutral inputs. No paired hit was lost. After voting, [isolated interventions](../../tests/scenarios/results/r1_local_20261229/causes.json) confirmed all five endorsed components in the two targets and the six transfer projects. Each witness was absent on the clean input, present with the corresponding edit alone and present on the combined input. These checks belong to the scorer and were unavailable to the blind observer. They provide no evidence that an entire suite passed.

## Cost and reproduction

Pi 1.12.0 ran without Ponytail, extensions, tools or session reuse in a fresh network-isolated Bubblewrap client. A broker verified the served model identifier deepseek-v4.1-flash and checked k3s and inference load before forwarding each request. Node CPU use was 2–25% and memory use 11–16%. The service reported at most one running request, none waiting and zero preemptions.

| Both panels combined | Before | After |
| --- | ---: | ---: |
| Completed votes | 96 | 96 |
| Input + output tokens | 83,846 + 5,033 | 81,628 + 5,055 |
| Packet construction, seconds | 122.79 | 121.37 |
| Client elapsed, seconds | 123.91 | 126.46 |
| Inference within client time, seconds | 18.99 | 19.80 |
| Gap notes across votes | 40 | 40 |
| Accepted control checks | 32/68 | 32/68 |

Times exclude scheduling and resource waits. No speed gain is established. There were no retries, submission failures, timeouts, false merges or unmatched claims after the change. Gaps still count against coverage. Of 96 pairs, 72 had identical packet and request hashes. In 18 of those pairs the reply hash differed. Cross-expansion found no change to confirmed components in those pairs.

The [offline checks](../../tests/scenarios/test_r1_replay.py) verify registration, inputs, attempt accounting, packet diagnostics, votes and intervention results. Run them with `python -m pytest -q tests/scenarios/test_r1_replay.py`. The separately retained raw archive `skills-r1-local-ce56d63-20261229.zip` has SHA-256 `038079baa757d452eebae65ee6b249febd1e32269772c1eb84d6261f9bffac55`. Extract it and run `python3 -I -B verify.py` in its root to check the manifest and recompute the counts. Pass both trusted checkout paths as additional arguments, baseline first, to re-expand the saved answers offline.
