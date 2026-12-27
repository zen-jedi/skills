# R1 unittest failures and text forwarding

## What changed in the opt-in v6 ballot

A named unittest failure can finish in the standard library's assertion helper. On the two [distlib 0.3.9](https://github.com/pypa/distlib/tree/fab584e358203ef0f4a22b9a00e3ed0e309665a6) failures the crash site was unittest/case.py, even though tests/test_util.py invoked the functions at lines 101 and 127. The observer now follows the test frame into the actual TestCase.assertEqual implementation. It requires one traced invocation at that check and an incompatible literal return or an exception inside the target. Later failures, overridden assertions and ambiguous repeated calls cannot supply that evidence. Named passing checks keep their original reporting path.

In [MarkupSafe 3.0.2](https://github.com/pallets/markupsafe/tree/28ace20b140d15c083e1cbc163ee6b7778ba098c) the expected HTML entities contained semicolons. The old single-statement filter discarded the assertion before capture. It now checks source outside the AST statement. For an ordinary str subclass with inherited equality the observer can extract bounded underlying text via the builtin str methods. It never calls the object's formatting hooks to obtain the value.

The wrapper and the direct check use different inputs. Replacing a dependency with an answer taken from the wrapper would be circular. In an isolated worker we vary only the concrete type of the input to the dependency, passing the same characters as an inert str subclass. For this mutation that exercises a different conversion path. The worker must reproduce the original failure on the direct input, repair it under that change, reproduce the wrapper's failure on its own input, then repair the wrapper by changing only the delegated call in a private globals dictionary. Original calls must still fail afterward. The result type and text constructor are checked. Two independent worker runs must agree and the ballot must endorse both checks. A changed argument, an incompatible result, an ambiguous control or a missing cause vote leaves a separate observation. This is evidence for a shared cause on those inputs. It gives no general equivalence guarantee for str subclasses.

## Frozen comparison

[Registration](../../tests/scenarios/results/r1_unittest_20261227/registration.json) for skills-r1-unittest-v1 was posted in the chat at 13:39:13 UTC+05 on 27 December 2026. SHA-256 was ece7629e688a4cae12b1ef32b9d146b67302c28266ead6dbf613430899e907b8. The [plan](../../tests/scenarios/results/r1_unittest_20261227/plan.json) binds both revisions, the input trees, per-edit oracle runs, counterexamples, budget and ordering. The [four cells](../../tests/scenarios/results/r1_unittest_20261227/cells.jsonl) compare df64585 and 3ac7bd4 on new inputs first and the [two historical projects](r1-blind-checks.md) separately.

The new panel contains four edits in [More Itertools 10.5.0](https://github.com/more-itertools/more-itertools/tree/4998a257373f36e91edef7324572ed8df10f39d1) and [Tornado 6.4.2](https://github.com/tornadoweb/tornado/tree/a5ecfab15e52202a46d34638aad93cddca86d87b) with unchanged upstream tests. Five constructed subjects add eight edits including two independently broken wrappers. Each designated test passed on clean code. Each isolated edit failed its test and joint failures matched the union. Three additional wrapper tests failed with just the respective dependency edit. These are purposively selected mutations. The five small subjects do not establish performance on five more upstream projects.

Each blind run saw a single-commit snapshot without a reference, diff or oracle. The limit was eight files and eight seconds per probe. One sealed packet per engine and snapshot fed two seeds, 982037 and 982061. These are stability checks on the same targets. Each expanded primary claim counts once per component and attempt, with credit confined to the target span. Claims on clean snapshots count against precision. Misses include absent options and rejected votes. The prespecified improvement criterion required more hits on each seed, every earlier hit retained and no new off-target claims. No edited wrapper could be demoted.

Pi 1.12.0 ran in isolated bubblewrap clients without tools, extensions, Ponytail or persistent sessions. Every request used the corporate service with the served ID deepseek-v4.1-flash and vLLM 0.35.0. The relay checked the endpoint, model ID, health, node and inference load before each send. The model weights were not independently attested. The context limit was 65,536 tokens with 2,048 for output, temperature 0.2, top-p 1, thinking disabled and 90 seconds for transport. The previous study used another Pi version. All comparisons below use this study's paired baseline.

## Independent results

| Stratum | Before | After | What accounts for the change |
| --- | ---: | ---: | --- |
| Two upstream releases | 0/8 | 5/8 | Both Tornado checks on both seeds plus one More Itertools vote |
| Five controlled subjects | 4/16 | 15/16 | Four secondary observations correctly separated. Both independently broken wrappers retained on both seeds |
| All new inputs | 4/24 | 20/24 | 2/12 → 10/12 on each seed, every earlier hit retained |
| Precision across primary claims | 4/8 | 20/20 | Four off-target claims fell to zero |
| Guard votes on pristine target components | 16/24 | 24/24 | No pristine defect claim |

The [packets](../../tests/scenarios/results/r1_unittest_20261227/packets.jsonl) contained replayed defect options for 3 → 11 of 12 distinct edited functions. Nine were confirmed on **both** seeds after the change, eleven on at least one. The independent improvement criterion passed. The [recall gate](../../tests/scenarios/results/r1_unittest_20261227/gates.jsonl) still failed at 83.3% against 85%. The upstream-only result was 62.5%. This targeted comparison cannot qualify general R1.

* In Tornado, timedelta_to_seconds and json_decode now have failing test evidence on lines 271 and 293 of their respective test modules. All four votes confirmed them.
* Both versions selected the More Itertools source file. Neither offered ilen. Its failing assertion uses a generator with an inner range call, outside the direct assertion grammar. The first option came from a doctest with an empty observed value. Turns 9 and 10 had identical request hashes, including the seed, but different votes. The second seed rejected that option in both arms. The extra first hit is model variation, with no improvement in its evidence.
* In crates, stamp returned '009' instead of '0009'. The first candidate vote abstained despite the executable assertion. The other seed accepted it.
* In dispatch and orchard the previous attribution landed on unchanged wrappers. With the new intervention the model endorsed both observations and expansion separated the symptoms. In loans the caller chose a wrong dependency. In signals it altered the argument. Both caller defects remained primary alongside the separate dependency defects.

## Historical outcome and the remaining loss

**The first candidate did not pass the historical criterion.** The [72 original votes](../../tests/scenarios/results/r1_unittest_20261227/votes.jsonl) are retained unchanged. In MarkupSafe the baseline claimed escape_silent on each seed. At 3ac7bd4 both votes identified escape and retained escape_silent as a secondary symptom. The original and control returns are attached to each symptom. No edited function was demoted. The two distlib defects became repeatable ballot options, but neither was accepted on either seed. Historical hits rose from 0/6 to 2/6.

Turns 62 and 71 show why a successful replay alone was insufficient. The compact ensure_slash comparison omitted the test that established its requirement. The path_to_cache_dir call used a default argument, so it lacked an independent literal witness. Its fallback printed a truncated assertion as the expected value. Both votes deferred to the implementation or questioned the contract. This motivated a second change and a separately committed follow-up protocol.

| First study | Primary hits | Claims | Tokens | Packet preparation, s | Client time, s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Independent before | 4/24 | 8 | 34,072 | 201.96 | 97.31 |
| Independent after | 20/24 | 20 | 34,923 | 213.38 | 92.90 |
| Historical before | 0/6 | 2 | 11,567 | 86.12 | 23.60 |
| Historical after | 2/6 | 2 | 12,899 | 88.91 | 27.19 |

All 72 attempts returned. Unknown IDs in turns 24, 33 and 34 became gaps, leaving independent votes intact. There were no unverified extra claims. Before sends k3s peaked at 56% CPU and 13% memory. Available host memory stayed at or above 18,506 MiB. There was at most one competing request, no waiting requests and no preemptions at the checks. The shared service and overlapping packet work make latency comparisons descriptive. Client time excludes preflight waits. No monetary price was available.

## Final candidate and separate confirmation

The final engine, 19e4610, carries the twice-observed unittest failure, test identifier, line, complete assertion, required literal and returned literal together. Omitting a Python default argument still prevents a standalone witness. It no longer removes the assertion's comparison. The guide treats the executed test as the contract for that input. The implementation cannot establish its own correctness. This guidance appears only on packets carrying the new evidence. Voting remains optional, including for uncertain rows.

The [follow-up registration](../../tests/scenarios/results/r1_unittest_contract_20261227/registration.json) was posted at 14:02:17 UTC+05 before the next send. Its SHA-256 is 31c88b9ccb995ffc13f0c413f2e55b8735455f74bb6774edb086fe2e40664ba9. The [second plan](../../tests/scenarios/results/r1_unittest_contract_20261227/plan.json) compares the same main baseline with the final engine on **eight different edits in four new controlled subjects**, using seeds 300017 and 300043. It repeats the identical historical snapshots separately. There is no direct estimate of the incremental effect of the wording alone. The first study's 20/24 result belongs to the intermediate engine. The second panel does not replace that result or qualify general R1.

| Follow-up | Primary hits | Claims | Tokens | Packet preparation, s | Client time, s |
| --- | ---: | ---: | ---: | ---: | ---: |
| Fresh before | 2/16 | 2 | 11,077 | 49.26 | 45.85 |
| Fresh final | 16/16 | 16 | 14,329 | 52.63 | 47.85 |
| Historical before | 0/6 | 2 | 11,606 | 77.60 | 24.23 |
| Historical final | 6/6 | 6 | 12,892 | 75.62 | 22.88 |

Both seeds retained the existing hit and gained seven on the fresh panel, including reverse operands, omitted defaults and significant spaces. The separately faulty heading wrapper stayed primary. Both historical votes confirmed ensure_slash, path_to_cache_dir and escape. Both kept escape_silent as a secondary symptom. No pristine snapshot produced a defect claim. No edited function was merged away. Both final [targeted gates](../../tests/scenarios/results/r1_unittest_contract_20261227/gates.jsonl) passed.

All [48 turns](../../tests/scenarios/results/r1_unittest_contract_20261227/votes.jsonl) returned, with no resends, timeouts or unverified extra claims. Some votes still contain gaps. In turns 40 and 45 Pi rejected a separate boundary sample while retaining both failing distlib assertions. At send time k3s peaked at 41% CPU and 12% memory with at least 22,566 MiB of available host memory. There were no running or waiting inference requests or preemptions at those checks.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py` to independently recount the published ballots, interventions, denominators and costs without network access. The two private evidence archives additionally retain sealed packets, response receipts and offline verifiers for each pinned engine.
