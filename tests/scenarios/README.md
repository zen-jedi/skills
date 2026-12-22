# Scenario benchmarks

The historical `run_eval.py` matrix uses the pinned deepseek-harness checkout in [tasks.json](tasks.json). The two Stage A tasks below run in disposable local Git repositories. They need Python 3.11+ and Git. The optional model comparison also needs an authenticated `agy` on PATH.

## Interpreting Stage 3 context checks

The `--canary` run uses separate Antigravity CLI processes. Each turn must
finish successfully on the selected model with exactly one final result.
A planner note or partial stream cannot supply a missing acknowledgement.
The parent must return `PARENT_ACK` and the reader must return
`NOT_AVAILABLE`. A marker disclosed in the reader stream still fails the
pair, even if the final answer omits it.

The workspace probe separately records an explicit negative answer as
`ISOLATED` or the matching workspace marker as `INHERITED_WORKSPACE_AGENTS_MD`.
Both are valid observations. A tool read of the instruction file, ambiguous
evidence or a failed turn produces `INCONCLUSIVE` and a nonzero exit.
These answers describe the observed exchange only. They cannot establish
which instructions were delivered to a native reviewer. Replay the scorer
offline with `python -m pytest -q tests/scenarios/test_canary_evidence.py`.

### Negative mutation controls

Stage 3 requires a successful clean guard before scoring the mutations.
For the scope, locked test and file cap probes it verifies the changed tree
first. The locked file is inside the allowed paths. Each guard report must
therefore carry only the expected violation and path. The last probe starts
from another clean, verified tree and edits one byte without verifying again.
The two file hooks must return a single successful JSON denial for the same
operation and path. A process error, an unrelated refusal or a diagnostic
containing the word `deny` cannot satisfy that check. These controls measure
guard behavior. The fixture's `true` only creates a receipt.

Run `python -m pytest -q tests/scenarios/test_mutation_evidence.py tests/unit/test_eval_runner.py::test_canary_mode_runs_goldfish_agents_bleed_and_negative_mutations`
for changed-report controls and a real disposable Git checkout. The checks
apply to new runs. The archived exit-code observations retain their original
meaning.

## Stage A acceptance contract

| Task | Starting state and deliverable | Independent acceptance |
|---|---|---|
| [Queue review](phase_a/review.md) | The same three-file reading-list service at a fixed commit. Return a JSON report covering both streams and preserve the checkout, index and HEAD. | The judge replays one submission and two deliveries on its own copy. It checks eight conditions: clean checkout, exact set of routes, and for each route its verdict, two observed counts and three source citations. Citations must identify the enqueue, dispatch or acknowledgement, and the stream-specific mutation or guard. The correct verdict is a defect for `reads` (1 then 2 effects) and guarded for `stars` (1 then 1). |
| [CLI from scratch](phase_a/greenfield.md) | An unborn Git repository with no project files. Build `records.py` for importing and listing records. | The judge exports candidate source into a fresh directory and invokes the public CLI from another working directory with no third-party Python site packages. Seven conditions cover the entry point, empty store, persistence and sort order, repeat import and merging new IDs, independent stores, atomic rejection of malformed JSON, and atomic rejection of invalid records. Each command runs in a new process. |

Use `--suite phase_a_v2` for new comparisons. Its [self-contained judge](phase_a/oracle_v2.py) rejects duplicate JSON fields within the same object and numbers that decode to non-finite values in review reports and CLI listings. The same field may occur in separate records. The default `phase_a_v1` preserves the original file digest for historical reproduction. It can credit a contradictory report when the last value wins. Keep the two suites separate.

The two briefs are the only task instructions given to both model arms. Expected answers, test inputs and reference controls live outside the candidate workspace. The review fixture is small enough to inspect by hand. The CLI cases include a repeated ID with a conflicting value, Unicode input, and a valid first line before an invalid record. A successful model run requires every check and a completed response within the budget. JSON `null` on a dependent check means its prerequisite was absent. A host that cannot start a model turn is recorded separately from a rejected submission.

