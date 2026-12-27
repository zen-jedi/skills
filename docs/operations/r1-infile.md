# Ten R1 misses inside selected files

**All ten were recovered with an explicit trusted reference. One was recovered on a single snapshot.** On four new projects, preservation found six of eight planted regressions on both seeds. A false claim increased on the first seed, so the preregistered improvement criterion failed. Single-snapshot review found none of the eight. R1 remains unqualified.

## Independent results

Every target file was selected by both engines. Each row uses 24 turns covering eight defects twice plus clean and neutral controls. The [votes](../../tests/scenarios/results/r1_infile_20261227/votes.jsonl) and [separate scores](../../tests/scenarios/results/r1_infile_20261227/gates.jsonl) retain the failures.

| Route | Hits / opportunities | Precision | Misses | False claims by seed | Gap notes | Tokens | Packet / client seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| One snapshot, before | 0/16 | 0/2 | 16 | 1, 1 | 26 | 25,124 | 105.57 / 42.26 |
| One snapshot, after | 0/16 | 0/2 | 16 | 1, 1 | 26 | 25,062 | 100.32 / 39.12 |
| Preservation, before | 0/16 | 0/3 | 16 | 1, 2 | 23 | 25,947 | 129.92 / 39.89 |
| Preservation, after | 12/16 | 12/15 | 4 | 2, 1 | 18 | 27,214 | 106.87 / 36.97 |

The candidate with a reference recovered both ItsDangerous conversions, both Requests changes, the hpack encoder threshold and the charset-normalizer binary fallback. Neither `decode_integer` on a multi-byte continuation nor `iana_name` on a hyphenated codec produced a defect option. All six detections repeated. Only eight of 32 control opportunities per route had a guarded target component. A missing claim does not prove correct behavior.

All off-target claims concern the unchanged Requests `from_key_val_list` doctest. The expected and actual `OrderedDict` strings differ in how they display the same mapping. The scorer charges this against precision on every occurrence. The reference routes each had three such votes overall. On the first seed the candidate gained one on the faulty tree. On the second seed it lost one on the neutral tree and one on the clean tree but gained one on the faulty tree. Even identical request hashes on the second neutral pair produced different votes. The data cannot isolate a causal effect of the patch on that vote. The per-seed rule still fails.

## Development cases

The historical replay uses one seed. Each route made 12 requests. All retained the five previously credited components and made zero clean claims. The earlier control run also accepted two Arrow rows omitted in the original study. Repeating a vote can change the end-to-end count.

| Route | Ten targets | All hits / 24 | Defect claims | Gap notes | Tokens | Packet / client seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| One snapshot, before | 0 | 7 | 7 | 2 | 24,801 | 325.24 / 33.12 |
| One snapshot, after | 1 | 8 | 8 | 2 | 24,775 | 351.70 / 31.33 |
| Preservation, before | 4 | 10 | 10 | 3 | 25,358 | 368.46 / 35.54 |
| Preservation, after | 10 | 17 | 17 | 2 | 25,610 | 333.28 / 30.46 |

The historical reference baseline offered 11 components and the candidate offered 17. The six additional target options account for six of the seven extra votes. The seventh came from a different decision on the already available Arrow `is_timestamp` assertion. The seven out-of-file targets remain missed.

| Original loss | Reproduced evidence | Earliest successful route in this study |
| --- | --- | --- |
| Arrow `get_locale` | Existing `test_custom_locale_subclass` at line 100 requires a non-null result for a mixed-case key. The call raised `ValueError`. | New single snapshot |
| Arrow `iso_to_gregorian` | Week 53 of 2004 changed a normal return to an exception. | New preservation |
| isort `normalize_line` | Normalizing `import*` stopped inserting a space. The original test module needs Hypothesis, unavailable in the isolated interpreter. Its collection gap remains. | New preservation |
| tqdm `disp_len` | A styled letter measured nine columns instead of one. | New preservation |
| tqdm `disp_trim` | Width zero returned one character. | Existing preservation |
| urllib3 `to_bytes`, `to_str` | An explicit Latin-1 codec yielded UTF-8 bytes or a decoding error. The previous guards used inputs that did not distinguish the codecs. | New preservation |
| wheel `safe_extra`, `safe_name`, `normalize` | Uppercase survived conversion, a period was lost or an underscore became a hyphen. | Existing preservation |

After voting, the [single-edit audit](../../tests/scenarios/results/r1_infile_20261227/causes.json) repeated each credited target witness on the clean tree and each of its project's edits separately. In 68 runs across ten historical and six fresh components, only the corresponding edit triggered each discrepancy. Arrow used its cited pytest node. The other 15 checks used their exact literal calls. The audit changed no scores.

## What is being compared

The [second general study](r1-general-v2.md) selected files containing 17 of 24 planted regressions. Seven components had replayable defect options. This follow-up targets the other ten. It keeps the original upstream tests, paths, edits and snapshot hashes. The seven components outside selected files and two Arrow voting abstentions remain separate questions.

The [v6 observer](../../profiles/python-public-api/pytest_probe.py) now follows direct `is` and `is not` assertions against `None`, `True` and `False` in an already paired test file. It checks the invoked definition, the exact test frame and whether the returned literal violates the assertion or the call itself raises. A passing unrelated assertion, a nested call or a later failure cannot supply this evidence. Static ranking and the released v5 ballot are unchanged.

The second comparison uses an **explicit preservation contract** on both engines. Run the following only when the reference is trusted and preserving its observed behavior is intended. Use a fresh seal path outside the checkout.

```sh
python -B scripts/lcb.py --repo . review packet --ref HEAD --ballot-version 6 \
  --budget 8 --timeout 8 --preserve-behavior-from "$BASE_SHA" --seal "$SEAL"
```

