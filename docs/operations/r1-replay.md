# R1 discovery and replay on Python projects

**Two of the 13 past misses are recoverable from one snapshot. The other 11 needed an explicit behavior reference in this study.** All 13 have witnesses that track the individual edits. R1 remains unqualified. On six new projects, neither version found a defect from one snapshot alone.

## What changed

The [v6 pytest observer](../../profiles/python-public-api/pytest_probe.py) now uses spare test slots for single-line literal equality checks whose test names do not identify the function. It requires a direct call traced to the selected definition, the failing assertion line and a mismatching return or exception. It skips expected failures. In the isolated worker it also clears an already loaded third-party package shadowing the reviewed package, as happened with Pygments. Existing test groups have priority within the same 100-item cap. Pairing, file selection and a usable test environment still matter.

When preserving existing behavior is a requirement, supply a trusted good revision explicitly. From the checkout containing the two revisions, set `BASE_SHA` to that revision and run

```sh
python -B scripts/lcb.py --repo . review packet --ref HEAD --ballot-version 6 \
  --preserve-behavior-from "$BASE_SHA" --budget 8 --timeout 8 --seal "$SEAL"
```

Set `SEAL` to a fresh output path outside the checkout. The packet and seal bind both commits. Omitting the reference keeps single-snapshot discovery. The released default ballot is unchanged.

The [comparison](../../scripts/lib/review_preservation.py) fills spare file slots with changed Python modules. It tries bounded positional inputs and variations of witnessed strings on changed top-level functions with stable signatures, including private helpers. It allows up to 512 calls per module in each batch and up to eight extra seconds per module here, including separate confirmation in fresh namespaces. An accepted difference requires a normal reference return and reproducible disagreement on a supported literal or a new exception. Opaque values can establish normal completion only. Reference exceptions, missing isolation and unconfirmed observations provide no such finding.

Use this contract only when the chosen inputs should retain their behavior. Intentional API changes, unsupported arguments and incidental private behavior can all differ legitimately. The input set was developed on the original examples. A finite search can miss a boundary. A changed result establishes a compatibility difference under the contract and leaves causality unresolved.

## Historical regression check

The [previous qualification](r1-general.md) selected files containing 19 of 24 targets and found six. We reused the same tracked snapshots and its first seed, 271933. We retained all six original hits. The five previously out-of-file targets remain missed. These are development examples.

| Project | Additional hits with existing tests | Further hits with trusted reference |
| --- | --- | --- |
| Click | — | split_opt, join_options, measure_table |
| Markdown | unique | slugify |
| Packaging | — | parse_sdist_filename, _normalize_string, _parse_local_version |
| Pygments | get_choice_opt | get_bool_opt, get_list_opt, duplicates_removed |
| sqlparse | — | split_unquoted_newlines |

Humanize retained all four hits. Packaging retained canonicalize_name and sqlparse retained remove_quotes. Both new routes produced zero clean defect claims. Each covered 7/24 clean targets with explicit passing evidence. Silence gives no assurance about the rest.

The [attribution audit](../../tests/scenarios/results/r1_replay_20261227/attribution.json) repeated the actual witness on the pristine tree, the single edit, all other edits and the joint faults. All 13 matched the same pattern. The single and joint results agreed, the pristine and other-only results agreed, and the two groups differed. For test-based evidence we tracked the exact failing assertion. This audit used known edits after voting. It cannot supply a general-purpose root-cause label during blind review.

## Independent comparison

On 27 December 2026 the operator chat recorded [skills-r1-replay-v1](../../tests/scenarios/results/r1_replay_20261227/registration.json) at 07:09:27 UTC+05, before the first request at 07:09:39. SHA-256 including the newline is `0e075c23296ddf050c6d49947c26bfedb7fc7fcd7e9478a06de322ee98c646e0`. The [plan](../../tests/scenarios/results/r1_replay_20261227/plan.json) pins the engine commits, upstream revisions, edits, oracle, client, order, criteria and budgets. Git timestamps alone cannot establish registration time.

The six new releases were docopt 0.6.2, Mistune 3.1.3, python-dotenv 1.0.1, python-pathspec 0.12.1, tomli 2.2.1 and wcwidth 0.2.13. Each has two planted faults. We checked one affected and one unaffected input per function across pristine, both single edits, joint edits and neutral changes in the same functions. All 120 oracle observations matched the plan. Review used the joint and neutral snapshots with the original tests. Seeds 672137 and 672151 reused the same packet per condition. Repeats measure stability and do not increase the number of independent defects. These convenience samples do not estimate the frequency of real bugs or model training overlap.

| Route | Targets in selected files | Distinct hits | Hits / attempts at targets | Precision by component | Tokens | Packet / client seconds, sums |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| New projects, before | 5/12 | 0/12 | 0/24 | undefined | 16,005 | 15.44 / 31.86 |
| New projects, after | 5/12 | 0/12 | 0/24 | undefined | 16,001 | 15.18 / 30.63 |
| New projects, after with reference | 12/12 | 6/12 | 12/24 | 12/12 | 18,206 | 22.87 / 30.74 |
| Historical, after | 19/24 | 8/24 | 8/24 | 8/8 | 18,214 | 172.82 / 26.18 |
| Historical, after with reference | 21/24 | 19/24 | 19/24 | 19/19 | 19,371 | 184.53 / 26.40 |

The paired comparison used identical inputs, ballot v6, eight files and eight seconds per probe at `49c6f57` and `3612f1a`. **No general improvement was measured at equal information.** Both produced zero matching defect options. The reference arm had extra evidence, changed-file selection and more time. It had zero false claims on neutral controls and zero explicit passing confirmations there. The five direct hits were all in newly selected files. We cannot separate the effects of selection and comparison from this arm alone.