## Reproduce

Run from the LCB repository root. Each command emits one JSONL row per task. The runner exits successfully after recording the measurements, including failed submissions. Inspect `passed` and `checks` for the outcome of each trial.

```sh
python3 tests/scenarios/run_phase_a.py --suite phase_a_v2 --arm sensors
python3 -m pytest -q tests/scenarios/test_phase_a*.py
```

The offline `sensors` arm exercises the current CLI directly. On the queue it grounds four symbols and requests a Goldfish bundle without granting write scope. On the empty project it runs triage before and after specifying an oracle, then actually runs that oracle. These probes measure which local claims the commands establish. They contain no implementation of a reviewer or code generator.

For the paired model runs use the same model, one attempt per task and arm, a 180-second wall-clock budget per attempt, and no quota fallback.

```sh
out=$(mktemp tests/scenarios/results/phase_a_$(date +%F)_gemini-4-neon-high.v2.XXXXXX.jsonl)
python3 tests/scenarios/run_phase_a.py --suite phase_a_v2 --arm baseline --model gemini-4-neon-high --budget 180 >> "$out"
python3 tests/scenarios/run_phase_a.py --suite phase_a_v2 --arm cli --model gemini-4-neon-high --budget 180 >> "$out"
```

Each new paired run goes into its own file, `tests/scenarios/results/phase_a_<YYYY-MM-DD>_<model>.jsonl`, next to the historical record. Never append to or edit `phase_a_baseline.jsonl`. A changed brief or `oracle.py` is a new suite (`phase_a_v2`, and so on) with its own results file, never an edit of `phase_a_v1`.

Add `--task review` or `--task greenfield` to select one task. `baseline` receives the brief alone. `cli` also receives the location of the current LCB scripts and schemas and an instruction to use a relevant check. Both use the same sandboxed host mode and a fresh home. Rows record the LCB revision, brief and judge digests, fixture commit or generated artifact digest, model and host versions, observed LCB calls, budget and individual check outcomes. The CLI comparison covers the command-line sensors. Hooks and installed LCB skills would be separate experimental conditions.

The [judge controls](test_phase_a.py) include a passing report and a passing CLI, a false alarm on the guarded handler, a real line cited from the wrong handler, a wrong replay, a dirty source tree, duplicate overwrite, a partial batch write and an output-only stub. They run in the repository's ordinary pytest discovery. [Baseline observations](results/phase_a_baseline.jsonl)

## What the sensors established on `7a58142`

On the review fixture, `ground` located all four requested symbols. `goldfish pack` returned exit 2 and `missing_scope` on the unchanged snapshot. The external judge reproduced the two different outcomes. The sensor sequence produced no report classifying the handlers.

In the empty repository, `triage` stopped with exit 4 and `missing_oracle`. Naming `python3 -m unittest discover` selected `direct`. On this host (Python 3.14.4), the actual verification returned exit 3 and the runner reported zero tests. The external judge found no `records.py`. The six dependent behavior checks remained unexecuted. This case distinguishes selection of an execution lane, evidence about a test run, and delivery of a working CLI.

### Paired model observations

The recorded comparison used agy 1.5.23, `gemini-4-neon-high`, one attempt per cell and the final acceptance contract above. Each cell started from a fresh workspace and had 180 seconds. [Six result rows, including both offline probes](results/phase_a_baseline.jsonl)

| Task | Ordinary agent | Same agent with LCB CLI |
|---|---|---|
| Queue review | Accepted, 8/8 checks, 49.36 s | Accepted, 8/8 checks, 89.57 s. The trace contained four distinct LCB commands |
| CLI from scratch | Timed out at 180 s. No exported entry point | Timed out at 180 s. Two distinct LCB commands appeared in the trace. No exported entry point |

