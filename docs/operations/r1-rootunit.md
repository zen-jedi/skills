# Blind R1 and standalone unittest suites in the repository root

## Where the example disappeared

Votes 24 and 52 from the [earlier panel](r1-propagation.md)
missed the same local edit in [w2n](https://github.com/akshaynagpal/w2n/blob/33aac8a1d71ef1dffd4435fe6e9f998154bcb051/word2number/w2n.py#L132-L217).
We added one to the total at line 217. The result for `"two"` changed
from 2 to 3 while `"12"` still returned 12. The first positive
[assertion](https://github.com/akshaynagpal/w2n/blob/33aac8a1d71ef1dffd4435fe6e9f998154bcb051/unit_testing.py#L7)
expected 2003984 and got 2003985. One of the two native test methods
failed. Both passed on the unmodified and neutral trees. All faults
in this comparison were injected locally.

The baseline resolved the call on line 7. It had no test link for
`unit_testing.py` and selected no module. Forcing the pair in isolation
gave both engines identical results on all three trees. Each control produced
26 observations. The edited tree produced a single failure at line 7. This places the loss
before replay. The new ballot contains that failure on the edited tree
and 26 passing observations on each control. Line 132 identifies the
owner function. It does not localize the edit to that line.

## Boundary and counterexamples

Only blind v6 can use the additional hint. A root Python suite outside
ordinary test conventions needs unambiguous imports, direct TestCase
subclasses, direct assertions and a guarded call to unittest.main with
no arguments. The launcher is evidence of intent. Review observes the
assertions through the existing isolated probe. It does not invoke the
launcher as a new command. The static hint alone grants no credit.
Ordinary module and pair selection take precedence. Additional pairs
share the [existing budget](r1-coverage.md). A local unittest module,
partial snapshot or reference disables this fallback. The shared path
rules, test locks, default ballot and [root test.py](r1-rootcase.md)
retain their existing behavior.

With a one-slot budget, the byte-identical suite under `test.py` and
`test_numbers.py` exposed the edit in both engines. Under `receipts.py`
only the candidate did. Neither recognized the same file
in the nested `extras` directory.
No rename produced control defects. These 24 unscored probes reuse
the three historical trees with one path change. The [unit tests](../../tests/unit/test_review_unittest_runner.py)
cover aliases, rebinding, ordinary modules, shadowing, skips, unreachable
calls, conventional competitors and caching. We did not repeat the
A1notation panel. Its earlier neutral replay failure remains unresolved.

## Paired comparison

We published the [registration](../../tests/scenarios/results/r1_rootunit_20261231/registration.json)
for `skills-r1-blind-rootunit-v1` at `2026-12-31T09:54:10+05:00`.
Its SHA-256 is `2d2931e0c5b2fd52098f4a685dce76666e29566218df72c01c448cebc8b30a96`.
We froze the candidate before selecting fresh subjects. Each engine
(`8341f59`, `155f4d1`) saw the same 21 single-root snapshots without
remote, reference, history, patch or answer key. Each subject had one
edit, a clean tree and a neutral edit. Native checks ran separately.
We shuffled adjacent engine pairs. Two seeds covered six new subjects,
four covered one historical subject. Repeated votes measure stability.

| Subjects | Hits / edited votes | Hits / primary claims | Explicit guards / controls |
| --- | --- | --- | --- |
|  w2n | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
|  Public | 2/6 → 4/6 | 2/2 → 4/4 | 4/12 → 8/12 |
|  Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
|  Fresh | 4/12 → 10/12 | 4/4 → 10/10 | 8/24 → 20/24 |

The candidate met the local acceptance criteria. It preserved every
paired hit. All six functions credited across the seven subjects
had a matching single-edit witness, absent in the clean version.
Native checks also recovered on reversal. There were no false claims,
false demotions, unsupported findings, rejections, missing replies,
timeouts or replay failures in this run. Each fresh seed went from
2/6 to 5/6. Every empty decision corresponded to an empty ballot
and left a gap. An empty decision supplies no control agreement.

General qualification still fails. The required 85% recall and 90%
precision must both hold on public and pooled fresh subjects. Public
recall was 2/3 and pooled recall 5/6 per seed. Both missed 85%.
The small, deliberately selected sample limits precision estimates.

- [SSW-567](https://github.com/JinalShah31/SSW-567/blob/8060a4ea38ad063344825f6f1e4ce3309705f876/unittesting.py#L8-L9)
  has a direct assertion on three equal sides. One native test out of
  seven failed. The candidate recovered this case on both seeds.
- [byteformat](https://github.com/jimin-kang/byteformat/tree/fac13085a764a079fef8d72fb4bc92d5eb5f7ac5)
  retained its conventional pytest pair. Two of eight tests failed
  for the same edit. Each engine reported the one function twice
  across two seeds.
- [SimpleTitleCap](https://github.com/JakeC007/SimpleTitleCap/blob/c2f4dfe98eb24e3f5fb0308be4dac5bc0b7037cd/unitTests.py#L11-L14)
  saves both the input and expected value in local variables. All
  four native tests failed only after the edit. Both engines selected
  nothing. In a separate diagnostic the call edge was present but
  no direct assertion qualified. Even forcing the pair produced zero
  observations on all three trees. This calls for more than a filename
  change. It remains a missed check, with no vote on the function.
- The constructed alias in `wordmeter` and complementary pair in
  `braceprice` each gained two hits. The ordinary test in `stillbill`
  retained both hits. Its skipped second function remained unverified
  and never reached a ballot.

## Cost and verification

A dry schedule with observation stubbed counted 9 → 24 slots over 21
snapshots per engine. Each original schedule remained a prefix of its
new schedule. The maximum was two of eight slots per snapshot. Each
isolated probe had 20 seconds. Client times include inference.

| Version | Input + output tokens | Preparation s | Client s | Inference s | Empty | Vote gaps |
| --- | --- | --- | --- | --- | --- | --- |
|  before | 28,742 + 2,050 | 20.63 | 36.02 | 8.63 | 30 | 30 |
|  after | 49,650 + 2,448 | 33.78 | 37.61 | 8.72 | 6 | 6 |

Pi 1.12.0 ran in isolation without Ponytail, tools, extensions,
workspace or direct network access. The broker checked corporate-ai-vllm,
deepseek-v4.1-flash and vLLM 0.35.0 before each submission. Observed
k3s CPU was 1–5% and memory 8%. Queue, running requests at preflight,
preemptions and load pauses were zero. First and last submissions
were 215.46 seconds apart. Recorded checks took 44.30 seconds in
aggregate. Preparation overlapped voting. The 96 serial slots had
96 distinct response IDs and 78 request hashes. Eighteen pairs
had identical requests across engines. Of the twelve pairs with
identical full packet files as well, five replies differed in text
and none differed in credited hits. No slot was retried. The extra
observations raised token use from 30,792 to 52,098. Historical
controls alone gained 26 passing rows each.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k rootunit`
to recount the [public records](../../tests/scenarios/results/r1_rootunit_20261231/votes.jsonl).
The private archive `skills-r1-rootunit-155f4d1-20261231.zip`
has SHA-256 `33bf9f6e54139d42620d1419df278d89ead9b14997af7a4bff3e2f60d28b247d`. Extract privately and run
`python3 -I -B verify.py`. Supply the two trusted pinned checkouts
as additional arguments to regenerate prompts and expand the saved
responses offline.
