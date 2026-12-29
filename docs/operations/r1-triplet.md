# Blind R1 on incomplete test evidence

The opt-in v6 observer recovers three cases from the [previous comparison](r1-local.md). The default v5 route and reference-based verification keep their existing behavior. No package name, known fault, expected answer, git history or reference version is supplied as a hint. The examples below are injected changes to pinned projects. They do not allege bugs in the upstream releases.

## What the observer can establish

* In [pyiso8601 2.1.0](https://github.com/micktwomey/pyiso8601/blob/c147acc8952bf279a38d5cab1f80be71735a10cf/iso8601/test_iso8601.py#L71-L248), Hypothesis is unavailable during collection. The first statement of the parameterized test checks a predicate on a single string column. The observer binds the sibling import to the loaded module, projects the literal input and checks its boolean result. The edited predicate rejects an accepted date with a space separator. No datetime constructor, fixture or remaining statement from the uncollected test is evaluated. The 32-call limit is shared with ordinary assertion recovery. A failed collection stays visible.
* In [python-slugify v10.0.1](https://github.com/un33k/python-slugify/blob/e3e762f95b178d13a06c711f0241d9558f23f09e/tests/test_slugify.py#L13-L18), a unittest assigns the result, then checks the local variable. The observer requires the actual public function frame, the same unchanged text object in the test and the standard TestCase.assertEqual traceback with both operands. Rebinding, unrelated failures and overridden helpers cannot substitute for this witness.
* In [tomlkit 0.13.3](https://github.com/python-poetry/tomlkit/blob/8c963db32784623f8fc076ad4ef9b6b01ab0d542/tomlkit/api.py#L170-L182), a test gitlink previously blocked all seven planned modules. Blind discovery may omit gitlinks beneath a root test directory without fetching or reading their contents. The submodule remains a gap. The partial snapshot excludes the test suite and admits only direct, twice-observed examples with comparable unequal literals. The array example requires three elements and returns none. Two nonliteral display differences on clean input remain unresolved. Production gitlinks still block the copy.

The narrower rules trade coverage for attribution. They do not resolve dynamic test setup, evaluate arbitrary parameters or establish that a missing suite passes. See the [counterexamples](../../tests/unit/test_review_partial_evidence.py).

## Registration

The [protocol](../../tests/scenarios/results/r1_triplet_20261229/plan.json) and [registration](../../tests/scenarios/results/r1_triplet_20261229/registration.json) were fixed before voting. The SHA-256 of the registration for `skills-r1-blind-triplet-v1` was published in chat at 2026-12-29T09:52:19+05:00 as `dfbf6379117d29e503799cf9b34fe792c079b1b520518f1a4e17c6dc50a87f77`. The first submission followed at 09:52:34 local time.

Baseline `e1391b1` and candidate `e5ddd25` each received the same 42 single-root snapshots of 14 projects. Each project supplied clean, fault and neutral versions. The scorer kept interventions, control values and edited spans outside the review. It checked root trees, single-edit behavior and unaffected calls separately. The historical stratum includes the three previously missed changes and six retained changes across eight projects.

Two common seeds (960023 and 960029) cover every snapshot. Seeds 960031 and 960043 add two paired votes for all nine snapshots of the three historical targets. The 84 independent packet builds were limited to eight modules and 20 seconds per isolated probe. Each fresh Pi 1.12.0 process reviewed one sealed packet, without extensions, Ponytail, tools or saved sessions. The Bubblewrap client had only loopback. The broker checked k3s load, service health, queue, version and the advertised model identity deepseek-v4.1-flash before each serial submission. The cap was 204 calls of 2048 generated tokens with no retries after sending.

A hit requires a replayed primary claim on the edited component within its function span. Repeated examples for a component count once per vote. Claims on clean and neutral controls also enter the precision denominator. Repeated votes measure consistency and do not increase the number of independent projects. Qualification requires at least 85% recall and 90% precision. The purposive transfer panel is split into three upstream releases and three constructed probes.

## Independent transfer

Both common seeds yielded the same counts. Denominators below are per seed. A release is a new project with a controlled edit, not an independently reported production incident.

| Stratum | Baseline recall | Candidate recall | Baseline precision | Candidate precision |
| --- | ---: | ---: | ---: | ---: |
| Upstream releases | 1/3 | 1/3 | 1/1 | 1/1 |
| Constructed projects | 0/3 | 3/3 | Undefined | 3/3 |
| Combined | 1/6 | 4/6 | 1/1 | 4/4 |

**The candidate misses the 85% recall requirement.** The gains all came from the constructed projects. Precision met its threshold on only four independent findings. The evidence supports the specific repairs and leaves general qualification open.

* Both versions found the altered tab expansion through [pycodestyle's explicit test](https://github.com/PyCQA/pycodestyle/blob/5cff01b3a8ea81961483b7ff885df66db6b44e4e/tests/test_pycodestyle.py#L21-L22).
* In [shortuuid](https://github.com/skorokithakis/shortuuid/blob/16374d288c796faa2aee5789ed649c3ed7cdd9be/shortuuid/main.py#L10-L26), the injected change reverses digit significance. The [tests](https://github.com/skorokithakis/shortuuid/blob/16374d288c796faa2aee5789ed649c3ed7cdd9be/shortuuid/test_shortuuid.py#L69-L80) call a method that delegates to the helper. Both packets selected no module.
* In [backoff](https://github.com/litl/backoff/blob/d9d80a92d5a4483373acdaf9faa4068c85b3d268/backoff/__init__.py#L17-L23), a public re-export exposes a generator. The [test](https://github.com/litl/backoff/blob/d9d80a92d5a4483373acdaf9faa4068c85b3d268/tests/test_wait_gen.py#L5-L20) consumes the generator separately from constructing it. Both versions selected only the types module and missed the edited generator. These two misses occurred before voting.
* Duneclock exercises a sibling import, an unused column and a skipped counterexample. Hollowwords has a real failed comparison and an unrelated failure after reassignment. Batchcrate has an uninitialized test gitlink and an opaque display alongside a list mismatch. Only the intended components received primary claims. Neither engine was adjusted after these outcomes.

## Historical checks

| Edited component or group | Baseline hits | Candidate hits |
| --- | ---: | ---: |
| pyiso8601 predicate | 0/4 | 4/4 |
| python-slugify case conversion | 0/4 | 4/4 |
| tomlkit array | 0/4 | 4/4 |
| Six other changes on both common seeds | 12/12 | 12/12 |
| All historical fault votes | 12/24 | 24/24 |

Each shared seed moved from 6/9 to 9/9 on the eight historical projects. The two stability seeds covered just the three targets. No paired hit was lost and no clean or neutral input received a primary defect claim. The multiple slug conversion examples are symptoms of a single changed component. The controls measure positive evidence separately from silence. Both engines provided affirmative support in only 20 of 72 control opportunities across both panels.

## Cost across both panels

| Measure | Baseline | Candidate |
| --- | ---: | ---: |
| Votes | 102 | 102 |
| Input + generated tokens | 77,236 + 5,387 | 85,184 + 5,297 |
| Total tokens | 82,623 | 90,481 |
| Building 42 packets, seconds | 93.32 | 103.98 |
| Client time, seconds | 208.46 | 205.56 |
| Inference included in client time, seconds | 22.99 | 22.59 |
| Votes with no expanded findings | 70 | 52 |
| Gap notes | 71 | 52 |

The candidate used 9.5% more tokens. Packet construction plus client time increased from 301.78 to 309.54 seconds. This excludes scheduling and load waits. Submission timestamps ranged from 09:52:34 through 10:22:04 at UTC+05. Node CPU utilization ranged from 2% to 49% and memory from 10% to 11%. The broker observed at most one running request, no waiting requests and no preemptions at submission checks. All 204 slots completed without retries, invalid replies, unverified extras, false demotions or timeouts. Of 102 paired requests, 60 were identical in both packet and request hashes. Fourteen of those pairs had different reply hashes and all 60 agreed on confirmed hits.

## Independent checks

The [post-vote interventions](../../tests/scenarios/results/r1_triplet_20261229/causes.json) confirmed all 24 accepted witnesses across seven components in the three targets and the new panel. Sixteen witnesses came from python-slugify and three from pycodestyle. Each was absent on the clean snapshot and present with its edit alone and in the final edited tree. Each of these seven projects has a single edit, so the last two states coincide. The other six historical changes were retention checks only.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` for the [offline recount](../../tests/scenarios/test_r1_replay.py). The separately retained archive `skills-r1-triplet-e5ddd25-20261229.zip` has SHA-256 `9cb06ab31e511642d4d6dd6b1156f3db1525ef71422640fc8c894ccc6e9ab11f`. Extract it and run `python3 -I -B verify.py` in its root to check the manifest and recalculate the totals. Supply the trusted baseline and candidate checkout paths as two additional arguments to regenerate prompts and expand every saved answer offline.