Omitting `--preserve-behavior-from` leaves review on one snapshot. With that option, the [comparator](../../scripts/lib/review_preservation.py) draws small inputs from literal string operations and integer thresholds in the reference definition, plus text with terminal escapes, binary inputs and nondefault codecs. Up to twelve slots within the existing 48 per function go to these inputs. The module batch limit is 512. The [isolated worker](../../scripts/lib/review_intervention.py) can compare bounded, exact built-in bytes, including inside supported tuples. Opaque returns establish only normal completion. A normal reference return must change and the exact call must reproduce independently in fresh namespaces on both sides. A reference exception is insufficient.

This is a finite search. Reserving slots can displace a generic probe. A changed result establishes a compatibility difference under the supplied contract. It cannot determine whether the change was intentional.

## Protocol and sample

The operator posted [skills-r1-infile-v1](../../tests/scenarios/results/r1_infile_20261227/registration.json) in the chat at 17:30:50 UTC+05 on 27 December 2026, before the first request at 17:31:27. The SHA-256 is `5f433c15e1043b90ad395bb223aaa43602a3f4c72c57ff3fd52a23567520f8b3`. The external timing evidence is in that chat. The [plan](../../tests/scenarios/results/r1_infile_20261227/plan.json) pins base `edc505f`, candidate `e0ebbb7`, manifests, scoring, inputs, scripts, budgets and order.

| New release | Affected functions |
| --- | --- |
| [charset-normalizer 3.4.1](https://github.com/jawah/charset_normalizer/tree/ffdf7f5f08beb0ceb92dc0637e97382ba27cecfa) | `identify_sig_or_bom`, `iana_name` |
| [hpack 4.1.0](https://github.com/python-hyper/hpack/tree/d78d4cb826f9a46ea0e460b2d18708e892becf2c) | `encode_integer`, `decode_integer` |
| [ItsDangerous 2.2.0](https://github.com/pallets/itsdangerous/tree/096c8d42545d3b68ea21a4f890fb2b2d8979c0bd) | `want_bytes`, `int_to_bytes` |
| [Requests 2.31.0](https://github.com/psf/requests/tree/147c8511ddbfa5e8f71bbf5c18ede0c4ceb3bba4) | `guess_json_utf`, `to_native_string` |

These four releases were selected before review for relevant boundary and conversion behavior. The cohort excludes the recorded prior projects. During intake Requests 2.32.3 needed a host certificate bundle when importing in isolation. Version 2.31.0 ran without changing the sandbox. No substitutions followed registration.

Each project supplies two one-line regressions and two unaffected inputs. The external oracle ran four inputs on five trees per project. All 80 results matched. Each individual edit changed only its own case. Both changes persisted together. The original and neutral trees gave identical answers on all four inputs. Neutral trees add a `pass` inside each targeted function, changing the AST without changing the contract. The test files are unchanged. Git history is stripped. Only the reference routes receive the explicit clean commit.

The [eight registrations](../../tests/scenarios/results/r1_infile_20261227/cells.jsonl) separate cohort, engine and reference mode. The first 96 slots cover new projects on clean, faulty and neutral trees, using seeds 631099 and 631103. The last 48 use historical clean and faulty trees and seed 581029. Shuffle seed 631087 randomizes paired order. Each seed reuses the same [sealed inputs](../../tests/scenarios/results/r1_infile_20261227/packets.jsonl) for its route. There are eight distinct fresh faults clustered in four projects. Repeated votes measure consistency.

Stock v6 uses eight modules, eight seconds per probe and, when requested, an extra eight seconds per module for preservation. Only a replayed primary defect in the correct function and span earns credit. Other defect claims count against precision, including claims on clean and neutral trees. Abstentions and invalid answers cannot shrink the denominator. The fresh improvement criterion requires more hits on **each** seed, all earlier hits retained, no extra false claims, no false demotions and no missing slots. Historical recovery requires all ten accepted and individually supported in one route, retention of the five prior hits and zero false claims on clean trees. The general thresholds of 85% recall and 90% precision are descriptive here. This targeted sample cannot qualify R1.

## Cost, isolation and verification

The run used 203,891 tokens across 144 distinct service responses and 96 packets. No resubmissions, invalid responses, missing slots, unverified additions, secondary demotions or probe timeouts were recorded. Gap notes are model statements and can include empty ballots. The totals above separate preparation from client time and exclude waiting for load checks. Host contention interrupted the sequence, so the timing differences do not establish a speedup. No monetary tariff was available.

Pi 1.12.0 ran in fresh bubblewrap namespaces with no Ponytail, extensions, tools, prior sessions or direct network. A relay checked the corporate endpoint, health, served ID `deepseek-v4.1-flash` and vLLM 0.35.0 before requests. Weights were not independently attested. Temperature was 0.2, top-p 1, thinking off, context 65,536, output capped at 2,048 tokens, transport timeout 90 s and outer timeout 180 s.

Packet preparation paused above the registered load thresholds. At send checks k3s peaked at 44% CPU and 12% memory. The host had at least 10,976 MiB available and the highest one-minute load was 41.72. At most one existing request was running. There was no waiting request or preemption and KV usage stayed below 2.31%.

Run `python -B -m pytest -q -p no:cacheprovider tests/unit/test_review_infile.py tests/scenarios/test_r1_replay.py` for the [implementation regressions](../../tests/unit/test_review_infile.py) and [offline accounting](../../tests/scenarios/test_r1_replay.py). The private archive has SHA-256 `bf88025da4dfc31ba616aa0d683424517c056e0891b8974b0f4114851225c098`. After extraction, run `python3 -I -B verify.py` or supply the two pinned engine checkouts, baseline first, to regenerate prompts and expand all replies.
