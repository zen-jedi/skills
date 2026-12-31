# Blind R1 and a list saved before a unittest comparison

## Where the evidence disappeared

In the [earlier panel](r1-rootcase.md), both seeds missed a change to
[sequence_calc](https://github.com/irajtaghlidi/fibonacci-calculator/blob/05d7b1283f3cd87e6de0ace2fae27369b3d66387/fibonacci.py#L9-L15).
The [root test](https://github.com/irajtaghlidi/fibonacci-calculator/blob/05d7b1283f3cd87e6de0ace2fae27369b3d66387/test.py#L6-L8)
saves the result on line 7 and compares it with a literal list on line 8.
The baseline did not select the module. Separately forcing the file pair
still produced zero rows and reported `paired_tests_unavailable` and
`no_observed_public_oracle`. Widening file selection alone would leave
the ballot empty.

The isolated edit starts the loop at 1 on line 12. At input 10 the first
zero disappears. Only test_calc fails, with three tests passing on each
control. The external scorer independently checks input 5, where
`[0, 1, 1, 2, 3]` becomes `[1, 1, 2, 3]`, and input 0, still `[]`.
The edited copies simulate regressions. No upstream bug is alleged.

## Limits of the change

The [inventory](../../scripts/lib/review_map.py) and
[trace](../../scripts/lib/contract_probe.py) share the same recognizer
for two statements in an undecorated unittest method. A single call
with one literal integer assigns a local. The next statement compares
that local to a short list of integer literals using self.assertEqual.
This works with an imported function or a module attribute. Lists
must be built-in lists with at most 32 plain integers, each limited to
63 bits, and a snapshot representation of at most 128 characters.

In experimental v6 the [worker](../../profiles/python-public-api/pytest_probe.py)
checks the implementation frame and input, freezes the returned values,
and observes the actual standard library comparison. The caller,
operand identity and values must agree through reporting. A failed
comparison must also match the traceback. A passing comparison can
support the corresponding control only when the values agree. This
observes values at checkpoints and cannot prove that a list never
changed between observations. Reassignment, mutation via an alias,
branching, skipped tests and replacement assertions have
[regression tests](../../tests/unit/test_review_saved_list.py).
The default ballot, path classification, guard and triage are unchanged.

## Registered comparison

[Plan and tree hashes](../../tests/scenarios/results/r1_listresult_20261231/plan.json)
for `skills-r1-blind-listresult-v1` were registered in the agreed chat
on 2026-12-31 at 01:25:49 UTC+05 with SHA-256
`10d8369909e4a30de93f2fa967f06c4005ad50e988b94884a739e2dde6e8963b`.
The baseline was `9b8d12ff0f4fd111f172fa8a0f5ca636c39090f0` and the
candidate was `9e6ea148ec71f7b139c4ff68bd4d5929caf039f9`. The candidate
was committed before examining the fresh projects.

Each version received the same 21 single-commit snapshots, one clean,
one edited and one neutral per project. Review had no remote, parent,
patch, reference or scoring key. Order was randomized within matched
pairs. Seeds 1050023 and 1050029 covered every snapshot. Additional
seeds 1050031 and 1050043 measured stability only on the historical
project. Repeated votes on one packet measure agreement. Only three
new projects came from third parties, selected for test shapes.
A hit requires a replayed primary in the edited function span.
Precision includes all primary claims, including those on controls.
Empty ballots earn no credit.

## Results

| Subset | Recall before → after | Precision before → after | Explicit control agreement before → after |
| --- | --- | --- | --- |
| Historical fibonacci-calculator | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
| Three new public projects | 0/6 → 2/6 | undefined → 2/2 | 0/12 → 4/12 |
| Three constructed projects | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
| Fresh panel combined | 2/12 → 8/12 | 2/2 → 8/8 | 4/24 → 16/24 |

Both common seeds gave the same outcomes. No paired hits were lost.
There were zero unmatched primaries, false merges, demotions, invalid
votes, refusals or unverified credits. The historical correction and
transfer to three fresh cases meet the local criteria. **General R1
qualification remains open.** Fresh recall fell below the registered
85% threshold both overall and on the public subset, despite precision
above 90% on the few claims made.

- [CodeCoolAdvancesPythonTasks](https://github.com/pyrkoszzz/CodeCoolAdvancesPythonTasks/tree/03aa1722b81757f678383c1e090a635abcd25fb0)
  already had its prime finder selected. Only the new worker observed
  the saved result. Reversing the primes caused two native failures
  among five tests. The check for 10 supplied one primary per vote.
- [five-programming-problems](https://github.com/Imolai/five-programming-problems/tree/0b44d8d96b02684e8acee2cd429ae988c7709b78)
  embeds the test in the implementation. Its method also begins with
  a docstring. Reversal broke one of two tests only in the edited copy.
- [Fizzbuzz](https://github.com/adatechschool/Fizzbuzz/tree/a00175bd48bf2a16fadce4a1ef7d1fde305fcfe8)
  imports with a wildcard and runs unittest at import time. The
  supplementary pytest check exited 3 on all copies. Running the
  original script directly in isolation showed two of nine tests
  failing only on the edited copy. Both arms missed both this and
  the embedded suite at file selection. Neither loss reached voting.
- The constructed turnqueue and placemarks cases gained selection
  and replay on both seeds. In trailbox, mutation, replacement and
  branching produced the same three native failures and one skip on
  all trees. Neither version selected the ambiguous module. Both
  identified the independent edited function via its doctest.

## Cost and verification

All 42 packets used a limit of eight modules and 20 seconds per probe.
Pi 1.12.0 ran serially without Ponytail, tools, extensions or session
storage inside bubblewrap with loopback only. A broker verified
deepseek-v4.1-flash on shared corporate-ai-vllm (vLLM 0.35.0) before
each dispatch. Temperature was 0.2, top-p 1, thinking off, maximum
2,048 output tokens per submission. At dispatch, k3s CPU peaked at
37% and memory at 8%, host load at 47.88. Available memory stayed
at or above 24,270 MiB. No other running or waiting requests,
preemptions or KV use were observed at those checks.

| Arm | Input + output tokens | Packet seconds | Client seconds | Included endpoint seconds | Empty votes | Gaps |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Before | 25,758 + 2,183 | 101.82 | 145.75 | 9.66 | 42/48 | 42 |
| After | 32,930 + 1,726 | 179.73 | 151.75 | 8.41 | 12/48 | 12 |

The first to last dispatch interval was 720.42 seconds. Inner dispatch
checks took 89.70 seconds outside client time. Packet preparation
overlapped voting. Waiting and other overhead were not separately
timed. Monetary cost is unknown. All 96 responses were unique by ID.
No retries, timeouts, isolation or replay failures occurred. Among 18
pairs with identical packets and requests, six answers differed in
bytes and none differed in confirmed hits.

A separate intervention for all five confirmed functions observed
each failure on the individual edit and the reconstructed edited
snapshot, and none on restoring the original source. These checks
did not create additional votes.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k saved_list`
to recount the published results. The local evidence archive
`skills-r1-listresult-9e6ea14-20261231.zip` has SHA-256
`663fef82e93f46a19ebfa202bf7e726989d54a3501bb4150b7a07e59f77bd5f7`.
Extract it separately and run `python3 -I -B verify.py`. Pass paths
to trusted checkouts of the baseline and candidate as positional
arguments to regenerate prompts and expand the original responses
without invoking the model.
