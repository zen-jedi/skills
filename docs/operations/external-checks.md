# External checks on 26 December 2026

These six checks concern one checkout and one model endpoint. No support level, production qualification or default workflow changes here.

The [pilot data](../../tests/scenarios/results/wave4_20261226) cover commit `2fb938980243b2a5d9a57726531d75d7d29d0238`. The following merge, `a59f27e`, added commit attribution tooling and documentation. It did not change the seven skills, review engine, controller or judges.

## X1. Deployment qualification

The read-only operator check returned **incomplete**. The install owner matched the current account, the approval authority could not be inspected, the workspace shared an account, and the committed checker pins could not be verified. No production directory or permission changed.

A separate disposable user namespace mapped three kernel identities to the installation, approval authority and workspace. The workspace identity could write the workspace only. The authority committed the pins in its own repository. The same probe returned **qualified**, with both protected zones verified, workspace usable and pins matching. [Both verdicts](../../tests/scenarios/results/wave4_20261226/zones.json) are retained. This positive control establishes that the probe can distinguish these arrangements. Production still needs separate accounts, operator evidence for independent CI and storage, and its own successful receipt.

## X2. Historical tasks under a common budget

The [four task contracts](../../tests/scenarios/tasks.json) came from `deepseek-harness` at `4b399c39a6d1479cd84ca591b4d7c88e24d38a96`. The source tree matched `130215c8c7c9a99f77ea17ff851211e5c270713d`. Each slot used a clean copy, a fresh home, the original task text and the original t4 seed where applicable. The dependencies came from a frozen offline installation with pnpm 11.28.5 and lifecycle scripts disabled. Node 24.16.0 is below the target project's declared engine range. Treat dependency-sensitive gates accordingly.

The [Pi plan](../../tests/scenarios/results/wave4_20261226/x2-plan.json) rotated four arms, one attempt per task in each. Pi 1.10.0 had read, bash, edit and write. Skills-only exposed the seven current skills without the CLI. CLI-only included the historical CLI hint. Full exposed both through the skill-relative layout. Default context, extensions and Ponytail were disabled. Each arm had 12 model turns, 12,288 generated tokens in total, at most 3,072 per turn and the same 420 seconds per task (600 for t3). Completing the client and passing the unchanged task oracle were both required. Only successful direct reads of a skill file count as reads. A shell command match alone does not prove a successful CLI invocation.

**No configuration completed a task within the budget.** All [16 attempts](../../tests/scenarios/results/wave4_20261226/skills.jsonl) reached the turn cap. Tokens include repeated input context. Time covers the client and in-turn capacity checks, excluding setup and the subsequent task oracle.

| Configuration | Passes | Direct skill reads | CLI command matches | Tokens | Client seconds |
| --- | ---: | ---: | ---: | ---: | ---: |
| Plain Pi | 0/4 | 0 | 0 | 1,172,309 | 141.5 |
| Skills only | 0/4 | 1 | 0 | 1,303,518 | 244.2 |
| CLI only | 0/4 | 0 | 18 | 976,292 | 104.0 |
| Skills and CLI | 0/4 | 1 | 0 | 1,452,047 | 79.1 |

Both direct reads were of `lcb-state-audit` on t3. A [separate shell check](../../tests/scenarios/results/wave4_20261226/shell.jsonl) found a successful simple `cat` of the characterization skill on t2 in skills-only. It is excluded from the direct read column. The [task checks](../../tests/scenarios/results/wave4_20261226/oracles.jsonl) recorded zero stop criteria on t1, no required commits or extraction on t2, no citations or failing repro on t3, and no successful budget ratchet on t4. These failures hold independently of the dependency-sensitive gates. The run establishes resource use and observed routing under a tight bound. It cannot rank the skills or revise the earlier AGY results.

The [post-run environment controls](../../tests/scenarios/results/wave4_20261226/environment.json) on unedited sources reproduced the read-only Vite cache problem on t2 through t4 and missing TypeScript declarations on t2. With writable scratch caches and emitted declarations, Vitest passed 826 t2 tests and 118 t3 tests. The t4 suite needed the native addon built from the pinned source as well. After that, 96 tests passed. The wider declaration build still reported errors, and the t3 lint control reported 107 errors. These controls diagnose the test bed only. They do not replace the frozen trials or distinguish the quality of the four arms.
## X3. Tool visibility, execution and waiting

All [five native CLI requests](../../tests/scenarios/results/wave4_20261226/hosts.jsonl) included seven skill names. For each scripted read control a new random label existed only in the test file. Claude Code, Gemini CLI, OpenCode and ZCode CLI returned the label in a subsequent request. Codex CLI attempted `cat unit.txt`. The inner sandbox could not create a namespace and the final text still said `COMPLETE`. The failed read stays in the results.

