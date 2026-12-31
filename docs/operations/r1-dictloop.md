# Observing a dictionary loop in blind R1

## One failure on the third key

Slots 23 and 64 in [the propagation panel](r1-propagation.md)
missed the same change in
[CamelCaseWithTests](https://github.com/claraj/CamelCaseWithTests/blob/d4ef9959998d966da7379d1a802fc1bb3425dc0e/tests/test_camel_case.py#L33-L44).
Removing `.lower()` from `first_word` makes the third key, `ZEBRA`,
return unchanged. The expected value is `zebra`. The original suite
also fails in `test_valid_sentence` on **all three** snapshots.
Only `test_first_word` newly fails on the edit.

In the earlier diagnostic on `4396014`, the original loop was
unlinked. Forcing the pair supplied no defect. Reducing the
dictionary to the failing key did not help. Expanding the same
five entries into individual literal assertions recovered the link
and a single failure on the edit. The diagnostic varied the test
syntax while keeping the implementation fixed within each of the
three trees. All nine variants are historical evidence. The registered
panel retained the original loop.

## Evidence boundary

The [saved local check](r1-savedexpected.md) now also recognizes
one literal dictionary and a direct loop over its keys. There must
be 1–32 distinct string keys with bounded string values. The loop
body must contain a single direct TestCase equality between a
one-argument function call and the lookup for that same key. Both
operand orders work. A module qualifier is allowed.

The isolated observer checks the loaded function, argument identity,
source location, test frame, dictionary identity and ordered contents
at the calls. It matches the returned object and indexed value to
the actual arguments of the standard comparator. Only a successful
comparison can advance to the next row. An observed failure requires
the matching traceback and unequal values. Passing evidence requires
the final key after a complete traversal. Earlier rows do not earn
separate votes. Skipped or unreachable rows provide no evidence.
The [tests](../../tests/unit/test_review_dict_loop.py) exercise
interrupted traversal, changed tables, duplicate keys, mocks,
reassignment, comparator substitution, cache separation and budget.

Only the blind v6 fallback uses this path. It shares the existing
eight observation slots and the repeated replay requirement.
The default profile and preservation route remain unchanged.
The total number of scheduled observations went from 24 to 33 on
21 trees. All previous pairs kept their positions.

## Registered comparison

We published the [registration](../../tests/scenarios/results/r1_dictloop_20261231/registration.json)
for `skills-r1-blind-dictloop-v1` at `2026-12-31T15:26:07+05:00`.
SHA-256 `f231cc4ba0ca9357478e44af9a97d7c1d0cabf136097c6f604450989480a7432`.
We froze `6e97096` before picking fresh subjects and paired it
with `29a05b2`. Each subject had one clean, one locally edited
and one neutral single-root snapshot. Both arms received the same
trees in randomized order without any reference, history, patch or
grading labels. The historical subject used four seeds. Each new
subject used two. Repeated decisions on one packet measure stability.

| Panel | Hits / opportunities | Hits / primary claims | Explicit control agreements |
| --- | --- | --- | --- |
|  CamelCaseWithTests | 0/4 → 4/4 | undefined → 4/4 | 0/8 → 8/8 |
|  Public | 0/6 → 0/6 | undefined → undefined | 4/12 → 4/12 |
|  Constructed | 2/6 → 6/6 | 2/2 → 6/6 | 4/12 → 12/12 |
|  Fresh | 2/12 → 6/12 | 2/2 → 6/6 | 8/24 → 16/24 |

Both seeds recovered each of the two new constructed transfers.
The four endorsed comparisons on distinct edited functions survived
isolated intervention and reversal. No vote was missing or invalid,
no supported hit was lost and neither arm made an unmatched primary
claim or a false merge. Empty votes do not count as confirmations.

**General qualification failed.** The fresh panel fell short of
85% recall. Neither version detected any of the three new public
edits. Public precision is undefined because there were no primary
claims. The public projects test other forms of executable checks.
We did not find a new public project with the exact dictionary
pattern in the screened files. The historical recovery and controlled
transfers support the narrow rule. They cannot establish wider
transfer or the 90% public precision threshold.

## Where the misses occurred

- On the original historical snapshots the baseline selected no file.
  The candidate linked the suite, identified the mismatch at test
  line 44 on both replays, and obtained all four votes for the
  function at line 50. The second dictionary in the same suite
  passed. No credit came from the unrelated sentence validator.
- The constructed `lanecode` exercises an interior failure via a
  module alias. `streamprefix` reverses the operands and uses a
  Unicode key. `foilmarks` kept its ordinary check and supplied no
  result from its duplicate-key or skipped examples.
- [python-decouple](https://github.com/HBNetwork/python-decouple/blob/0573e6f96637f08fb4cb85e0552f0622d36827d4/tests/test_strtobool.py#L10-L12)
  had no selected file. Forcing the pair on the candidate exposed
  all six failing parametrized identity comparisons on the edit.
  The controls provided no such failures. This is an actionable
  selection miss.
- [num2words](https://github.com/savoirfairelinux/num2words/blob/07814cb114157f582c40a00119c2e9faba8dcee2/tests/test_fr_ch.py#L80-L112)
  paired the package initializer with another language suite.
  Forcing the Swiss French tests gave six observations per control
  and no observed public assertion on the edit, despite two new
  native failures. Selection alone cannot restore that signal.
- [visie](https://github.com/ESultanik/visie/blob/158f6f0ca2f6de34108171403feca4b231cb27c5/test/test_variants.py)
  selected the implementation and its conventional test module.
  The native empty-word test failed only on the edit. The isolated
  observer reported paired tests unavailable on all three snapshots.
  The failure to obtain an observation remains unresolved.

These nine forced observations are diagnostic only. None generated
a model request or changed a score.

## Resources and verification

| Engine | Input + output tokens | Packet s | Client s | Inference s within client | Empty votes | Ballot gaps |
| --- | --- | --- | --- | --- | --- | --- |
|  before | 41,310 + 2,529 | 153.62 | 97.09 | 10.48 | 30 | 30 |
|  after | 45,960 + 2,143 | 206.39 | 98.26 | 10.18 | 6 | 6 |

Pi 1.12.0 ran without Ponytail, tools, extensions, direct network
access or subject files. The broker verified corporate-ai-vllm,
vLLM 0.35.0 and deepseek-v4.1-flash before each dispatch. k3s CPU
ranged from 10 to 45% and memory from 8 to 9% at dispatch. Load1
peaked at 45.28. The queue and preemptions were zero. All 96 slots
have distinct response IDs. There were 72 distinct request hashes.
Of 24 identical cross-arm requests, five differed in reply text
and none differed in hit decisions.

The first and last submissions were 653.95 seconds apart. Recorded
preflight checks totalled 91.09 seconds. Preparation overlapped
voting and waiting. Token use rose from 43,839 to 48,103. The
measurements do not establish a latency advantage.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k dictloop`
to recount the [published decisions](../../tests/scenarios/results/r1_dictloop_20261231/votes.jsonl).
The private archive `skills-r1-dictloop-6e97096-20261231.zip` has
SHA-256 `70c99be3037e331d31bcca731eefb28aafe9eb92fe72f97a144f039797ccea01`. Extract it and run `python3 -I -B verify.py`.
Append the two trusted checkouts in baseline and candidate order
to regenerate prompts and expand the stored replies offline.
