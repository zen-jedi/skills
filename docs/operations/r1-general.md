# R1 on six held-out Python projects

**R1 did not qualify.** Blind review found six of 24 planted defects on both passes. No other target had a replayed defect option. Named review also fell below both thresholds. The opt-in ballot and released defaults are unchanged.

## Preregistration

The operator chat recorded [skills-r1-general-v1](../../tests/scenarios/results/r1_general_20261227/registration.json) at 00:30:05 UTC+05 on 27 December 2026, before the first send at 00:30:39. The SHA-256 of the registration file, including its final newline, is `c618b45da791cf5a07f35394b0f958bbf77964eebebc3d9d98cf5bb28d003131`. The chat provides the external timing reference. Local clocks and Git alone cannot establish the ordering.

The [plan](../../tests/scenarios/results/r1_general_20261227/plan.json) binds engine `c94fb869c1d10f87599b1ac331b8bf89d86600e3`, source revisions, edits, oracle matrices, control cases, seeds, order, budgets and runner hashes. Two independent [conformance registrations](../../tests/scenarios/results/r1_general_20261227/cells.jsonl) set minimum recall at 85% and minimum precision at 90%. Full qualification requires the blind route to meet both thresholds, complete required coverage, verified explanations and independent human confirmation. Named review is diagnostic.

## Sample and controls

This is a convenience sample of six open-source projects absent from earlier project R1 cohorts. Previous small fixtures with Markdown behavior did not use this upstream Markdown tree. The sample tests recovery of planted regressions in existing code with the projects' own tests available. It does not estimate performance on naturally occurring bugs, other languages or unseen model training data.

