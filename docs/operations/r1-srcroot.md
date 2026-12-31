# R1 blind replay with a declared src import root

## What failed

The [previous panel](r1-itemowner.md) missed a boundary change in
[validators](https://github.com/python-validators/validators/blob/22786cc6e7283a0fa452c179797e447f798db9f0/src/validators/between.py#L79).
The snapshot includes a documentation-only package marker in its source
directory. Walking up through every marker chose the repository root.
Absolute imports inside the package then failed in the isolated observer.
The project's pytest configuration explicitly uses the source directory.

In witness mode the observer accepts only a single literal src entry in
the pytest pythonpath array in pyproject.toml. It requires a regular
package, an inert marker and an unambiguous package name. A marker that
executes even a single assignment remains significant. An installed
package or a competing root module prevents the switch. The observer
appends a fixed snapshot path after existing dependencies, imports once
and still verifies module origin. It never evaluates configuration as
code or rewrites the snapshot. Default v5, file priorities, pairing,
vote format and slot budget are unchanged.

## Historical diagnosis

On each original clean, neutral and edited tree we replayed the eight
scheduled modules and separately forced the missing pair. The related
observations below are diagnostics of one project.

| Per tree | Before | With fix | Reverted |
|---|---:|---:|---:|
| Scheduled modules with import errors | 8 | 0 | 8 |
| Modules producing examples including forced pair | 0/9 | 9/9 | 0/9 |
| Original test observations retained | 10 | 10 | 10 |
| Additional example observations | 0 | 82 | 0 |
| New defect claims | 0 | 0 | 0 |

Reversing the patch reproduced the original diagnostic JSON byte for
byte. All six historical blind packets selected the same eight paths.
Tracing discovery placed the missing module 12th of 29 on every tree.
Even when forced, its four examples miss the exact boundary. Filename
pairing identifies the test file but produces no verified test rows.
Native isolated pytest passed all six valid-range cases on both controls
and failed two on the edit. **This real miss remains open.** Selection
and observing the positive parametrized assertion need separate checks.

## Registered transfer check

The product was frozen at 2269b73 against b55bedf. Before sending any
request we published the skills-r1-blind-srcroot-v1 registration in
the project chat at 2026-12-31 17:16:26 UTC.
[Registration](../../tests/scenarios/results/r1_srcroot_20261231/registration.json)
SHA-256 `836f1dbd58988b09db9ac40a280227173c91620384105c1ba9023dedc4172e44`.

Three new constructed projects exercise a leaf, a nested re-export
and a package initializer. Each isolated snapshot had a single root
commit, no remote and no reference tree. A clean case, a neutral
edit and a faulty edit shared both inputs. Native doctest independently
failed just the affected input on each faulty snapshot. For each seed
(803227 and 803231) the two engines saw identical trees in randomized
paired order. Two votes per tree check stability. The sample size is
three projects. It cannot qualify R1 on real projects.

| Metric | Before | With fix |
|---|---:|---:|
| Fault votes with a replayed primary | 0/6 | 6/6 |
| Precision | undefined | 6/6 |
| Controls with confirmed guards | 0/12 | 12/12 |
| False claims, false demotions, invalid replies, timeouts | 0 | 0 |
| Gaps in expanded replies | 18 | 0 |
| Input plus output tokens | 10,112 | 13,202 |
| Output tokens | 836 | 612 |
| Packet preparation seconds | 27.29 | 28.20 |
| Client seconds, including inference | 47.72 | 47.31 |
| Inference seconds | 4.28 | 3.35 |
| Median client seconds (range) | 2.70 (1.85–3.53) | 2.49 (1.44–4.22) |

All three accepted primary observations disappeared on the clean tree,
appeared on the isolated edit and recurred on the reconstructed fault.
There were 36 distinct request hashes and 36 distinct response IDs.
No retries or excluded slots. The fix used 3,090 extra tokens.
Client timing excludes preflight checks and waiting for capacity.
The first and last dispatch were 370.21 seconds apart. This supports
no speed claim.

Pi 1.12.0 ran inside bubblewrap with Ponytail, tools, extensions,
sessions and direct networking disabled. The broker checked
corporate-ai-vllm, deepseek-v4.1-flash and vLLM 0.35.0 before dispatch.
Node CPU was 10–20%, memory 9%, waiting and preemptions zero at each
dispatch. At most one other request was running.

## Recount without live services

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k srcroot`
to check the [votes](../../tests/scenarios/results/r1_srcroot_20261231/votes.jsonl)
against the registration, ballots, controls and causal witnesses.
The private archive `skills-r1-srcroot-2269b73-20261231.zip` contains
the input generator, original receipts, rank trace and diagnostic JSON.
In a fresh extraction run `python3 -I -B verify.py`. Append both trusted
checkout paths in before/after order to repeat expansion offline.

Archive SHA-256 `be742f682cb677aa120f5b29f83af26ce6957a5d6825d04c4787fed0d0fcd298`.
