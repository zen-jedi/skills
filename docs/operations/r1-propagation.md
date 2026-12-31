# Blind R1 and a wrong character order that reaches two callers

## One change, three failing caller examples

The [sheet panel](r1-sheetops.md) and [root test panel](r1-rootcase.md)
report the same [a1col source](https://github.com/JaviLianes8/a1col/blob/8e4a4c11128cf944efd725cd6fad98efc3fc43bb/src/a1col/_columns.py#L77-L85).
On two seeds in each panel, R1 named the edited encoder and two callers.
This is one historical edit. All faults below were introduced in local
copies. They say nothing about defects in the upstream releases.

Removing the reversal on line 85 changes the direct example for 28
from AB to BA. The original test suite passes 34 tests on the clean
and neutral copies. On the edited copy 5 fail and 29 pass. The
[direct conversion](https://github.com/JaviLianes8/a1col/blob/8e4a4c11128cf944efd725cd6fad98efc3fc43bb/src/a1col/_columns.py)
and the [address conversion](https://github.com/JaviLianes8/a1col/blob/8e4a4c11128cf944efd725cd6fad98efc3fc43bb/src/a1col/_r1c1.py)
use different arguments from the example.

| Caller | Observed encoder input | Edited | Substitute encoder result only | Restored |
| --- | --- | --- | --- | --- |
| index0_to_column, 16383 | 16384 | DFX | XFD | DFX |
| index0_to_column, 255 with EXCEL_97 | 256 | VI | IV | VI |
| r1c1_to_a1, R1C256 with EXCEL_97 | 256 | $VI$1 | $IV$1 | $VI$1 |

The [intervention worker](../../scripts/lib/review_intervention.py)
requires a failing direct doctest and a passing reciprocal example
in the same module. Here 18279 maps to AAAA and back. For the direct
error and each caller it tries at most 24 distinct permutations of
2–4 ASCII characters. Exactly one must decode to the argument. The
observed order must fail. The caller's expected value is withheld
from that search. This only establishes a relation on those inputs.

The worker traces one call, checks the binding, real arguments,
options and original return, and temporarily replaces that binding.
The caller must recover exactly, then fail as before after restoration.
[Discovery](../../scripts/lib/discovery.py) checks both observations and
requires agreement from two isolated workers within the existing v6
limits. Only an accepted cause and an accepted symptom with a unique
link can change the primary count. Competing inverses, contradictory
traces, multiple calls, remaining errors and missing evidence leave
the attribution unresolved. [Negative tests](../../tests/unit/test_review_inverse_order.py)
cover those limits. General guard, triage and the default ballot are unchanged.

## Two registrations

Both comparisons start at `1b45d6cde4da49033809c0443ccb9f413d131db8`.
Each candidate was committed before selecting its new subjects.
The following hashes were posted in the agreed chat before dispatch
on 2026-12-31, UTC+05.

- [First plan](../../tests/scenarios/results/r1_propagation_20261231/plan.json),
  `skills-r1-blind-propagation-v1` at 04:11:30, candidate
  `e9550b3e121f65b71b04a2a82357628ea24266e8`, registration SHA-256
  `82930aa2f640c4b67660d3c9d2c3e75d726a953741506c835fd5ccb90c00db05`.
- [Second plan](../../tests/scenarios/results/r1_ordertrace_20261231/plan.json),
  `skills-r1-blind-ordertrace-v2` at 04:28:02, candidate
  `8125364035b4d9b5879274dcf8b18e4f87bb4afa`, registration SHA-256
  `2e78baad270748ca670e2ecc379bba3b9c56c4f4170764d17b297c8c13b60065`.

Each comparison shuffled adjacent version pairs on 21 single-commit
trees, one clean, edited and neutral snapshot per subject. The reviewer
had no reference, patch, history, remote or scoring key. Only a replayed
primary in an edited function span counts. Precision includes claims on
controls. Control agreement needs an explicit guarded observation.
Each panel used two common seeds, 1070023 and 1070029 for the first,
1080023 and 1080029 for the second. The historical subject also used
seeds ending in 31 and 43 with the same prefix. Repeated votes measure
stability. They do not increase the number of independent edits.

**The first candidate failed its transfer criterion.** On a1col it
retained the encoder on all four seeds. The two extra primary labels
per seed became three supported observations of secondary effects per
seed. In orbitlabels the direct rotation was detected twice but both
votes also named the wrapper. Named pytest tests can display just an
assertion failure while carrying the actual traced literals separately.
The first worker only recognized the full return display.

The revision requires the exact witness, original and expected
literals to match the repeated call whenever the trace is present.
It never derives a value from an abbreviated diff. Rebuilding all
21 first-panel candidate packets changed just the link on the edited
orbitlabels packet. On the other 20, including all three a1col trees,
packets and prompts were identical and all 46 archived replies
expanded identically under the revision. Those replies give no extra
votes. The second live panel uses orbitlabels as history and lotserials
as the new transfer case. The latter is a different numeric token
rotation with a suffix. Its provisional fixture name collided with
an older unrelated example. The names were disambiguated and the
new trees checked for overlap before registration.

## Paired results

| Panel and subset | Recall before → after | Precision before → after | Control agreement before → after |
| --- | --- | --- | --- |
| v1 a1col | 4/4 → 4/4 | 4/12 → 4/4 | 8/8 → 8/8 |
| v1 Public | 2/8 → 2/8 | 2/2 → 2/2 | 4/16 → 4/16 |
| v1 Constructed | 10/10 → 10/10 | 10/12 → 10/12 | 20/20 → 20/20 |
| v1 Fresh | 12/18 → 12/18 | 12/14 → 12/14 | 24/36 → 24/36 |
| v2 orbitlabels | 4/4 → 4/4 | 4/8 → 4/4 | 8/8 → 8/8 |
| v2 Public | 4/6 → 4/6 | 4/6 → 4/6 | 8/12 → 8/12 |
| v2 Constructed | 10/10 → 10/10 | 10/12 → 10/10 | 20/20 → 20/20 |
| v2 Fresh | 14/16 → 14/16 | 14/18 → 14/16 | 28/32 → 28/32 |

The revision met the local criteria. All four historical votes and
both fresh lotserials votes retained the encoder and moved only the
supported caller failure to secondary evidence. No paired hit was lost.
Neither panel added an unmatched primary, incorrectly demoted an
independent fault or credited an unverified answer. No control produced
a primary defect.

**General qualification remains open.** The second fresh panel met
85% recall but missed 90% precision. On public projects both measures
were 4/6, below the required thresholds. All improvement in fresh
precision came from a constructed example. The two panels use
different subjects and should not be compared as a trend.

### External checks and counterexamples

- [python-serpente](https://github.com/jcarbaugh/python-serpente/tree/33f19c7a26a1a71698238278b7d2e3e22f6bb782)
  had two failing tests out of three with the reversed output. Both
  arms detected it on both seeds.
- [CamelCaseWithTests](https://github.com/claraj/CamelCaseWithTests/tree/d4ef9959998d966da7379d1a802fc1bb3425dc0e)
  already failed one test in both controls. Only the additional first
  word failure belongs to the edit. Both arms missed it twice.
- [python-casefy](https://github.com/dmlls/python-casefy/tree/67bb475557bb9a436a8dd8232c570d89e8205d1b)
  has two independent edits in constcase and sentencecase. The same
  snakecase call returned alpha_beta throughout. Applying each edit
  alone changed just its own output. Together both failed and both
  recovered on reversal. Pytest collected no tests. The native script
  stopped at the first error. Both arms missed both edits, so this
  example cannot establish protection against a false demotion.
- [python-base36](https://github.com/tonyseek/python-base36/tree/c78313f7811357210c586c86a2b063f4987a48b5),
  [w2n](https://github.com/akshaynagpal/w2n/tree/33aac8a1d71ef1dffd4435fe6e9f998154bcb051)
  and [romnomnom](https://github.com/tsclausing/romnomnom/tree/5a065952062af5d024c9f28562c3e6059fb2294d)
  passed 5, 2 and 6 tests on each control. Altering digit order, adding
  one and reversing the tokens broke 3, 1 and 1 tests respectively.
  Both arms found the digit and token edits on both seeds. Both
  selected no file for w2n. Both also labeled the unchanged parser
  on each romnomnom vote. In a separate unscored diagnostic on XLII,
  sorting the lexer's output by token position restored the parse.
  Reversing that order reproduced the error even on the clean tree.
  The parser source was byte-identical. The handling of composed
  calls over iterators remains open.
- The constructed pairs twinsigns and stripeframes share a helper.
  In markqueue and bookbins a caller uses the same dependency at
  an unaffected input while making its own independent error. Separate
  edits, joint edits and reversal distinguish the faults. Both primaries
  survived on both seeds for every pair in both arms.

## Resources and verification

Both panels used 42 blind v6 packets each with up to eight modules
and 20 seconds per probe. Pi 1.12.0 ran serially without Ponytail,
tools, extensions or persistent sessions in a loopback-only bubblewrap
client. The broker checked shared corporate-ai-vllm, vLLM 0.35.0 and
deepseek-v4.1-flash before each submission. Temperature was 0.2,
top-p 1, thinking off, output capped at 2048 tokens.

| Panel and arm | Input + output tokens | Packet seconds | Client seconds | Included inference seconds | Empty / 48 | Gaps |
| --- | --- | --- | --- | --- | --- | --- |
| v1 before | 51,728 + 3,227 | 219.12 | 143.29 | 10.74 | 12 | 16 |
| v1 after | 51,736 + 3,268 | 206.53 | 144.38 | 11.08 | 12 | 16 |
| v2 before | 36,790 + 2,122 | 192.24 | 110.27 | 8.96 | 6 | 10 |
| v2 after | 36,800 + 2,216 | 186.63 | 100.78 | 9.23 | 6 | 13 |

Across both runs the 192 response IDs were distinct. There were no
retries, invalid replies, timeouts, replay failures or failures of
isolation. Of 44 and 42 pairs with identical packets and request
hashes, 14 and 7 replies differed in bytes, respectively. None changed
confirmed hits. The revision arm recorded three more gaps on identical
requests. Two concerned auxiliary observations in stripeframes, one
a caller on the clean orbitlabels control. No primary credit depended
on these. Six empty votes per arm in the second run correspond to w2n.

First to last dispatch took 761.81 and 639.99 seconds. Dispatch checks
took 111.09 and 82.28 seconds outside client time. Packet preparation
overlapped voting. At dispatch, peak k3s CPU was 25% then 21%, memory
7% in both. Host load stayed below 26.15 with at least 46,425 MiB
available. At most one other request ran. KV use stayed below 1.8%,
queue and preemptions were zero. Monetary cost is unknown.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k "propagation or ordertrace"`
for the public recount. Two private archives contain raw receipts,
observations, individual edit checks and verification scripts.

- `skills-r1-propagation-e9550b3-20261231.zip`, SHA-256
  `656abc5b34c4134f9c526119dc892cf250097d95fda6571787d26bcd963667ba`.
- `skills-r1-ordertrace-8125364-20261231.zip`, SHA-256
  `57ebcecb509ceebe52113c9e8160cd350ff18da3fe20539795ef0fc7ee77f121`.

Extract each separately and run `python3 -I -B verify.py`. Optionally
pass the paths of the trusted baseline and corresponding candidate
checkouts to regenerate prompts and expand the archived replies offline.
