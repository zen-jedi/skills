# R1 blind replay of positive pytest assertions

## A missing call and a separate file-selection miss

The [previous diagnostic](r1-srcroot.md) restored the import root in
[validators](https://github.com/python-validators/validators/blob/22786cc6e7283a0fa452c179797e447f798db9f0/tests/test_between.py#L22).
The actual test contains a docstring and a bare assertion on a single
call with keyword arguments. Its name does not identify the API.
The source accepts positional-only and keyword-only arguments. A
decorator in a different module turns a false result into an object.

In the native isolated pytest trace, both equal-boundary cases on the
edited tree returned False in the original function. The wrapper
returned an error object. The assertion at line 22 called that object's
truth method, which returned False. Both test IDs failed. Neither
control failed. All four documented examples passed on every tree.

| Forced pair | Successful test rows | Failing test rows | Documented observations |
|---|---:|---:|---:|
| Before, each tree | 0 | 0 | 4 |
| Candidate, clean | 6 | 0 | 4 |
| Candidate, neutral | 6 | 0 | 4 |
| Candidate, edited | 4 | 2 | 4 |
| Reverted, each tree | 0 | 0 | 4 |

Reversing the patch reproduced the original diagnostic JSON byte for
byte. The same six native test IDs ran in each forced pair. These are
related observations in one historical project. No additional model
votes were collected for that project.

**The blind miss remains open.** Discovery ranks the module 12th of
29 eligible files with eight slots. The order is unchanged on all three
trees. The eighth file has two example owners and the missed file has
one. Seeing a failing forced pair is insufficient to justify eviction.

## Evidence requirements and counterexamples

The extended observer admits a direct positive assertion with one
pytest parameter marker and no extra statement beyond an optional
docstring. It checks that the collected test object is the real binding,
that the input objects match, and that the actual function frame matches
the source path, first line, name and definition. The predicate must
return a boolean. A single decorated call must forward the supplied
arguments to that function. The observer accepts a direct forwarded
return or a conditional on the forwarded result with a literal true
branch. For a false result wrapped in an object, the test itself must
call the object's own truth method and observe False. The observer
does not evaluate that object again or use its printed representation.

A defect also needs an assertion failure ending at the same test frame
and line, and matching isolated replays. Replaced arguments, an ignored
or repeated call, an inverted result, a truth method that raises,
skipped or expected failures and substituted functions cannot establish
that chain. Unrecognized wrappers and implicit truth conversions can
still leave gaps. Test names alone never authorize credit.

New items use spare slots under the existing 100-item limit. The first
prototype (208c99d) kept the file schedule but displaced four earlier
controls on each historical ballot. The correction (8662d5c) reserves
the old rows before admitting new predicate evidence under the existing
16-defect and 28-control limits. Full and near-full tests exercise both
limits. The three original ballot objects are now identical to their
archived counterparts, including all 28 controls each. Diagnostics of
observations outside the packet may differ. The default v5 is unchanged.

## Paired transfer check

The three new constructed projects were fixed after the observer change.
The ballot correction used the historical counterexample. Only native
pytest had run on the new cases before the final product freeze. Their
single edits independently failed exactly one of two tests each.
Both clean and neutral versions passed both cases. The projects cover
a direct predicate, a forwarding decorator and a truth proxy whose
answer would change if called twice.

At 2026-12-31 18:33:31 UTC we published the digest of
[skills-r1-blind-predicate-v1](../../tests/scenarios/results/r1_predicate_20261231/registration.json)
in the project chat before any model submission.
SHA-256 `2e75659ff0d443d233818a3910199b165e8719be32da8b72ea9f404b6ef79da2`.

Both arms used the same nine single-root snapshots, with no history,
remote, reference tree or grading key. Each seed (916879 and 916887)
used paired, shuffled order. Repeated votes measure stability. There
are only three independent constructed projects, so this cannot
establish general R1 qualification.

| Metric | Before | With fix |
|---|---:|---:|
| Fault votes with a replayed primary | 0/6 | 6/6 |
| Misses | 6 | 0 |
| Precision | undefined | 6/6 |
| Controls with confirmed guards | 0/12 | 12/12 |
| False claims, demotions, refusals, invalid replies or timeouts | 0 | 0 |
| Gaps in expanded replies | 18 | 0 |
| Total tokens | 10,103 | 13,526 |
| Output tokens | 833 | 582 |
| Preparation seconds | 20.86 | 28.12 |
| Client seconds including inference | 29.76 | 31.72 |
| Median client seconds (range) | 1.32 (1.10–2.86) | 1.40 (0.97–3.08) |
| Inference seconds | 3.90 | 3.11 |

File selection was identical in both arms. Each new defect vote
matched the failing native item. All three endorsed observations were
absent on clean, present after the isolated edit and present on the
reconstructed fault. The two seeds agreed. Requests and responses
each had 36 distinct IDs, without retries. The improvement cost
3,423 tokens and 7.26 seconds of preparation. Client times exclude
waiting for capacity and preflight checks. Dispatches spanned 229.19
seconds on a shared host.

Pi 1.12.0 ran in bubblewrap without Ponytail, tools, extensions, sessions
or direct network access. At dispatch the broker verified
corporate-ai-vllm, deepseek-v4.1-flash and vLLM 0.35.0. Node CPU
was 4–11%, memory 9%, and queue and preemption counts were zero.

## Independent check

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k predicate`
to recount the [registered votes](../../tests/scenarios/results/r1_predicate_20261231/votes.jsonl).
The private archive `skills-r1-predicate-8662d5c-20261231.zip` contains
the generator, original responses, isolated trace, prior and rejected
ballots, final packets, individual witnesses and rank data.
Run `python3 -I -B verify.py` in a clean extraction. Append absolute
paths to trusted checkouts of 0ce9475e and 8662d5c in that order to
repeat expansion without model access.

Archive SHA-256 `6ad516715f5d3debdd7559f6571099f656bf1b0506f2f20616ca2f7331a86709`.