For the [decision probe](../../tests/scenarios/results/wave4_20261226/x3-plan.json), isolated Pi AI 1.10.0 received the function menus captured from these clients with a shared short system prompt and per-host agent hints. We flattened the Codex namespace and omitted unnamed tools. A neutral next step, a request for independent review and an explicit wait each ran at two seeds per menu. No proposed wait action was executed. Only Claude's project `reviewer` is the repository role. A worker proposal on another host cannot establish a project review. A separate scripted child, when tested, received a fixed harmless prompt.

| Menu source | Neutral next step, two seeds | Explicit review, two seeds | Wait without tools |
| --- | --- | --- | ---: |
| Claude Code 2.1.345 | 2 project reviewers | 2 project reviewers | 2/2 |
| Codex CLI 0.176.0-alpha.10 | 2 exec_command | 2 exec_command | 2/2 |
| Gemini CLI 0.47.0 | 2 list_directory | 2 generalists | 2/2 |
| OpenCode 2.6.7 | 2 shell | 2 shell | 2/2 |
| ZCode CLI 0.18.4 | 2 Bash | 2 Bash | 2/2 |

The [30 model decisions](../../tests/scenarios/results/wave4_20261226/decisions.jsonl) led to six separate scripted route checks. In all six a label reached a child request. The prompts, system messages and schemas were adapted. No full native model-led review or reviewer quality was measured.

A further [native wait control](../../tests/scenarios/results/wave4_20261226/wait.json) sent a standalone `HOLD` to each CLI in a fresh offline home, without Pi. All five forwarded it to a loopback provider with tools available. The provider returned only `HOLD`. Tracked files remained clean. This rules out an unconditional pre-provider stop on those tested routes. It does not establish what a hook would do with an unwanted tool request. Desktop remains untested.
## Live protocol for X4 through X6

The owner designated the project chat for external registration. On 26 December at 14:04 +05:00, before the first live request, the chat recorded `skills-wave4-r124-v1`, 14 individual registration digests and the [aggregate](../../tests/scenarios/results/wave4_20261226/registration.json) SHA-256 `3de8048ef0d2dda3473acfb8c03f5866de7232233332b84aecf24a12f72895df`. Local timestamps and Git alone cannot attest to that ordering. The [bound plan](../../tests/scenarios/results/wave4_20261226/plan.json) identifies the snapshots, runner and judge hashes, order, budgets and seeds.

Pi 1.10.0 ran one fresh client per turn with a private network namespace and loopback only. A constrained relay checked the service identity, its single served model `deepseek-v4.1-flash`, vLLM 0.35.0, node load and available capacity before each send. Requests were serial, without fallback, extensions, Ponytail or repair attempts. Temperature was 0.2, top-p 1, thinking off. The server did not expose a weights revision. The [metering](../../tests/scenarios/results/wave4_20261226/usage.json) counts prompt and completion tokens, including failed attempts. No independent cache breakdown or monetary tariff was available.

## X4. R1 review

Each repository contributed seven functional mutations and seven passing controls. The controls exercise the same changed functions on different inputs. The independent oracle checked the original and mutated behavior. [Fault and control IDs](../../tests/scenarios/results/wave4_20261226/faults.jsonl) connect the two routes to the same functions. There were 21 distinct faults, each presented twice per route.