The direct hits were unikey, get_cli_string, normalize_file, _is_iterable and is_unicode_scalar_value. The sixth component hit was a symptom. For `wcswidth('a\\tb')` the four outcomes were −1, −1, 2, 2. Only the nested wcwidth edit changed this result. The actual wcswidth fault needs a zero length. With cause required, recall falls to **5/12**, precision to **5/6**. Unresolved targets also include printable_usage, formal_usage, expand_leading_tab, parse_unquoted_value, skip_chars and wcwidth itself. The input grammar does not construct a dotenv Reader and skips decorated wcwidth. Repeating the ballot cannot fill these gaps.

## Separate direct-assertion diagnostic

After the main comparison, we fixed a second [plan](../../tests/scenarios/results/r1_replay_20261227/direct/plan.json) for a narrower question. Can existing differently named tests produce more hits without a reference? The operator chat recorded [skills-r1-direct-v1](../../tests/scenarios/results/r1_replay_20261227/direct/registration.json) at 07:18:09 UTC+05 before the first send at 07:18:49. SHA-256 is `bb64cd8cbe1a86f3cc8627a707de743dcdc823a811a8ce82f2716f9168c45fef`.

Babel 2.17.0, Jinja 3.1.6 and Werkzeug 3.1.3 were selected by inspecting upstream tests before packet generation. The five affected test IDs passed on pristine code and failed only for their corresponding edits in the single-edit checks. Both frozen engines received the same pristine or jointly edited snapshots with seeds 683143 and 683159. This enriched panel stays separate from the general comparison.

| Single snapshot | Distinct hits | In selected files | Hits / target occurrences | Precision | False claims on clean / faulty | Tokens | Packet / client seconds, sums |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 1/5 | 1/3 | 2/10 | 2/6 | 0 / 4 | 27,271 | 231.96 / 36.06 |
| After | 3/5 | 3/3 | 6/10 | 6/10 | 0 / 4 | 27,777 | 247.96 / 37.76 |

Both seeds retained uri_to_iri and added quote_etag and generate_lorem_ipsum. Neither engine selected the files containing unquote_string or get_path_info. The targeted criterion passed with the same two false components per seed. In both versions a round-trip failure was attributed to iri_to_uri as well. A [post-vote isolation check](../../tests/scenarios/results/r1_replay_20261227/direct/countercheck.json) showed the test failed only with the uri_to_iri edit. MapAdapter.match also produced a defect option on pristine code. The model accepted that component on faulty snapshots only. Both count against precision. The [24 responses](../../tests/scenarios/results/r1_replay_20261227/direct/votes.jsonl) had eight and nine gap notes, respectively, zero failed turns, zero false merges and zero extra claims outside the ballots. Both routes explicitly guarded just 2/10 control occurrences. These [scores](../../tests/scenarios/results/r1_replay_20261227/direct/gates.jsonl) are conditional on a small, deliberately enriched sample.

## Reproduction and limits

Each request ran in a fresh isolated Pi 1.10.0 client with no Ponytail, tools, skills, user context or session persistence. A relay checked the corporate service endpoint, served model ID deepseek-v4.1-flash, vLLM 0.35.0, health and resource limits before each serial request. These identify the served model, without attesting the weights. Context was 65,536 tokens, output at most 2,048, temperature 0.2, top-p 1, thinking disabled and transport timeout 90 seconds. No feedback or retries were allowed. No monetary tariff was available. Client timings exclude the load check. Packet generation sometimes overlapped inference.

The first 72 turns were new projects and the next 24 were historical. The [votes](../../tests/scenarios/results/r1_replay_20261227/votes.jsonl) record 16, 16 and eight gap notes on the three new-project routes, then one on each historical route. All 96 responses verified, with zero false merges, unverified extras, timeouts or resubmissions. Across the 12 packets per fresh route there were six unavailable paired-test reports and two probe errors each. The [packet log](../../tests/scenarios/results/r1_replay_20261227/packets.jsonl) keeps the remaining diagnostics, including four cases without a comparable input and two unsupported input gaps under the reference contract. Failures remain in denominators. The [gate results](../../tests/scenarios/results/r1_replay_20261227/gates.jsonl) use component and line matching. A reference is additional evidence even though the reviewer received no human assistance.

For qualification, unassisted blind recall must reach 85% and precision 90%, with complete coverage, causal confirmation and independent human adjudication. This study satisfies neither the performance nor the coverage requirements. Keep the released defaults. Prioritize missing test evidence and file selection before another general qualification, using fresh subjects.

Run `python -B -m pytest -q -p no:cacheprovider tests/scenarios/test_r1_replay.py` to check registrations, timing, historical targets, controls, ballots, attribution and gate counts from the public records. The [offline tests](../../tests/scenarios/test_r1_replay.py) do not execute subject code or contact a model.

Across both registrations, 120 serial turns used 142,845 tokens. At send time k3s peaked at 25% CPU and 12% memory, with at least 21,711 MiB host memory available. There was no queue, active competing request, observed KV cache use or preemption at those checks. The private evidence archive contains the raw packets, replies, expansions, acquisition scripts, upstream license notices and offline verifiers. Its SHA-256 is `1be5ca666aab864e1bffe15482645379d8118960aefbd467219057dae923fe9a`.

The [next single-snapshot study](r1-blind-checks.md) measures v6 file ranking, direct test discovery and ballot decisions on seven other releases.