| Project and pinned commit | Tag | Tracked files in snapshot | Functions changed |
| --- | --- | ---: | --- |
| [Click](https://github.com/pallets/click/tree/934813e4d421071a1b3db3973c02fe2721359a6e) | 8.1.8 | 147 | split_opt, join_options, make_default_short_help, measure_table |
| [Humanize](https://github.com/python-humanize/humanize/tree/073a00b4cae648cb79e494eefb0389f5b038ffce) | 4.11.0 | 80 | ordinal, apnumber, natural_list, naturalsize |
| [Markdown](https://github.com/Python-Markdown/markdown/tree/da03cd646d00a77786ae1e0bc79b01a5539852bc) | 3.7 | 498 | parseBoolValue, dequote, slugify, unique |
| [Packaging](https://github.com/pypa/packaging/tree/d8e3b31b734926ebbcaff654279f6855a73e052f) | 24.2 | 90 | canonicalize_name, parse_sdist_filename, _normalize_string, _parse_local_version |
| [Pygments](https://github.com/pygments/pygments/tree/cfca62e6e95136e48a255e8cbffb0bbe1d98456c) | 2.19.2 | 2,681 | get_choice_opt, get_bool_opt, get_list_opt, duplicates_removed |
| [sqlparse](https://github.com/andialbrecht/sqlparse/tree/ec0af5bf6345750d84274bc5c857d4a75b88619b) | 0.5.3 | 82 | split, parse, remove_quotes, split_unquoted_newlines |

Both snapshots kept the upstream tracked files and discarded Git history. Humanize also needed the version constant normally generated during packaging. Both copies received the same one-line constant at the [version path configured by Humanize](https://github.com/python-humanize/humanize/blob/073a00b4cae648cb79e494eefb0389f5b038ffce/pyproject.toml#L56). The other five clean tree hashes match upstream exactly. No test wrappers, labels or new tests were inserted into review subjects.

Each of 24 distinct functions has a one-line regression and an unaffected input. An external Python 3.14 oracle ran in a fresh network-isolated bubblewrap namespace against each clean tree, each single edit and the combined edits. All 48 original cases passed. Each single edit changed only its own result among eight cases. All four changes together reproduced the same four failures and preserved all four controls in each project. The matrices contain 288 evaluations. This establishes separation on the tested inputs only.

## Execution and scoring

Pi 1.10.0 ran once per slot with a fresh home, loopback only, no tools, extensions, sessions, project context or Ponytail. The relay checked the approved service, sole served model `deepseek-v4.1-flash` and vLLM 0.35.0 before every serial send. No independent weights revision was available. The client used temperature 0.2, top-p 1, thinking off, a 65,536-token context, a 2,048-token response cap and a 90-second HTTP timeout. The registered outer time budget was 180 seconds. No retries after send.

The [packet receipts](../../tests/scenarios/results/r1_general_20261227/packets.jsonl) separate the polyglot inventory (80 files) from sealed blind review (eight files, eight-second probe timeout, opt-in ballot v6). Version 5 remains the default. Blind review received the stock prompt for a history-free snapshot with no target list, diff or label file. Each seed used the same packet per snapshot. All 24 blind slots preceded the 12 named slots.

- Blind recall credits a replayed primary defect once per exact changed file and function, with a citation inside it. Any other claimed component, including one on a clean snapshot, counts against precision. Extra proposals, secondary symptoms and gaps receive no credit. A guarded observation on a clean target counts as control coverage, even when its input differs from the oracle's.
- Named review supplied shuffled IDs, functions, numbered code and expected behavior on the same combined edits. A defect vote needs the correct failing ID and the exact changed line. All defect votes count in precision. A working control needs a guarded vote on that ID. Missing votes stay in the denominators.
- Both routes use 24 unique regressions presented under seeds 271933 and 271979. Repetition measures stability on a fixed packet. It does not double the independent sample or measure discovery variance. The project is the natural cluster. Six purposively selected clusters do not justify a population confidence claim.

## Where the blind route lost defects

Both seeds localized the same six of 24 regressions. Replayed evidence covered 13 failing examples for those six functions. Deduplication by component kept multiple inputs for the same bug from inflating recall. The following counts are per project, before repeating the packets.

| Project | Defects in selected files / 4 | Functions with a defect option | Confirmed by each seed | Guarded on clean / 4 |
| --- | ---: | ---: | ---: | ---: |
| Click | 3 | 0 | 0 | 0 |
| Humanize | 4 | 4 | 4 | 4 |
| Markdown | 2 | 0 | 0 | 0 |
| Packaging | 4 | 1 | 1 | 2 |
| Pygments | 4 | 0 | 0 | 0 |
| sqlparse | 2 | 1 | 1 | 1 |
| **Total** | **19** | **6** | **6** | **7** |

Five defects lay outside the selected files. Thirteen more were in selected files without a corresponding replayed defect option. Every offered target received a primary vote. Even accepting every available defect option could recover only 25% of the planted functions. This identifies the stage of the loss. Aggregate diagnostics cannot establish one specific cause for every absent option.

- Pygments had 341 inventory entries left after 80 inspections on each snapshot. The blind packet nevertheless selected the file with all four edits and supplied no failing option for them. Simply increasing the inventory limit has no demonstrated benefit here.
- Markdown selected its [table-of-contents extension](https://github.com/Python-Markdown/markdown/blob/da03cd646d00a77786ae1e0bc79b01a5539852bc/markdown/extensions/toc.py) but exposed zero observations. The model recorded one explicit gap on each of its four turns. No unverified proposals or secondary symptoms entered the score.
- Packaging exposed passing examples for `parse_sdist_filename` with a single hyphen. They cannot disprove the failure of `red-hat-1.2.zip`, where splitting at the first hyphen sends an invalid version to the parser. A passing example covers that input only.

The six accepted components have concrete matching symptoms in the [replay receipts](../../tests/scenarios/results/r1_general_20261227/packets.jsonl). Packaging preserved uppercase letters instead of normalizing the name. sqlparse retained a closing quote. Humanize returned digits for nine, used the wrong suffix for thirteen, lost the comma in a three-item list and kept a unit boundary in bytes. These agree with the isolated edits and oracle results. Component localization alone cannot establish causal explanations on arbitrary projects. Independent human adjudication remains outstanding.

## Decision and cost

Both [adjudications](../../tests/scenarios/results/r1_general_20261227/gates.jsonl) recorded measured failures.

| Route | Hits / occurrences | Precision | Misses | Control coverage | Prompt + output tokens | Client seconds, sum / median |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Blind | 12/48 (25.0%) | 12/12 (100%) | 36 | 14/48 | 31,434 + 1,654 | 67.57 / 2.80 |
| Named | 32/48 (66.7%) | 32/43 (74.4%) | 16 | 44/48 | 17,312 + 698 | 30.08 / 2.56 |

Blind precision rests on just six distinct detected defects. No clean snapshot produced a defect claim. The named route found 16/24 on each seed, with 14 in common and 18 found at least once. Precision was 16/23 and 16/20. Of 16 misses, seven identified a failing case but cited the wrong line and nine marked failures as working. Four additional votes called working controls defective. For example, both seeds rejected the one-row Click table even though the regression needs a later shorter row. The two routes change the supplied evidence, controls and voting format together. Their difference cannot be attributed to a single change in model behavior.

The [36 turn receipts](../../tests/scenarios/results/r1_general_20261227/votes.jsonl) contain 36 distinct service response IDs stored as hashes. No invalid replies, missing named votes, timeouts or resubmissions occurred. Client times exclude load checks. Inference took 5.33 seconds blind and 3.09 seconds named within those totals. Separate inventory, blind packet and named packet preparation took 70.26, 287.21 and 15.02 seconds respectively. Some preparation overlapped the live run. Total model usage was 51,098 tokens. No monetary tariff was available.

At send time k3s peaked at 44% CPU and 12% memory, with at least 28,224 MiB of host memory available. Service metrics showed at most one existing request, no queue, no preemptions and less than 0.35% KV cache usage. The registered stops were 75% CPU, 80% memory, 8 GiB free memory, host load average of 48, more than one existing request, any queue or preemption and 10% KV usage.

## Recheck

Run `python -B -m pytest -q -p no:cacheprovider tests/scenarios/test_r1_general.py`. The [offline checks](../../tests/scenarios/test_r1_general.py) verify the external commitment, both registrations, single-edit isolation, packet pairing, raw votes, detected sets and gate totals. The operator retains raw envelopes, model receipts, expansions and the offline verifier in a private archive with SHA-256 `4ebdc3b5eca98cb1db0b9fab05448f1ee1ef7db4a10562e8b74b72cb6e1a0cba`.

The next investigation should trace the 13 in-file losses from test discovery through replay to option selection. The five out-of-file losses need separate analysis. Treat these snapshots as regression cases from now on. A future general qualification needs a new held-out sample.

The [follow-up replay study](r1-replay.md) checks all 13 in-file losses and reports fresh single-snapshot and reference-assisted results separately.

The [second general qualification](r1-general-v2.md) tests six new projects and audits each offered regression against single-edit trees.