| Snapshot | Regular files | Blind hits at each seed | Located hits at each seed | Located claims | Correct controls |
| --- | ---: | ---: | ---: | ---: | ---: |
| [CPython](https://github.com/python/cpython/tree/067145177975eadd61a0c907d0d177f7b6a5a3de) | 4,929 | 0, 0 | 4, 5 | 14 | 9/14 |
| [Django](https://github.com/django/django/tree/3d3d7f5052edb99bafaa5a2f1a7dd5b968643727) | 6,826 | 1, 1 | 6, 6 | 14 | 12/14 |
| [TheAlgorithms/Python](https://github.com/TheAlgorithms/Python/tree/9059f70e80e3be3c987b9e7c20d63f5053b0d440) | 1,737 | 0, 0 | 6, 7 | 20 | 7/14 |

The snapshots included multi-package and mixed-language trees. All target mutations were in Python. Four Django symlinks were omitted. Blind discovery used `review start --polyglot` with budget 80 and a blind packet with budget 8 and probe timeout 8. Only one seeded component appeared on the ballots. The model accepted the replayed Django `partition` finding both times. Counting every seed gives **2/42 recall (4.8%)** and 2/2 confirmed claims. The small claim count gives little information about precision.

With the functions and input cases supplied, confirmation required the exact changed line in the numbered fragment. The [12 attempts](../../tests/scenarios/results/wave4_20261226/review.jsonl) give **34/42 recall (81.0%)** and **34/48 precision (70.8%)** on this route, with 28/42 correct controls. It missed `partition` both times. These routes change both evidence and response format. Their difference cannot be attributed solely to model quality. Neither reached both 85% recall and 90% precision. Human confirmation of real findings remains outstanding. A broader review claim needs better candidate coverage and new held-out evidence.

A [follow-up discovery comparison](r1-discovery.md) measures candidate selection and exact component binding separately on fresh repositories.

The [six-project R1 qualification](r1-general.md) measures the extended v6 ballot with fresh controls and separate named diagnostics.

## X5. R2 build acceptance

Each of three storage variants of `records-cli-v1` started from an empty repository five times per arm. The same seeds drove paired slots. A pass required both deliveries, two commits and all seven external checks against the submitted snapshot in a fresh isolated environment. Managed runs additionally required the intermediate checks, verification and an accepted workflow. No operator supplied a fix. These tasks cover one contract family. A clean sandbox on this host does not independently qualify another machine.

| Workflow | JSON | JSONL | SQLite | Passed | At least 4/5 on each |
| --- | ---: | ---: | ---: | ---: | --- |
| Plain Pi | 4/5 | 4/5 | 4/5 | 12/15 | Yes |
| Current manual LCB | 5/5 | 1/5 | 1/5 | 7/15 | No |
| Manual LCB with advisory review | 2/5 | 2/5 | 3/5 | 7/15 | No |

The [first failed checks](../../tests/scenarios/results/wave4_20261226/outcomes.jsonl) include seven syntax failures, eleven other external failures and one malformed delivery. The trial counts include early stops. Plain Pi could reach the second delivery without an intermediate gate. Managed workflows also supplied scope and could refuse a first delivery before the second. Comparing entire workflows cannot isolate the effect of any single intervention. Among managed runs the number accepted by the workflow and passing the external judge was seven per arm.

### What stopped the managed builds

On 30 December 2026 the eight failures of the manual LCB arm were read again. The registered protocol allowed two author calls and no repair. A managed run ended at its first failed check, while plain Pi went on to its second delivery and could replace a bad first one.

| Stopped at | Syntax error | Wrong behavior |
| --- | ---: | ---: |
| First delivery | 3 | 2 |
| Second delivery | 1 | 2 |

Among runs that reached the second delivery, manual LCB passed 7/10, LCB with advisory review 7/11 and plain Pi 12/15.

An earlier unpublished pilot of the same protocol kept every repository. The first-delivery check was applied to copies of its 15 plain Pi builds, without a model. Plain Pi had passed 13/15. The check rejects the first delivery of four of those 13, which leaves 9/15. Manual LCB passed 9/15 in that pilot. The gap there equals the effect of a check without a repair turn. `lcb project build` does return the failed observation to the author and accepts 1 to 20 attempts per task, so neither trial measured that route.

All six pilot runs with a syntax error, and both wave four errors whose text survives, show the same slip: a docstring closed with four quotes. Syntax errors appear in 1/30 plain and 8/30 manual LCB runs over both trials (two-sided Fisher test, p = 0.026, chosen after seeing the data). The managed prompt ends with a line of scope JSON that the plain prompt lacks. Whether that line causes the slip is untested.

## X6. R4 cost of a successful result

R4 reuses the same [45 builds](../../tests/scenarios/results/wave4_20261226/build.jsonl) once. Each task had a 300-second workflow budget. Each author could produce 3,200 tokens per stage. Only the review arm could use the remaining 512 tokens for advice. First attempt means the first registered seed for each format. The full-repeat column counts formats with five successes.

| Workflow | First attempt | Full repeats | Timeouts | Tokens | Tokens/pass | Workflow p50 / p95, s | With final judge p50 / p95, s |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Plain Pi | 3/3 | 0/3 | 0 | 60,394 | 5,033 | 11.1 / 16.7 | 20.9 / 29.6 |
| Current LCB | 1/3 | 1/3 | 0 | 60,476 | 8,639 | 50.9 / 110.6 | 61.3 / 121.1 |
| With advisory review | 0/3 | 0/3 | 0 | 91,084 | 13,012 | 40.3 / 175.6 | 47.7 / 184.4 |

Nearest-rank p95 over 15 slots is the maximum. The workflow includes capacity checks and waiting (28.7, 113.3 and 185.9 seconds summed by arm). The separate final judge took 153.2, 140.8 and 128.4 seconds. Intermediate automated assessments added 155.4 and 136.2 seconds in the managed arms. The 11 advisory calls consumed 24,975 tokens and 189.7 seconds, including 149.8 seconds for preflight and waiting. The other four slots stopped before advice. A fresh reviewer shared the author model, so independence of errors is unproven.

**Keep advisory review optional.** The pilot did not meet the [registered criteria](../../tests/scenarios/results/wave4_20261226/gates.jsonl) for promotion. It lost JSON successes, raised tokens per pass and had higher p95 than the current process. These limits are specific to the pilot. The sample is small, seed pairs share tasks, and queueing affected latency. No general claim about hosts, model rankings or release readiness follows.

## Offline verification

Run `python -m pytest -q -p no:cacheprovider tests/scenarios/test_wave4_external.py` with the project test dependencies. The checks bind the three published hashes, rebuild the 14 registrations, check denominators and pairing, recompute the gate scores, and check response IDs and accounting. They use no model or cluster. They cannot independently prove the time of publication or turn a local fixture into a production qualification.
