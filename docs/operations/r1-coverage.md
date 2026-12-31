# Blind R1 and complementary checks for one module

## The first choice hid a different public function

The [numeric panel](r1-numeric.md) missed the same injected error on
votes 6 and 69. On all three reconstructed trees,
[formatting](https://github.com/sentinel-dev-network/humansize/blob/cc5d4930976191f717388bacb57efa791e8ab355/tests/test_format.py)
and [parsing](https://github.com/sentinel-dev-network/humansize/blob/cc5d4930976191f717388bacb57efa791e8ab355/tests/test_parse.py#L50-L60)
tied on public functions beyond doctests (0), total functions (1),
filename convention and distance. Lexical order selected the former.
The latter was never observed. Replacing the negation in
[parse](https://github.com/sentinel-dev-network/humansize/blob/cc5d4930976191f717388bacb57efa791e8ab355/humansize/__init__.py#L67-L88)
changed `-7kB` from -7000 to 7000 while `1KiB` stayed 1024.
Of 86 native checks, only the two cases on line 60 failed on the
edited tree. They returned 3 for `-2.5B` and 1024 for `-1KiB`.
All 86 passed on both clean and neutral trees. The two failures
represent one injected error. These results describe our edits.

## Which checks may spend a slot

Blind v6 retains the selected modules and all primary pairs, including
their order. One slot covers an initial module or one extra test file
for that module. With slots left, the estimator reuses the static call
index. It picks the file with the most previously unpaired public
functions, breaking ties by the original module order and test path.
Each attempt spends its slot even if replay fails. The estimator
recomputes the gain after each choice. This is a greedy heuristic.
It cannot distinguish test quality or recover a second check of the
same function. With no slots left it reports the uncovered functions.

Only stable observations from the chosen test file for the additional
functions enter review. Repeated documentation and previously paired
functions are excluded from that addition. Every primary option on
the three historical trees remained present (20 per tree). Packet
limits still apply. Extra observations could compete for space on
larger inputs. The [tests](../../tests/unit/test_review_pair_coverage.py)
cover reversed filenames, two independent failures, competing modules,
overlap, skipped tests and exhausted budgets. The released default,
partial snapshots and reference comparisons keep their previous
schedules. Guard and triage are unchanged.

## Registered comparison

The [plan](../../tests/scenarios/results/r1_coverage_20261231/plan.json)
for `skills-r1-blind-coverage-v1` was registered in the agreed chat
at `2026-12-31T07:27:00+05:00`. The SHA-256 of the registration is
`91078e7e57259a3cf3760f72d85296d502aa5ca3ae5f473548d70defc98daa34`.
The code was fixed at `59e3fdf` before selecting fresh projects.
Each engine (`ebee07d` and `59e3fdf`) saw the same 21 single-root
snapshots, without a reference, patch, grading key, remote or history.
Each subject had one edit, a clean tree and a neutral edit. Native
checks and grading probes ran separately. Two common seeds covered
the six fresh subjects. Four covered the prior case. Repeated votes
measure stability. They do not increase the independent sample size.

| Subjects | Hits / edited votes | Hits / primary claims | Explicit guards / controls |
| --- | --- | --- | --- |
|  humansize | 0/4 → 4/4 | undefined → 4/4 | 8/8 → 8/8 |
|  Public | 2/6 → 4/6 | 2/2 → 4/4 | 4/12 → 8/12 |
|  Constructed | 4/6 → 6/6 | 4/4 → 6/6 | 8/12 → 12/12 |
|  Fresh | 6/12 → 10/12 | 6/6 → 10/10 | 12/24 → 20/24 |

On each common seed fresh recall went from 3/6 to 5/6. All primary
claims matched. Every credited candidate had an isolated single-edit
witness, with seven observations for six functions. No paired hit was
lost. No errors reached a control as defects. There were no false
demotions, secondary claims, unverified extra findings or rejected
responses. The historical case met its local acceptance criteria.
Neither public (2/3 per seed) nor pooled fresh (5/6) recall reached
85%. Perfect measured precision on these few edits cannot establish
general qualification.

- [software-factory](https://github.com/aaronhmiller/software-factory/tree/e205fbfc82a4c4442115f29d3a9f4dbd0f3d2149)
  kept the test for addition. Pairing the other unittest file exposed
  the absolute difference in place of subtraction. Native checks
  failed once out of four only on the edit. Both seeds changed from
  misses to hits.
- [py-humanbytes](https://github.com/MitchellCross8591/py-humanbytes/tree/f97cc8ff93c83d07c7c6e74fc834dab5798f62b8)
  retained both functions in a single test file. Both arms caught
  the changed multiplier on both seeds. One of three native checks
  failed on the edit.
- [ci-tests](https://github.com/jesusvasquez333/ci-tests/blob/a49af67214f483babdcddaa59f80c102b2cba5b7/tests/test_subtract.py#L5-L10)
  uses a conditional and an explicit `raise AssertionError()`.
  Neither arm paired this test or selected its module. The native
  test passed on both controls and failed when subtraction became
  addition. Forcing that pair separately produced samples only on the
  edit, with no replayed failure. File selection alone cannot recover
  the missing evidence. Six empty votes per arm came from this case.
- In the constructed tasks fieldweights gained both hits when the
  relevant test sorted last. Cardpoints retained both when it sorted
  first. Framemargin spent a slot on a skipped test. It reported an
  unverified function and kept both hits for the first function.
- Votes 79 and 94 on the neutral historical baseline supplied `13`
  for `P13`. Expansion recorded each unknown ID as a gap and retained
  independently valid decisions. This panel leaves the earlier clock
  app and CLI gaps and tideclock abstention unresolved.

## Cost and verification

One static schedule replay per snapshot, with observation stubbed,
counted 21 → 36 slots across 21 snapshots. All first choices matched
and the largest schedule used three of eight slots. A slot can involve
more than one isolated process. The following times use actual CLI
packet creation and client receipts, with inference included in client
time. Each probe had 20 seconds. Each vote had 2,048 output tokens.

| Version | Input + output tokens | Preparation s | Client s | Inference s | Empty | Vote gaps |
| --- | --- | --- | --- | --- | --- | --- |
|  before | 46,314 + 2,343 | 22.45 | 28.66 | 8.69 | 6 | 8 |
|  after | 52,970 + 2,681 | 31.10 | 28.89 | 9.13 | 6 | 6 |

The 96 serial submissions used isolated Pi 1.12.0 without Ponytail,
tools, extensions, workspace or direct network access. The broker
verified corporate-ai-vllm, deepseek-v4.1-flash and vLLM 0.35.0.
Observed k3s CPU was 1–3% and memory 8%. The queue, preemptions and
load pauses were zero at the recorded checks. The first and last
submission were 181.25 seconds apart. Checks took 43.40 seconds in
total. Packet preparation overlapped voting. Each scheduled slot has
one distinct response ID. Eighteen pairs shared identical input and
seed across arms (78 distinct request hashes). No slot was retried.

Run `python -m pytest -q tests/scenarios/test_r1_replay.py -k pair_coverage`
to recount the [published observations](../../tests/scenarios/results/r1_coverage_20261231/votes.jsonl).
The private archive `skills-r1-coverage-59e3fdf-20261231.zip` has SHA-256
`a6d76989bf22de58ec67eb2f464248f32a247c56f57947b59b07022a443d3313`. Extract privately and run `python3 -I -B verify.py`.
Pass the two trusted pinned checkouts as additional arguments to
regenerate all prompts and expand the saved responses offline.
