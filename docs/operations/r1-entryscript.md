# Blind R1 and independent examples in a test script

## Why the second failure is easy to miss

[Votes 21 and 70](../../tests/scenarios/results/r1_propagation_20261231/votes.jsonl)
missed both locally injected changes in [python-casefy](https://github.com/dmlls/python-casefy/tree/67bb475557bb9a436a8dd8232c570d89e8205d1b).
The import graph resolved the calls through the package. Pytest collected
no tests. The [script](https://github.com/dmlls/python-casefy/blob/67bb475557bb9a436a8dd8232c570d89e8205d1b/tests/test_casefy.py#L13-L213)
calls its own entry point. Forcing the old pair on five trees still
gave no observations.

Two native traces per tree, taken outside review, showed 158 assertions
on the clean and neutral trees. Of 153 statically recognized direct
checks, numbers 54 and 112 exercise the edited functions. The first
32 would miss both. Each edit alone stopped execution at its own
assertion, line 81 for `constcase` or 156 for `sentencecase`. With both
edits the program stopped on line 81. **Line 156 did not run on that
tree in the native script.** Its evidence comes from a separate
invocation of the public function with the literal argument. The
[earlier intervention](r1-propagation.md) recorded unchanged input
and output at the common dependency on all five trees.

## What counts as evidence

Only blind v6 can use this fallback. A test file must declare a
single undecorated parameterless function, launch it directly in a
main guard and contain straight-line literal checks. Discovery uses
the same parser as replay. Both equality directions are eligible.
A flat script with a recognized repository-root path bootstrap may
qualify. The code resolves imports against the loaded snapshot,
checks object identity and the source location, and never executes
that bootstrap, the entry point or a test command to obtain the
script observations. The original suite may still be run separately
by a benchmark to check its outcome.

An owner gets its first eligible example in a fresh interpreter.
The cap is 32 owners per slot, in sorted owner order, sharing the
existing deadline. Other examples are recorded as omitted. Exceptions,
unresolved owners and mismatched return types cannot create defects.
The ordinary replay rule requires identical observations twice.
The ballot explicitly describes the isolated call. This does not
establish whole-script behavior, reachability after an assertion
failure, or the behavior of APIs that need earlier setup. The
[tests](../../tests/unit/test_review_entry_scripts.py) cover aliases,
substitution, unreachable code, cache reuse, reference mode, separate
state, the deadline and ordinary test priority.

The new script path sampled 12 of the 13 historical functions.
`separatorcase` requires a keyword argument, outside the supported
call shape. The 12 examples leave 146 assertions outside replay.
The released ballot and shared test classification are unchanged.

## Registered comparison

The [plan](../../tests/scenarios/results/r1_entryscript_20261231/plan.json)
for `skills-r1-blind-entryscript-v1` was registered in the agreed
chat at `2026-12-31T11:09:05+05:00`. Registration SHA-256
`6428fc3f5b68be78aced0b9a988122fbdf49d81183723f02501af0fd6d74a156`.
The candidate was frozen before selecting new subjects. Both engines
(`ff0b803`, `330177f`) saw identical single-root inputs without a
reference, remote, history, patch or grading key. Each subject had a
clean tree, an edit and a neutral tree. The historical fault combined
two independent edits. Each fresh fault changed one function. The
96 shuffled submissions paired the engines on two seeds for fresh
subjects and four for history. Seeds measure vote stability. There
are only seven independent subjects.

| Subjects | Hits / edited functions across votes | Hits / primary claims | Explicit guards / controls |
| --- | --- | --- | --- |
|  python-casefy | 0/8 → 8/8 | undefined → 8/8 | 0/16 → 16/16 |
|  Public | 2/6 → 2/6 | 2/6 → 2/6 | 4/12 → 4/12 |
|  Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
|  Fresh | 4/12 → 8/12 | 4/8 → 8/12 | 8/24 → 16/24 |

The historical case meets its local criteria. Each of the four
candidate votes endorsed both edits with no claim on either control.
Applying just the first edit reproduced only the first mismatch.
Applying just the second reproduced only the second. Both disappeared
without the edits. No paired hit was lost. No new unmatched primary,
false demotion, unverified extra, missing reply or rejected ballot
appeared. All scored hits had a matching single-change witness.
There were nine probe errors per version, six in the broader CS50P
selection and three in toml. Neither version recorded a probe timeout
or a failed replay.

General qualification fails. The registered thresholds require 85%
recall and 90% precision separately on public and fresh tasks. Both
public measures stayed at 2/6. Both pooled measures ended at 8/12.
The four unmatched claims per version are repeated observations of
one pre-existing control failure. Empty ballots provide no evidence
of correctness. The gap counts also include disputes about truncated
observations on other functions.

### Receipt correction

The registered witness script reused the variable holding accepted
behaviors for a map of file owners. Its final `endorsed` flag is
therefore wrong on six records. We retained the [original labels](../../tests/scenarios/results/r1_entryscript_20261231/causes.json)
and added a separate [receipt audit](../../tests/scenarios/results/r1_entryscript_20261231/endorsements.json).
The offline checker matches component, source line, status and complete
behavior to the original expanded replies. The public test checks the
slots against the exported component, line and status. No resubmission,
change of denominator, edit to recorded interventions or reclassification
was needed. The vote totals above come directly from the recorded
decisions, independent of that flag.

### Public regression checks

We did not find a second eligible real script with the same structure
in the inspected sample. The three new public tasks test regressions.
They cannot establish transfer of this new mechanism to another
real project. All edits were introduced locally. Original native
checks were chosen before voting. Extra diagnostic checks below are
outside scoring and do not remove failures from the totals.

- [CS50P](https://github.com/Mokshit-13/CS50P/blob/e16980fd7d01a3017b6a1c045b26619d37e9fb37/test_bank.py)
  delegates from the entry point to ordinary pytest functions. Changing
  the greeting amount broke one of three tests. The original selection
  of six modules was preserved. A separate run across all six files
  stopped during collection. Running each separately localized the
  collection error to the fuel suite on every tree.
- [mccabe](https://github.com/PyCQA/mccabe/blob/7f9921b7c4eef88d3926b94d8b52f732255833db/test_mccabe.py#L151-L155)
  checks printed output. Raising the threshold broke that test.
  A distinct [self-check](https://github.com/PyCQA/mccabe/blob/7f9921b7c4eef88d3926b94d8b52f732255833db/test_mccabe.py#L238-L239)
  already failed on both controls, returning one instead of zero.
  It passed on the edited tree. An unmatched claim on that control
  counts against precision under the registration. The failure is real
  and cannot be ascribed to the injected edit.
- [toml](https://github.com/uiri/toml/blob/65bab7582ce14c55cdeec2244c65ea23039c9e6f/tests/test_api.py#L26-L29)
  failed the native encoding assertion only after trailing newlines
  were stripped. Both versions selected the encoder without a paired
  file. A separate probe reproduced an inconsistent-indentation error
  in the docstring for `dumps` on all three trees. This is a probe gap.

### Constructed transfer checks

`labelwidth` places the failing equality after forty checks of one
other function. `parcelfees` calls a re-export through a local alias.
`stopcounts` pairs a real check with an unreachable mismatch in a
different file. Both new script cases changed from zero to two hits.
Both engines kept both ordinary hits. The unreachable mismatch never
appeared in the ballot. All of the fresh improvement came from the
constructed cases.

## Resource use and offline verification

A dry schedule with observation stubbed counted 30 → 36 slots on 21
trees per engine, at most six of eight on one tree. Each old schedule
remained a prefix of the new one. The script changes the observer
on an existing historical pair. One slot can involve multiple fresh
interpreters. Each isolated probe had 20 seconds. Client times
include inference. Empty means no accepted observation.

| Version | Input + output tokens | Preparation s | Client s | Inference s | Empty | Vote gaps |
| --- | --- | --- | --- | --- | --- | --- |
|  before | 37,364 + 2,998 | 109.90 | 152.86 | 22.73 | 30 | 41 |
|  after | 49,160 + 3,002 | 167.17 | 151.39 | 20.96 | 6 | 17 |

Pi 1.12.0 ran without Ponytail, tools, extensions, workspace or
direct network access. The broker checked corporate-ai-vllm,
deepseek-v4.1-flash and vLLM 0.35.0 before each submission.
At dispatch k3s CPU ranged from 9 to 56% and memory from 7 to 12%.
Host load1 stayed below 48. Queues and preemptions were zero.
Two prolonged waits returned to the first unsent slot, 49 and 95.
The 96 response IDs are distinct. There were 72 request hashes.
Twenty-four pairs used identical requests and packets across engines.
Fourteen of those pairs differed in reply text and none in hits.

The first and last submissions were 2021.79 seconds apart. Recorded
preflight checks took 277.97 seconds in total. That span includes
waiting, and preparation overlapped voting. Neither the host load nor
the queue was experimentally controlled. Total tokens rose from
40,362 to 52,162, including a rise from 6,789 to 16,264 on history.
The small difference in client time is inconclusive.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k entryscript`
to recount the [published votes](../../tests/scenarios/results/r1_entryscript_20261231/votes.jsonl).
Extract `skills-r1-entryscript-330177f-20261231.zip` privately.
Its SHA-256 is `156ec3548b49ab3a3193f6e1b8e8a1cf1ad99fd4c7ae84068715f4f435847d93`. Run `python3 -I -B verify.py`.
Supply both trusted pinned checkouts as additional arguments to
regenerate prompts and expand the saved responses offline.