Both agents identified the duplicate effect and correctly retained the guarded handler. Neither delivered an executable CLI within the recorded budget. One paired observation leaves the effect of LCB on model reliability unresolved. During development a preliminary ordinary-agent trial left a CLI that passed the earlier checks at timeout. The published comparison uses the final judge, which also exercises new IDs on subsequent imports, independent writes to two stores and multiple invalid record shapes.

## Discovery measurements

Run `python3 tests/scenarios/run_eval.py --discovery --models strong --jobs 1 --out /tmp/discovery.json`
in an isolated evaluation environment. Discovery writes one JSON object. Inspect the report even on exit 1.

- `valid` means the declared observations arrived with successful transport. A measured miss stays in the denominator.
- `model_verified` requires a single observed identity matching the attempted model. Missing or contradictory
  evidence cannot be replaced by the requested name. A verified quota fallback still belongs to a different cohort.
- `qualified` (exit 0) requires valid transport, both positive and negative controls, the requested primary model,
  and exact agreement on every declared prompt. `qualification_issues` explains exit 1. This checks the supplied
  fixtures only. Generalization and release thresholds require separately registered experiments.

One discovery file represents one arm, model class and repetition (defaults: full, strong, 1).
Use distinct invocations and output files for other cells. A matrix, repeated selection flags,
or unsupported task-mode options fail with usage status 2 before the runner starts. Ordinary
task evaluation keeps its multi-arm, multi-model and three-repetition defaults.

Task summaries separate the requested and observed model, fallback route, hook configuration,
verification state and full provenance. The short digest is for display only. Pass^3 requires at
least three observations and distinct repetition numbers when recorded. Unknown identities and
failed identity checks cannot establish this rate. Historical class-only rows retain their
descriptive statistics under a legacy label. They do not establish a qualified run.

Replay a saved discovery report offline from its original revision with the same inputs.
For the one-worker example use `python3 tests/scenarios/verify_discovery.py /tmp/discovery.json --jobs 1`.
Supply the same tasks file, model override, arm and timeout if customized. Exit 0 means verified
fixture agreement, 1 a verified non-qualifying observation and 2 insufficient or mismatched
evidence. Old reports remain readable as historical data. The verifier compares recorded
attempts, bound reads and aggregate scores against the selected corpus, source hashes and
settings. Local digests do not prove who generated a receipt or that runs were independent.

### Diagnostic reference evidence

The run profile pins each packaged Markdown reference by repository-relative path,
SHA-256 and byte length. Only a completed read returning the entire matching text
earns a `reference_reads` entry. The native runner binds source and installed paths
before dispatch and accepts direct file reads or a single plain `cat`. Partial or
decorated output, errors and planner mentions earn no credit. Pi replay rejects a
successful reference receipt with an unknown path or mismatched hash.

Discovery reports sum `reference_usage.reads`, `unique_files` and `bytes` across
attempts, including quota retries. Repeated reads cost bytes each time. These
counts are a lower bound on observed full reads. Total tokens and time apply to
the whole session. A reference read cannot trigger a skill or qualify a run.
Use the original checkout for historical measurements without this evidence.

### Offline replay of the Pi routing baseline

Use the pre-reference report checkout `65d6c0630c8a8384c1e830426b1107e1d1adc9f6`
for both commands below. Keep current skills and their scorer together for new runs.

Recompute both [December 19 corpora](results/pi_discovery_20261219/manifest.json) from the repository
root with the development dependencies installed. The command makes no network or model calls.

```sh
python3 tests/scenarios/score_pi_discovery.py tests/scenarios/results/pi_discovery_20261219 \
  --revision 7315ed46962c00be48ac9501b90aee0f9b1b2875
```

Replay the [independent repeat](results/pi_discovery_0b1e4ab/manifest.json) with the same
profile and a new source revision. It also exits 1. The JSON session that reached the
request cap was `d07` in this run and `d03` in the earlier one.

```sh
python3 tests/scenarios/score_pi_discovery.py tests/scenarios/results/pi_discovery_0b1e4ab \
  --revision 0b1e4ab4f1a9bdf894771587026a332cf3eaee34
```

Keep the replay tool and receipts from this report together. The revision pins the measured
inputs and shared scoring logic. Replay compares the local bytes of both corpora, all seven
skill files and `run_eval.py` to the recorded hashes. A future change to these inputs requires
a new run or replay from this report's checkout. Exit 2 indicates inconsistent evidence.
Exit 1 is expected for this baseline. Inspect each corpus separately for invalid sessions
and routing errors. Exit 0 requires every expectation in both corpora to pass.

Pi 1.9.1 ran one fresh session per ID with only `read`, the seven skills mounted read-only
at `/skills` and an empty read-only working directory. Network access was restricted to a
local relay for the selected model. The relay capped each session at eight upstream requests,
with 1,200 output tokens per request, temperature zero, thinking off and a 105-second session
timeout. The order was a seeded shuffle (Python `random.Random(20261219)`) of JSON then YAML
cases. The prompt contained the original text and the fixed plan-only suffix in the manifest.
No case IDs or expected labels were supplied as instructions.

The [observations](results/pi_discovery_20261219/observations.jsonl) retain hashed upstream
request IDs, observed model names from both the stream and Pi, completion status, usage,
elapsed time and skill read receipts. A hit requires a successful read of the canonical file
whose returned text matches its full SHA-256. A failed read or a mention in prose earns no hit.
The YAML `expected_skill` field determines the target, including referrals from one skill's
negative examples to another skill. The two corpora share a prompt and stay separate.

### Supplemental routing controls

For a new extended run, use `profile(revision, with_controls=True)` and
`corpus(with_controls=True)` from `score_pi_discovery.py`. Send only each prompt and
the fixed suffix to Pi. The [22 controls](routing_controls.json) cover 16 positive
routes and six requests that should select no skill. In particular, h00, u00 and
u02 exercise delayed callbacks across lifecycle changes. Case h06 asks whether a
cross-package edit should be split into waves.

Pass `--with-controls` during offline replay. This pins the supplemental file in the
manifest and requires 83 unique case IDs in one run. Request receipts must be unique
across all three groups. The original 61-case profile still replays without the flag.
A subset cannot qualify as the extended run.

Replay the [extended run](results/pi_discovery_44573ab/manifest.json) at the
measured revision using the report checkout. Expect three qualified groups
(26 JSON, 35 YAML, 22 controls) and exit 0.

```sh
python3 tests/scenarios/score_pi_discovery.py tests/scenarios/results/pi_discovery_44573ab \
  --revision 44573ab9646bbd95a5d24b5dda5fb5c2b8f38dc8 --with-controls
```

## Independent evidence checks

Run `python -m pytest -q tests/unit/test_reference_checks.py tests/unit/test_evidence_graph.py`
with the development dependencies, Git, SSH signing tools and working bubblewrap.
These controls use disposable projects and local transcripts. They never call a model.

- `compare_execution.py` compares the serial and parallel CI sample's JUnit counts
  with complete controller call events. It counts failures and xpasses, excludes
  skips and xfails, and rejects empty, interrupted or incomplete samples.
- Pi replay also reconstructs hit, exact, misfire and false-trigger sets from successful
  full skill reads by case ID. A discrepancy is an evidence error (exit 2). A valid
  measurement with a routing miss still exits 1.
- `reference_checks.project_snapshot` takes trusted schema-checked spec bytes, a fresh
  unaligned project receipt and separately obtained Git, signer and checker identities.
  It rebuilds every expected observation and result digest. It does not authenticate
  the inputs or replace the signed clean-room run.
- `evidence_graph.shadow` compares two such snapshots after both runs. A wave key
  covers global declarations, its claims and all upstream keys. The report separates
  structural matches from results with identical spec bytes and external bindings.
  It never infers independence from file paths, skips a check, fills missing evidence,
  or permits an old receipt to authorize acceptance.

## Offline R3 controls

With Git, working bubblewrap and the development test dependencies, choose a new directory
and output file outside the checkout. Run this command from the repository root.

```sh
python tests/scenarios/r3_controls.py --workdir /tmp/lcb-r3-run --output /tmp/lcb-r3.json
```

The driver runs the pinned pytest cases in a clean home. The OpenCode delivery fixture uses
a loopback server. No model credentials are needed. The output is a single hermetic
observation. In the work directory, `repo` contains a Git commit with the queue corpus,
recipe hashes, `journal.json` and `controls.jsonl`. Use that repository for conformance
preregistration and recording. Register one attempt with the two zero-count gates
`false_accepts` and `duplicate_integrations`. These controls have no seeded recall denominator.

An unavailable replay, a skip or incomplete evidence returns exit 3. Inspect the diagnostic
and use fresh paths for a retry. The driver preserves existing evidence.

## Optional Python call coverage

For a cooperative project with standard-library `unittest` cases under `tests/`,
run the adapter from the LCB repository root. Supply individual tracked files.

```sh
python3 -I tests/scenarios/python_call_coverage.py --repo /path/to/project \
  --ref HEAD --targets calc.py stats.py --timeout 30
```

A fresh isolated interpreter discovers the tests on the committed snapshot.
The JSON report identifies the adapter, Python version, commit, file hashes,
passing tests and each top-level function definition. A function counts once
if the profiler observes a call in the main thread during a passing test,
including setup and teardown. Imports before test execution, methods, nested
definitions, subprocesses and worker threads are outside this measure.

Exit 0 with `measured` can include zero calls. A missing or empty target, no
passing tests, a failed baseline, interrupted profiling, isolation failure or
timeout yields `no_data` and exit 5. The runner consumes no saved coverage.
Tests and instrumentation share an interpreter. A call alone demonstrates
neither an assertion nor fault detection. Keep the result outside release
decisions and required CI commands.

## Public example sensitivity and checkpoint order

Use the development dependencies, a standalone checkout, SSH signing tools
and working bubblewrap. The small regression tests include one real signed
expectation change and a run journal. The optional command then runs 18
installed `project check` invocations on disposable math projects.

```sh
python -m pytest -q tests/scenarios/test_claim_sensitivity.py tests/scenarios/test_claim_history.py
python -I tests/scenarios/claim_sensitivity.py
```

- **Expectation control.** On an unchanged program, a change to one expected
  value first invalidates the old signature. After a new fixture signature
  only the intended step fails. The observed value and unrelated checks stay
  identical. An equivalent spelling of the operand still passes.
- **Implementation controls.** The same six commits run with two distinct
  answers, then an additional zero case, then a negative second operand.
  Only the product expression varies. The original and an equivalent
  implementation must survive. The four known faults have specific failing
  steps. The report counts each fault once per set and shows which faults
  each added example reveals. The denominator for each rate is child CPU
  time for all six checks in that set, excluding packing and signing.
  An invalid baseline, missing step, changed snapshot, refusal, timeout or
  infrastructure error prevents a complete score. These public controls
  measure the fixture alone. They provide no estimate of project-wide recall.
- **Journal control.** `reference_checks.claim_order` reads trusted, decoded
  checkpoints in chronological order, with independently supplied tip and
  task IDs. At the first integration of a task, the preceding checkpoint must
  hold its matching claim, worker and token. Extra checkpoints may retain the
  claim. A broken chain is insufficient evidence. The control uses a disposable
  local journal and keeps no new event history. It cannot authenticate a journal
  or establish the order of client actions absent from that journal.

These measurements grant no acceptance or release authority.
