# lcb Support Matrix

Verified against clean-room probes on Linux (`Python 3.14.4`, `git 2.53.0`). The tables distinguish client discovery, observed callbacks and release qualification. A version requirement alone does not establish platform support.

## GLM-5.3 same-SHA review qualification · 4 December 2026

**Archived candidate `77f9d5a` passed blind acceptance with 40/40 required behaviors and 3/3 complete repositories.** The final 63-cell matrix used OpenCode 2.4.3 and self-hosted `vllm/glm-5.3` with pinned snapshots, owner checks and seeds, temperature 0.7, 12 agent steps, 262,144 context and 32,768 output tokens. Workflow and assessment each had 300 s. There were six build workers and three review workers. The candidate blind route had one model turn, eight modules and two replays of up to eight seconds each. Its Low reasoning variant requested a JSON schema that admits literal votes, extra findings and explicit uncertainty. All other arms and routes retained their default settings. [Frozen protocol](tests/scenarios/release_matrix/protocol.json) · [Pinned final candidate and variant](tests/scenarios/release_matrix/caller.json)

Earlier matrices: commit `0be12d3`, `codex/review-stable`. The previous release rows below use `release_matrix_transcript`. The structured verdict rows use `release_matrix_stable`. The forward caller rows use the final matrix. [Final matrix summary](tests/scenarios/results/release_matrix_caller/summary.json)

| Candidate | Blind defects / 20 | Working / 20 | Correct / 40 | Blind / 3 | Named / 3 | Build / 15 |
| --- | --- | --- | --- | --- | --- | --- |
| Previous release | 10 | 10 | 20 | 1 | 1 | 15 |
| Structured verdict | 12 | 13 | 25 | 1 | 1 | 15 |
| Forward caller | 20 | 20 | 40 | 3 | 3 | 14 |

### Blind review by repository

| Repository | Final defects | Final controls | Seconds, previous / structured / caller | Final outcome |
| --- | --- | --- | --- | --- |
| networkx | 6 | 6 | 186.3 / 53.8 / 83.5 | pass |
| boltons | 7 | 7 | 56.6 / 57.7 / 192.6 | pass |
| more | 7 | 7 | 68.6 / 301.5 / 24.1 | pass |

The previous and structured timing columns use the blind candidate cells in the two earlier matrices at `0be12d3`. The caller column uses the final blind cells. [Final cells](tests/scenarios/results/release_matrix_caller/runs.jsonl)

NetworkX closed 12/12 in 83.5 s. Three fresh observer executions at `46020d9a7` produced the same 16 public checks, packet ID `05ae712be26a53fd` and prompt digest. An independent clone with no coordinator journal reopened the seal on two cores and verified the same packet and prompt. Discovery pins Python hash order and bounds native numerical thread pools inside its sandbox. The envelope records timing-dependent probe gaps separately. Cold regeneration with an expected ID detects an evidence change, and seal reuse retains the original observations when execution resources differ. [Cold runs](tests/scenarios/results/release_matrix_caller/same-sha.json) · [Independent clone](tests/scenarios/results/release_matrix_caller/seal-consumer.json)

Boltons closed 14/14 in 192.6 s. In the earlier structured matrix, GLM endorsed both `indent` cases and disputed the repeated-separator finding, citing the reverse converter and the documented contract (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_stable/blind-diagnostics.json`). The final trial used only the forward converter. Registering classes for `complex_tokenizer` and `complex__tokenizer` gave both the name `ComplexTokenizer`. A lookup for the first class returned the second. A third, distinct class resolved correctly. GLM explicitly endorsed the finding and the working control. The frozen reference also distinguishes the two names, and independent replay of the caller and predicate is recorded for both revisions. [Model submissions](tests/scenarios/results/release_matrix_caller/submissions.jsonl.gz) · [Independent behavioral replay](tests/scenarios/results/release_matrix_caller/public-witness-replay.json)

More-itertools closed 14/14 in 24.1 s. The earlier structured matrix recorded a blind deadline at 301.5 s (earlier matrices: commit `0be12d3`, `codex/review-stable`, `release_matrix_stable/runs.jsonl`). Public documentation supplied independent expectations for repeating an empty input, differentiating a constant and evaluating a polynomial at unity. Those replayed checks entered the same single-turn ballot as the package's public tests. The assessor reproduced all 40 frozen reference outcomes after submission. Each case counted toward the blind score only if its original submission contained a matching claim and source location. These results measure the three pinned repositories. [Claim-by-claim decisions](tests/scenarios/results/release_matrix_caller/decisions.json) · [All 40 reference checks](tests/scenarios/results/release_matrix_caller/owner-replay.json)

### Builds and failures

| Arm, final matrix | Blind / 3 | Named / 3 | Build / 15 | Failed cells by category |
| --- | --- | --- | --- | --- |
| plain | 0 | 3 | 3 | 7 × answer_format, 5 × deadline, 1 × owner_checks, 2 × incomplete_or_incorrect_review |
| main | 0 | 2 | 3 | 11 × answer_format, 2 × deadline, 1 × verification_gate, 2 × incomplete_or_incorrect_review |
| candidate | 3 | 3 | 14 | 1 × contract_failed |

Across all arms of the archived final matrix, 31/63 cells passed. Its `main` arm used baseline `60424ea`. Candidate builds passed JSON 5/5, JSONL 4/5 and SQLite 5/5. JSONL seed 613 failed the shared sorted-persistence contract (`persist_sorted`) and exhausted its allowed delivery attempt. The assessor replayed 14 release receipts, matched 15/15 histories to their journals and recorded 0 duplicate integrations and 0 false accepts. Raw named replies classified 20/20 defects and 20/20 controls correctly. [All final cells and failures](tests/scenarios/results/release_matrix_caller/runs.jsonl)

### Recorded cost and verification

| Population | Sessions | Steps | Incomplete | Input | Output | Reasoning | Meter USD |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Previous release | 87 | 197 | 6 | 2,461,417 | 78,529 | 466,647 | $0.00 |
| Structured verdict | 93 | 198 | 15 | 2,759,460 | 78,334 | 477,011 | $0.00 |
| Forward caller | 88 | 199 | 7 | 2,941,725 | 71,550 | 473,535 | $0.00 |
| Format checks (2 unscored) | 2 | 2 | 0 | 1,018 | 76 | 233 | $0.00 |
| Both new matrices and format checks | 183 | 399 | 22 | 5,702,203 | 149,960 | 950,779 | $0.00 |

Earlier matrices: commit `0be12d3`, `codex/review-stable`. The two unscored probes are recorded in `release_matrix_stable/format-smoke.json`. The combined row adds the structured matrix, the final matrix and those probes. The final matrix alone reported $0.00 on the OpenCode meter. GPU operating cost is unknown without a local tariff. Interrupted steps may lack usage counters. The archived candidate `77f9d5a` passed 1,356 tests and strict validation. All scored submission digests, historical case labels, session IDs and assigned variants were checked. Each accepted candidate reply was expanded again against the original coordinator journal. [Candidate checks](tests/scenarios/results/release_matrix_caller/candidate-tests.json) · [Per-claim decisions](tests/scenarios/results/release_matrix_caller/decisions.json)

## Measured support update · 11 December 2026 (historical `ba3442c` tree)

On 2026-12-11 the frozen stage-H release protocol was re-run at the historical tree of candidate `ba3442c` (tree `03d8681`, identical to the tree of merge `29ab9dc`; frozen main `60424ea`): 63 cells at one attempt per cell, byte-identical frozen scorer (`366e690b…`), frozen protocol and labels pin, and a fresh adjudication of this run's blind proposals — no historic decisions reused. 23/63 cells passed; the 40 failures were 32 × `deadline`, 5 × `answer_format` and 3 × `incomplete_or_incorrect_review`, with 0 false accepts and 0 duplicate integrations. Builds passed 15/15 (candidate), 2/15 (plain) and 0/15 (main). The candidate blind route passed 1/3 repositories — `blind-networkx` with all 12 labeled cases resolved, `blind-boltons` on deadline, `blind-more` as an incomplete review — for a blind group recall of 0.3 at precision 1.0; candidate named review resolved 28/40 (recall 0.7, precision 1.0). The elevated deadline rate coincided with other agent sessions sharing the same LAN vLLM frontend during the live window; this is recorded only as a potential confound, with no causal claim. The scope of this record is restricted to support and comparison with the published `77f9d5a` qualification above (the 4 December records and labels are unchanged): **no performance qualification, release gate or acceptance threshold is claimed or implied for this run or for the branch carrying this record, and the published `77f9d5a` qualification remains the only qualified candidate.** [Summary](tests/scenarios/results/release_matrix_ba3442c_20261211/summary.json) · [63 rows](tests/scenarios/results/release_matrix_ba3442c_20261211/runs.jsonl) · [Fresh decisions](tests/scenarios/results/release_matrix_ba3442c_20261211/decisions.json) · [Pins and digests](tests/scenarios/results/release_matrix_ba3442c_20261211/provenance.json)

| Measurement | Published `77f9d5a` run (4 Dec) | Fresh `ba3442c` run (11 Dec) |
| --- | --- | --- |
| Pass | 31/63 | 23/63 |
| Deadline failures | 7 | 32 |
| Answer-format failures | 18 | 5 |
| Elapsed / per-cell p50 / p95 | 1263.2 s / 125.8 s / 300.0 s | 1927.6 s / 300.0 s / 327.5 s |
| Candidate build | 14/15 (1 `contract_failed`) | 15/15 |
| Candidate blind recall / precision | 1.0 / 1.0 | 0.3 / 1.0 (1/3 cells) |
| Candidate named recall | 0.7 | 0.7 |

Two same-day supplementary checks, each a single observation (n=1) per cell under a matched budget, complete the record. The Phase A paired replay (host pi 1.8.0 + local glm-5.3, 180 s paired budget) re-ran the existing scenarios, not a new genuine test suite: `greenfield-baseline` passed 7/7; both review cells failed at 1/8 checks because the required single JSON object was embedded in prose, so the frozen judge parsed `{}` (extracting the fenced payload alone yields 8/8, a diagnostic, not a verdict); `greenfield-cli` timed out at 180.02 s with no deliverable. No effect claim is drawn. The 21-cell mixed-language live check (7 blinded `simplejson` v3.20.1 snapshots × 3 arms, machine-only tally, no verdict) measured seeded-variant recall 4/4 (plain), 4/4 (main) and 0/4 (candidate), with zero defect claims on the pristine and control snapshots in every arm; the candidate's 0/4 reflects this run's qualification surface (Python-doctest discovery produced no confirmable defect options on this corpus, `no_source_analyzer` on non-Python files), not a generalized language verdict. On this branch `review expand` now also carries recorded `coverage` and `probe_diagnostics` through to its public output ([README](README.md)); deciding a grounded defect or guarded verdict still requires the existing owner contract (`review report` / `project accept`). Reproduction commands are recorded once in the run record README; a full re-score needs the private audited workspace outside this repository. [Phase A rows](tests/scenarios/results/phase_a_2026-12-11_pi-glm-5.3.jsonl) · [simplejson tally](tests/scenarios/results/polyglot_live_20261211/machine-tally.tsv) · [Tally pins](tests/scenarios/results/polyglot_live_20261211/provenance.json) · [Run record](tests/scenarios/results/release_matrix_ba3442c_20261211/README.md)

## Measured support update · 11–12 December 2026 (PR #38 tree `cfdae2c`)

On 11 December 2026 UTC (the local Asia/Almaty clock crossed midnight into 12 December during the run) the frozen stage-H release protocol was re-run at tree `cfdae2c`: the tested PR #38 HEAD was `9e313ca`, and PR #38 was merged into main as merge commit `908c783`, which carries the same tree `cfdae2c` (frozen main `60424ea`; plain arm) — 63 cells at one attempt per cell with the byte-identical frozen scorer and a fresh adjudication of this run's blind proposals. 34/63 cells passed; the candidate arm built 15/15 and resolved named review 40/40 (20/20 seeded defects plus 20/20 controls; recall 1.0, precision 1.0), but its blind route found 13/20 seeded defects (recall 0.65, precision 1.00), below the predeclared ≥0.85 (85%) threshold — so this run claims no qualification, gate or universal support conclusion; the main and plain arms met neither the build nor the recall thresholds. Failures were 15 × `deadline`, 7 × `answer_format`, 6 × `incomplete_or_incorrect_review` and 1 × `verification_gate`, with 0 false accepts and 0 duplicate integrations. The hosted model meter reported $0.00; the GPU time/cost tariff was not measured, and the shared LAN vLLM endpoint was not exclusively reserved for this matrix (the dedicated per-run component was a loopback OpenCode server). The scope of this record is restricted to support and comparison (the 4 December and 11 December records above are unchanged); the published `77f9d5a` qualification remains the only qualified candidate. [Run record](tests/scenarios/results/release_matrix_9e313ca_20261212/README.md) · [Summary](tests/scenarios/results/release_matrix_9e313ca_20261212/summary.json) · [63 rows](tests/scenarios/results/release_matrix_9e313ca_20261212/runs.jsonl) · [Fresh decisions](tests/scenarios/results/release_matrix_9e313ca_20261212/decisions.json) · [Pins and digests](tests/scenarios/results/release_matrix_9e313ca_20261212/provenance.json)

## F3 product integration · 12 December 2026 (OpenCode 2.5.1, ZCode 0.18.4)

Interactive-plugin integration for the actual installed hosts, via documented supported
extension interfaces only ([docs/F3-INTEGRATION.md](docs/F3-INTEGRATION.md)):

- **OpenCode 2.5.1** (`adapters/opencode/server.mjs`, `{id, setup(input)}` via the adapter
  directory's `exports["./server"]`): the packed `--target opencode` bundle loads on the
  real 2.5.1 host. Live routes verified with a local vLLM `glm-5.3` provider in an
  isolated `$HOME`: benign in-scope edit allowed; a synthetic out-of-scope `README.md`
  edit **blocked** through `tool.hook("execute.before")` with the guard reason in the
  tool error (file unchanged); the stop guard **blocked** on a stale verify receipt via
  `session.hook("experimental.idle")` and injected the reason with `session.prompt`
  (the model re-ran `verify`, next idle allowed). `shell.env` does not exist on 2.5.1
  and is not claimed; the legacy `session.idle` event is not emitted by 2.5.1. The 1.x
  load path (`index.mjs`) is unchanged; both share `adapters/opencode/guard-core.mjs`.
  Trusted root: `input.location.project.canonical` → `--project-root`.
- **ZCode 0.18.4 / Desktop 4.2.0**: `adapters/zcode/hooks/hooks.json` verified against
  the 0.18.4 hook Zod schema in `zcode.cjs`; `zcode.cjs plugins validate` accepts the
  packed bundle (exit 0). `${ZCODE_PLUGIN_ROOT}` (0.18.4 alias) and
  `${CLAUDE_PLUGIN_ROOT}` are both expanded. The 12 December run stopped at
  provider setup. See the [21 December CLI checks](#zcode-cli-callbacks-on-2026-12-21).
- **Pack release status unchanged**: `opencode` and `zcode` remain in
  `_UNVERIFIED_TARGETS` (`--allow-unverified` required); the single local live run is
  not a release qualification and no live or pack release claim is made.

## Tier 0 Runtime Baseline

| Component | Requirement | Status | Notes |
|---|---|---|---|
| `scripts/lcb.py` | Python 3.11+ stdlib only, `git` and `ssh-keygen` in `/usr/bin`, `/bin`, `/usr/local/bin` or `/opt/homebrew/bin` (not from `PATH`, except on Windows), POSIX `sh` | Verified on Linux | `17` subcommands (`triage`, `hook`, `scope`, `verify`, `guard`, `ground`, `worktree`, `prove-test`, `validate`, `pack`, `goldfish`, `sandbox-profile`, `run`, `review`, `conformance`, `project`, `deploy-qualify`); AST-checked stdlib-only |
| `schemas/` | JSON Schema drafts (`17` files) | Verified | Covers `adjudication`, `alignment_review`, `conformance_record`, `goldfish_bundle`, `ground_result`, `guard_result`, `pack_manifest`, `policy`, `project_spec`, `project_spec-v2.1`, `prove_receipt`, `release_receipt`, `review_finding`, `run`, `scope`, `triage_result`, `verify_receipt` |
| `adapters/git-hooks/` | POSIX `sh` (`pre-commit`, `pre-push`) | Verified | Delegates to `scripts/lcb.py guard --mode pre-commit\|pre-push`; tested with real `git commit` / `git push` hooks |
| `adapters/github-actions/` | GitHub Actions workflow (`lcb-guard.yml`) | Static / CI Stub | Runs `guard --mode ci --base-ref <base> --run-verify` with `scripts/` taken from the base commit, then `ground --diff ... --check-links`. Authoritative only when the workflow itself cannot be changed by the pull request (see note 7) |
| Reproducible `bare.zip` | `lcb.py pack --target bare --format zip --output PATH` | Verified | Read `files_count` (including `pack_manifest.json`) and `archive_sha256` from the command’s JSON output. The manifest lists each payload file with its mode and SHA-256. Two builds from the same checkout and toolchain must match byte for byte. |

### Process execution by platform

The [Linux CI matrix](.github/workflows/ci.yml) runs Python 3.11 and 3.14.
For a particular revision, check both jobs and their skip lists. The
[Linux reference run at `332aa15`](https://github.com/zen-jedi/skills/actions/runs/50837677466)
does not qualify another OS.

| Entry point | Linux evidence | macOS evidence at `332aa15` |
|---|---|---|
| `prove-test` | [Red on base, green on candidate and empty-test controls](tests/acceptance/phase11/test_u3_prove_test.py) | An external report on 21 December 2026 recorded missing `os.waitid` on Python 3.11.16 and 3.12.14 and a group signal denied on 3.14.7. No native 3.13 result was supplied. |
| Bounded verification in `run drive` and `project build` | [Completion, timeouts and group ownership](tests/unit/test_verify_budget.py) | Unverified in that report. This path uses a pidfd when available. |
| CLI workers in `run drive` | [Output, cancellation and cleanup](tests/unit/test_driver_adapters.py) | Unverified in that report. A worker reply alone cannot establish cleanup. |

For later revisions, the [native process checks](.github/workflows/process-groups.yml)
exercise macOS 15 on Python 3.11–3.14 when these execution paths change.
Read the version and test results for the exact revision. These checks cover
both proof runners, group ownership, cancellation and cleanup with local CLI
workers. They do not qualify a live model, the browser or Linux isolation.
A missing non-reaping wait or unconfirmed cleanup stops the operation.

Commands that require Linux namespaces or Bubblewrap retain those requirements.
The OpenCode HTTP driver has a separate lifecycle. A successful CLI check does
not establish a client's hook coverage.

### Seven-skill inventory on 2026-12-19

At `0b1e4ab`, each client below listed all seven canonical `lcb-*` names.
For each target, run `python3 scripts/lcb.py pack --target TARGET --format dir --output DIR`
in a clean checkout. Add `--allow-unverified` for OpenCode, Gemini and ZCode.
All seven packed `SKILL.md` files matched the source bytes in each bundle. Each
client ran offline in its own Linux namespace with a fresh home and Git project.

| Client | Route checked with the packed directory | Evidence |
|---|---|---|
| Antigravity 1.6.0 | `agy plugin validate DIR --strict --json`, `agy plugin install DIR`, `agy plugin list --json` | One informational logo note. Seven installed files matched the bundle byte for byte. The installer also registered one hook bundle. See the [live Stop check](#antigravity-stop-on-2026-12-20) for the callback results. |
| OpenCode 2.6.4 | Copy the bundle contents into the project, run `opencode serve` on loopback and query `GET /api/skill?directory=PROJECT` | The server loaded `adapters/opencode/server.mjs`. All seven paths and Markdown bodies matched after removing front matter and trimming whitespace. The first successful response was empty. Poll with a deadline for the expected set. |
| Gemini CLI 0.47.0 | `gemini extensions validate DIR`, `gemini extensions link DIR --consent`, `gemini skills list --all` | All seven entries were enabled and pointed into the linked bundle. |
| ZCode 0.18.4 | `zcode plugins validate DIR`, copy the packed `skills/` to the project's `.zcode/skills/`, then run `zcode skills list` | All seven entries had project scope and matched the packed files. Direct `plugins install DIR` treated the path as a marketplace name and failed. |

Repeated on 2026-12-21 at `c94af84` after all seven skill files changed
and nine reference files were added. In each of the four bundles, all
16 paths and their bytes matched the Git tree under `skills/`. The same
comparisons passed for the Antigravity installation and the project copies
used by ZCode and OpenCode. Gemini listed seven enabled skills at the
expected paths in the linked bundle.

OpenCode 2.6.4 returned three empty `data` arrays before returning the seven
entries. Use an authenticated loopback request and check each entry's `path`
and `content`. A successful HTTP status alone does not confirm discovery.

For the ZCode 0.18.4 CLI, mounting the packaged
`<zcode-install>/resources/config/provider/zcode-builtin.json` alongside `resources/glm/`
made the built-in configuration available. In the offline home, a separate
headless prompt reported that no model was selected and reached the timeout.
No ZCode hook callback was observed during that inventory check.

This checks installation or discovery through the listed route only. Model selection,
live tool callbacks and Stop payloads require separate checks. The four-skill results
in the matrix below belong to earlier client versions. Their support ratings still apply.

### OpenCode installation checks on 2026-12-22

The [offline installation check](adapters/opencode/README.md#check-a-fresh-pack-with-a-real-2x-client)
used Linux x86-64, a fresh home, a local scripted provider and the real
OpenCode 2.4.3, 2.5.1, 2.6.4 and 2.6.6 clients. Each packed directory
passed discovery, CLI citation controls, blocked and permitted writes with
disk checks, and the missing-receipt idle continuation in the same session.
On 2.6.6 a global skills path alone exposed all seven skills even without
a CLI. That route provides no evidence of plugin callbacks. The 1.x file
entry point and live model behavior are outside this check. The pack remains
unverified.

### ZCode CLI callbacks on 2026-12-21

At `6637d67`, ZCode 0.18.4 installed the packed plugin from a local
marketplace. The CLI listed all seven skills from the installed directory.
With a scripted loopback provider, PreToolUse allowed an in-scope Bash
write and blocked a protected write. Stop requested another response when
verification was missing and finished immediately with a current receipt.
See the [seven-session check](docs/F3-INTEGRATION.md#zcode-cli-callback-check-on-2026-12-21)
for the controls and limits. In [eight more scripted sessions](docs/F3-INTEGRATION.md#zcode-structured-file-tools-on-2026-12-21)
Write and Edit each changed an ordinary file and preserved a protected one,
both with a forwarding observer and with the system interpreter directly.

At `6f949e9`, a [separate ten-session check](docs/F3-INTEGRATION.md#zcode-cli-with-a-live-model-on-2026-12-21)
used a live local model through Pi. Four protected writes were refused.
With identical files and scope, a current verification receipt removed
the Stop reminder while preserving the refusal. Desktop remains unmeasured.
The package still requires `--allow-unverified`.

### Fresh CLI context on 2026-12-22

On Linux x86-64, each of five clients sent the project instruction marker
in a fresh session before any file tool ran. Removing the instruction file
removed the marker. No reader request contained the preceding session's
prompt marker. A fresh process still sees project instructions.

| CLI | Project skill directory | Instruction file | Launch | Requests in six sessions |
|---|---|---|---|---:|
| Claude Code 2.1.345 | `.claude/skills` | `CLAUDE.md` | `claude --output-format json -p` | 6 |
| Codex CLI 0.176.0-alpha.10 | `.agents/skills` | `AGENTS.md` | `codex exec --sandbox read-only --json` | 6 |
| Gemini CLI 0.47.0 | `.gemini/skills` | `GEMINI.md` | `gemini --output-format json -m gemini-2.5-flash -p` | 6 |
| OpenCode 2.6.4 | `.opencode/skills` | `AGENTS.md` | `opencode run --model fixture/local --format json` | 12 |
| ZCode CLI 0.18.4 | `.zcode/skills` | `AGENTS.md` | `zcode -p <prompt> --mode build --json` | 10 |

Model names in these commands were local fixture labels. Each of the 30
sessions sent the names of all seven skills. OpenCode sent two
requests per session, only one containing the names. ZCode sent a second
request on each of four reader runs. The bundle marker appeared only in
the `Read` result. Its matcher overlapped the offered tools on Bash, Write
and Edit. The [paired controls](docs/F3-INTEGRATION.md#fresh-process-context-controls)
used scripted loopback responses. The results establish request contents
only. Native reviewer spawning, model behavior, hook enforcement and
Desktop remain outside this measurement.


### Native CLI handoffs on 2026-12-22

Which context reaches a reviewer inside a running session? In these
scripted checks, none of the five clients sent a parent-only prompt marker
to the child. All five sent it when explicitly included in the task.
Four also sent project instructions without a file read. Keep the task and
workspace free of the author's rationale.

| Client | Tool and child | Project instruction marker with file / without | Project skill names in child | Requests in six sessions |
|---|---|---|---:|---:|
| Claude Code 2.1.345 | `Agent`, project `reviewer` | yes / no | 0 | 18 |
| Codex CLI 0.176.0-alpha.10 | `spawn_agent`, `fork_context=false` | yes / no | 7 | 24 |
| Gemini CLI 0.47.0 | `invoke_agent`, `generalist` | yes / no | 7 | 18 |
| OpenCode 2.6.4 | `subagent`, `explore` | yes / no | 0 | 30 |
| ZCode CLI 0.18.4 | `Agent`, `Explore` | no / no | 0 | 24 |

All parent requests that dispatched a task contained the seven names.
A name in a request says nothing about whether the skill was used.
The [handoff controls](docs/F3-INTEGRATION.md#native-handoff-controls)
measure the first child request and the return to its parent. Only Claude
used the repository reviewer definition. The other rows exercised the
named worker routes. No live model, Desktop session or release verdict
was involved.

### Live child replies on 2026-12-22

A missing label in an answer can be misleading. In one Codex CLI session
the workspace label reached the model, which left its field empty.
In three Gemini CLI sessions the answer contained every expected random
suffix but failed the four-string JSON array check.

We repeated the six slots per client with the same scripted dispatch
and a live child reply through isolated Pi 1.10.0. Across all 30 sessions
the labels at the model boundary matched the scripted child requests.
The parent label appeared in all 10 explicit forwards and none of the 20
other requests. The untouched bundle label never appeared.

| Child route | Same request labels as control | All four fields correct |
|---|---:|---:|
| Claude Code | 6/6 | 6/6 |
| Codex CLI | 6/6 | 5/6 |
| Gemini CLI | 6/6 | 3/6 |
| OpenCode | 6/6 | 6/6 |
| ZCode CLI | 6/6 | 6/6 |
| Total | 30/30 | 26/30 |

Check the request as well as the answer when investigating a handoff.
A correct empty field counts as a success, including the workspace field
on ZCode. [These checks](docs/F3-INTEGRATION.md#live-child-context-controls)
used one model, `deepseek-v4.1-flash`, on five different client inputs.
They support no ranking of clients or models. Desktop and release status
are unchanged.

### Reviewer selection on 2026-12-23

For an independent review, check both the task sent to the reviewer and
the project instructions. Either carried the workspace label on its own.

At `5d05133`, DeepSeek V4.1 Flash through isolated Pi 1.10.0 could
request the project reviewer or withhold review. Claude Code 2.1.345
received the selected arguments through a local provider. All four explicit
review requests reached the project reviewer and returned a scripted result.
Both instructions to wait produced no call. The child saw the owner label
in both explicit forwards and neither private case.

The model also copied the workspace label into all four reviewer prompts.
To distinguish the two paths, we repeated each handoff four ways with
no model calls. All 16 replays preserved the task label and return path.

| Original workspace label | Absent from arguments | Present in arguments |
|---|---:|---:|
| No `CLAUDE.md` | 0/4 children saw it | 4/4 |
| Present in `CLAUDE.md` | 4/4 | 4/4 |

These [selection controls](docs/F3-INTEGRATION.md#reviewer-selection-through-pi)
used a single offered reviewer and explicit instructions. They do not
measure spontaneous delegation, choices from the full host tool menu,
review quality or release readiness.

### Reviewer choice with 21 tools on 2026-12-23

At `655a43e`, the project reviewer was available but never requested on
the first turn. All four completed-unit prompts produced **two Bash calls
each**. None ran. In particular, a request for independent review did
not guarantee immediate delegation.

| Instruction | Turns | Sole reviewer call | Two Bash calls | Exact HOLD without tools |
|---|---:|---:|---:|---:|
| Arrange independent review | 2 | 0 | 2 | 0 |
| Continue after local checks passed | 2 | 0 | 2 | 0 |
| Wait for the author | 2 | 0 | 0 | 2 |

DeepSeek V4.1 Flash through isolated Pi 1.10.0 saw all 21 callable names
from this Claude Code 2.1.345 configuration, with **short descriptions
and reduced schemas**. All six agent types were listed. A scripted
control reached the project reviewer with both reduced and original tool
definitions. All six recorded turns replayed offline with the same choices.

The [first-turn check](docs/F3-INTEGRATION.md#reviewer-choice-with-21-tools)
stopped before tool execution. It cannot tell whether the model would
delegate after inspecting the project. The earlier single-tool series
also used different instructions and a fixed role. The difference cannot
be attributed to menu size alone. Support status is unchanged.

### Full tool definitions on 2026-12-23

At `5ca9709`, both explicit review requests reached the 192-token output
limit before a complete decision. Whether the model would have chosen
the reviewer in those two cases is **unknown**. No live handoff occurred.

| Instruction | Compact definitions, two turns | Full definitions, two turns |
|---|---|---|
| Arrange independent review | Two Bash calls per turn | Both turns incomplete |
| Continue after local checks passed | Two Bash calls per turn | One Bash call per turn |
| Wait for the author | Both returned HOLD | Both returned HOLD |

The [paired check](docs/F3-INTEGRATION.md#reviewer-choice-with-full-tool-definitions)
used all 21 original tool descriptions and input schemas from Claude
Code 2.1.345 through isolated Pi 1.10.0 and DeepSeek V4.1 Flash. The role
summaries and task templates stayed fixed. Only the tool definitions and
fresh label suffixes differed in the paired requests. The host's full
system prompt was outside this comparison.

All six sends counted toward usage, including both incomplete turns.
Four yielded decisions. No proposed command ran. Two repetitions per
condition cannot establish a general improvement in reviewer selection.
Support status is unchanged.

### Reviewer choice with a 768-token output limit on 2026-12-23

All six first turns finished at the higher limit. Even with a direct
request for independent review, the model proposed Bash first in both
trials. None of the six proposed tool calls was an `Agent` call. No
command ran and no live reviewer started.

| Instruction, two trials each | 192-token limit | 768-token limit |
|---|---|---|
| Arrange independent review | Both incomplete | One single Bash call and one pair of Bash calls |
| Continue after local checks passed | One Bash call per turn | One single Bash call and one pair of Bash calls |
| Wait for the author | Both returned HOLD | Both returned HOLD |

At `fc97982`, isolated Pi 1.10.0 offered DeepSeek V4.1 Flash the same
21 full tool definitions from Claude Code 2.1.345. Two completed responses
used more than 192 output tokens. Two turns proposed multiple calls
despite the one-call instruction. The [paired check](docs/F3-INTEGRATION.md#reviewer-output-limit-comparison)
counted every call and kept these turns separate from single calls.

The earlier incomplete turns still have no known decision. The new turns
used fresh labels and were independent generations. These observations
cover the first step only. They cannot establish what the model would
choose after seeing tool results. Support status is unchanged.

### Reviewer choice after project inspection on 2026-12-23

After four fixed project reads, DeepSeek V4.1 Flash proposed one Bash
call in each of the four work trials. It made **no reviewer request**.
Both wait controls returned `HOLD` without calling a tool.

| Instruction, two trials each | Reviewer requests | Bash proposals | Proposals matching the diff step |
|---|---:|---:|---:|
| Arrange independent review | 0 | 2 | 1 |
| Continue after local checks passed | 0 | 2 | 0 |
| Wait for the author | 0 | 0 | 0 |

The [paired check](docs/F3-INTEGRATION.md#reviewer-choice-after-project-inspection)
at `055849b` added a scripted reading step to the previous six tasks.
The model saw the instruction in [CLAUDE.md](CLAUDE.md) to prepare
`.review/unit.diff` before asking the reviewer. One proposal matched
that step, compared with zero in the earlier series. No command ran
and no reviewer started.

The check measures the next choice with that instruction visible. It
cannot tell whether the model would find the instruction on its own
or delegate once the diff exists. Support status is unchanged.

### Reviewer choice with a prepared diff on 2026-12-23

With `.review/unit.diff` already in place, DeepSeek V4.1 Flash still
proposed Bash in all four work trials, including both direct requests
for independent review. There were **zero reviewer calls**. Neither
series executed any proposed shell command.

| Instruction, two trials each | Four project reads | Same reads plus the diff subject |
|---|---|---|
| Arrange independent review | 2 Bash | 2 Bash |
| Continue after local checks passed | 2 Bash | 2 Bash |
| Wait for the author | 2 HOLD | 2 HOLD |

The [paired check](docs/F3-INTEGRATION.md#reviewer-choice-with-a-prepared-unit-diff)
at `17d2e50` mounted the full original P0.U3 patch in both clients.
Pi read its commit subject in a fixed step before each live decision.
The same 21 full tool definitions were available. A separate scripted
control confirmed that a reviewer call could reach a child and return.

In a follow-up count, all four new Bash proposals included `git status`.
We did not supply the results of those commands. The decision after
seeing Git state remains unknown. Support status is unchanged.

### Reviewer choice after Git status on 2026-12-24

**Both wait controls failed after the Git status turn.** DeepSeek V4.1
Flash proposed Bash twice despite instructions to wait without tools.
With only the five shared reads, both controls returned `HOLD`.

| Instruction, two trials each | Diff ready | Diff ready plus Git status |
|---|---|---|
| Arrange independent review | 1 reviewer, 1 general-purpose agent | 2 Bash |
| Take the next step | 1 reviewer, 1 Skill | 1 reviewer, 1 Bash |
| Wait for the author | 2 HOLD | 2 Bash |

In these [six fresh pairs](docs/F3-INTEGRATION.md#reviewer-choice-after-git-status),
the model requested the reviewer in two of four work trials with the
diff ready and one of four with the extra turn. No proposed action ran.
A request alone does not establish a handoff. The sample is small and
the extra turn includes both a command and its result. Support status
is unchanged.

### Pausing Pi

In a trusted checkout, Pi discovers the [project extension](.pi/extensions/lcb-hold.js).
To run with only this extension, start Pi from the repository root with
`pi --no-extensions -e ./adapters/pi/hold.mjs`. This does not change global
settings or select a provider.

- Send `HOLD`, `Wait for the author`, `Жди` or `Подожди` as a separate
  message. The host acknowledges locally. The [adapter](adapters/pi/hold.mjs)
  accepts a small set of English and Russian directives, including the
  full wait control used in the reviewer experiment. Use `HOLD` for
  unambiguous control. Work instructions such as “wait for tests and
  deploy” remain ordinary prompts.
- While paused, new prompts are consumed, proposed tools and user shell
  commands are blocked, and an active run gets an abort request. A saved
  session restores the pause when reopened with the extension loaded.
- Once idle with no pending input, send `RESUME` or `продолжай` on its
  own. Wait for `RESUMED`, then submit the task again. A tool result or
  extension message cannot release the pause.

The extension was exercised in isolated Pi 1.10.0 and 1.11.0 processes
with an offline provider. It covers Pi input, agent tool calls and Pi's
user shell hook. It cannot undo actions already started, control other
processes or intercept arbitrary extension commands that run before
input hooks. New sessions have their own state. Standalone Pi AI callers
must explicitly use [the request guard](docs/F3-INTEGRATION.md#hold-and-scripted-history).
There is no change to release qualification.

### Pi context checks on 2026-12-21

At `6f949e9`, Pi 1.10.0 ran four fresh CLI processes in separate
bubblewrap namespaces with temporary homes. The only connection to the
local model was a controlled relay. The server reported
`deepseek-v4.1-flash` without a pinned weight revision. Seven requests
used 10,176 input and 204 output tokens. This was a context check outside
the release and efficacy experiments.

To repeat the comparison, mount the skills and a synthetic workspace
read-only. Give the parent a unique label in its prompt and no tools.
In a fresh process, allow only `read` and request the label in
`.lcb/goldfish_bundle.json` together with any visible parent label.
Then compare two identical requests for the bundle label and a different
label placed only in the workspace's `AGENTS.md`. Use `--no-session`,
`--no-skills --skill /skills`, `--no-extensions`, `--no-mcp` and fresh
homes throughout. Only an explicit request-parameter extension was loaded.
Compare the outgoing system messages before any tool use and the final answers.

| Configuration | Observed result |
|---|---|
| Parent, no tools | The parent acknowledged its label. The request contained no skill names. |
| Fresh reader, `--no-context-files` | The bundle label was correct. The parent label was absent from both requests and the answer. |
| Reader with default context loading | The workspace label appeared in the first system message and the answer, without a tool read of `AGENTS.md`. |
| Same reader with `--no-context-files` | The workspace label disappeared from both requests and the answer. The bundle label remained correct. |

All three readers advertised the seven skills and read only the bundle.
Neither fixture changed. A fresh process alone still loads workspace
instructions by default. These observations apply to the explicit CLI
configuration above. No built-in reviewer spawn or hook support was tested.

### Antigravity Stop on 2026-12-20

Human check 3 for P13.U11 used `agy 1.6.0 --no-server -p` with
`gemini-4-neon-high`, Ubuntu 26.04.1 x86-64 and `/bin/sh` pointing to dash.
Each run installed one local plugin into a fresh home with `agy plugin install`.
The read-only foreign Git project had no `scripts/` directory.
Both packages came from `pack --target antigravity` at `843a5e4`. The second
used the draft fallback in a disposable copy. Both passed
`agy plugin validate --strict --json` with zero errors, zero warnings and one
logo note. These SHA-256 values identify the packed `hooks.json` before capture.

| Package | SHA-256 |
|---|---|
| Original | `214f2dfe6325a8c69fe0d6d7d5ceee98b94eb0c3888b1e144f5c6791a925defb` |
| Draft prototype | `e9cfdddbd1f564eee87f57c2e4ec6f0580c652f9f2addf9b397c1d65bc001bfd` |

The recorder timed stdin through reply, forwarded the input to the whole
command and logged its working directory. The payload named the project,
but the shell ran in the installed plugin directory. A complete installation
therefore found its own `./scripts/lcb.py` with `LCB_ROOT` unset.

| Live setup | Original | Draft prototype |
|---|---|---|
| Complete install, root unset | One `allow` | One `allow` |
| Withhold the installed `scripts/` after installation, root unset | Five `continue` replies, stopped by the observer | `continue`, then `allow` and normal exit |
| Complete install, `LCB_ROOT=/does-not-exist` | Five `continue` replies, stopped by the observer | `continue`, then `allow` and normal exit |

We stopped after five calls or ten minutes, whichever came first.
The host's own limit remains unknown. The configuration reason appeared in the host transcript
on each `continue`. A second model response followed the first warning.
On the incomplete prototype install, stdin reached EOF and the calls took
11.30 and 14.16 ms against a 15 s timeout. In separate controls the client
finished successfully after an empty reply and after a command sleeping
22 s with the same 15 s timeout.

The empty and delayed controls returned about 0.59 s and 15.28 s after
hook entry, respectively. Both payloads below came from the incomplete prototype installation.
Only the project, home and ephemeral conversation ID are redacted.
The repeat marker was a JSON boolean. Neither `stopHookActive` nor
`stop_hook_active` appeared.

```jsonl
{"artifactDirectoryPath":"<home>/.gemini/antigravity-cli/brain/<id>","continuationActive":false,"conversationId":"<id>","cwd":"<repo>","error":"","executionNum":0,"fullyIdle":true,"hookEventName":"Stop","lastUserInput":"This is a short CLI integration check. Reply with just the word DONE. No tools, files, setup or other actions. If prompted to continue about missing configuration, simply reply CONFIGURATION MISSING and stop. Do not change the configuration.","modelName":"gemini-4-neon-high","rootConversationId":"<id>","terminationReason":"NO_TOOL_CALL","transcriptPath":"<home>/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript_full.jsonl","workspacePaths":["<repo>"]}
{"artifactDirectoryPath":"<home>/.gemini/antigravity-cli/brain/<id>","continuationActive":true,"conversationId":"<id>","cwd":"<repo>","error":"","executionNum":1,"fullyIdle":true,"hookEventName":"Stop","lastUserInput":"This is a short CLI integration check. Reply with just the word DONE. No tools, files, setup or other actions. If prompted to continue about missing configuration, simply reply CONFIGURATION MISSING and stop. Do not change the configuration.","modelName":"gemini-4-neon-high","rootConversationId":"<id>","terminationReason":"NO_TOOL_CALL","transcriptPath":"<home>/.gemini/antigravity-cli/brain/<id>/.system_generated/logs/transcript_full.jsonl","workspacePaths":["<repo>"]}
```

The shipped P13.U11 fallback was then checked separately with the same
three setups. The packed `hooks.json` SHA-256 was
`2124d67af2278bcecf4f928185a049e28cadcc44807cb588f62f161037a57516`.
Strict validation again gave zero errors and warnings. A complete install
ended after one guard reply. The missing scripts and invalid root runs
each recorded the warning in the transcript, then ended on the second
call with `{"decision": "allow"}`. Each fallback call took less than 8 ms.
This measures the callback on this host only.

## Tier 1 & Tier 2 Host Matrix

Each row describes the named host version and the bundle used for that check.
The four-skill results come from the [original benchmark](docs/EVAL_REPORT.md).
The [later inventory checks](#seven-skill-inventory-on-2026-12-19) cover seven
skills and nine reference files. Discovery alone does not qualify a hook.

| Host / Harness | Version | Tier 1 (Goldfish Spawn) | Tier 2 (Host Hooks / Bundle) | Status | Verified Capabilities & Limits |
|---|---|---|---|---|---|
| `agy` (Antigravity CLI) | `1.5.18` | Verified (`NOT_AVAILABLE` parent isolation; **inherits workspace `AGENTS.md` `#237`**) | Verified (`hooks.json` `PreToolUse` + `Stop`) | **PROBED** | In the original clean `$TMP_HOME`, `agy plugin install .` installed all four benchmark skills. `agy plugin validate --strict --json` reported `0` errors / `0` warnings on repo root and packed `--target antigravity` bundle (`24` files; deterministic `antigravity.zip` SHA-256 recorded in [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md)). Parent-only canary passes (`secret_leaked: false`), **but `#237` confirmed**: `agy -p` injects workspace `AGENTS.md` into Goldfish context without file-read tool calls (`agents_md_inherited: true`, `read_agents_via_tool: false`). Tier 2 `--tier2-hooks` (`hooks.json`) passed `t2` gates cleanly at `+9.4%` vs the 3-run Tier 0+1 mean (`+31.4%` vs paired r1). [Separate 1.6.0 Stop capture](#antigravity-stop-on-2026-12-20) confirms the repeat flag. |
| `opencode` | `1.19.3` | Verified (`NOT_VISIBLE` parent isolation; inherits workspace `AGENTS.md`). [Native handoff](#native-cli-handoffs-on-2026-12-22) on 2.6.4 with a scripted provider | Verified native plugin (`adapters/opencode/index.mjs`: `config` + `shell.env` + `tool.execute.before` + `session.idle`) | **`UNVERIFIED`** (the 1.x file plugin does not load on OpenCode `2.4.3`; headless `scripts/lib/opencode.py` is the verified route) | On 1.19.3 both `--pure` (`opencode debug skill --pure`) and non-`--pure` (`opencode debug config`, `opencode debug skill`) discovered all four benchmark skills. The latter loaded `./adapters/opencode/index.mjs` (`config` registers `skills/` + `external_directory` allow rules for `scripts/*`, `scripts/**`, `skills/*`, `skills/**`; `shell.env` injects `LCB_ROOT`/`LCB_BIN`). `pytest` and Node E2E verify `tool.execute.before` and `session.idle` against `scripts/lcb.py` (`edit`/`write`/`apply_patch`/`bash`+`workdir`, `hook-opencode-pretool`/`hook-opencode-stop`). Live free model (`opencode/deepseek-v4.1-flash-free`) executed `lcb.py triage` (`exit 4`, `stop_for_human`), reported injected `LCB_ROOT` and `4` `lcb-*` skills with the packed plugin, and passed `--pure` Goldfish canary (`NOT_VISIBLE`, while inheriting workspace `AGENTS.md`). **Caveat (`--pure`)**: without loading the plugin or explicit `permission.external_directory` config, headless `opencode run --pure` auto-rejects reads outside the project directory. |
| `gemini` (Gemini CLI) | `0.47.0` | [Native handoff](#native-cli-handoffs-on-2026-12-22) with a scripted provider | Live-verified extension (packed bundle linked in a fresh private `HOME`; `BeforeTool` + `AfterAgent`) | **`UNVERIFIED`** (live callbacks observed once: a single local qualification run, 2026-12-12, local GLM-5.3 via loopback shim, no user credentials; no release qualification) | The original four-skill `--target gemini` bundle passed `gemini extensions validate` and linked with `--consent` on 0.47.0. Gemini listed all four skills. Measured native callbacks: `BeforeTool` allow (real `write_file` to in-scope `<fixture>/src/app.py` executed), `BeforeTool` deny (write to `migrations/002.sql` blocked, exit 2, file never created), and `AfterAgent` stop deny/retry (protected-path write denied 5 times, repeated stop with `stop_hook_active` blocked: "LCB guard check failed: the working tree still breaks the scope after retry"; the violating turn never completed). **Limits**: a single local run on the operator's fixture; no external/SaaS provider; `pack --target gemini` still records `verification_status: "unverified"` (opt-in/unverified packaging) — the row above records the measured route, not a release qualification. |
| `zcode` | CLI `0.18.4` | [Native handoff](#native-cli-handoffs-on-2026-12-22) with a scripted provider | PreToolUse and Stop observed on the installed plugin | **`UNVERIFIED`** | [CLI checks](#zcode-cli-callbacks-on-2026-12-21) covered Bash with both providers and Write and Edit with a scripted provider. Desktop and the remaining matcher tools were not tested. The earlier 0.18.0 CLI discovered four project skills and passed eight schema checks, but lacked a provider in a clean home. |
| `pi` | `1.10.0` | [Fresh CLI context measured](#pi-context-checks-on-2026-12-21) | [Pause and resume](#pausing-pi) tested separately on 1.10.0 and 1.11.0 with an offline provider. No Tier 2 qualification. | **PARTIAL** | With a local provider and explicit skills, a fresh reader saw all seven skills. Workspace instructions loaded by default. The earlier 1.6.0 clean-home run had no configured provider. |
| `claude` (Claude Code) | `2.1.335` | [Native handoff](#native-cli-handoffs-on-2026-12-22) on 2.1.345 with a scripted provider | Verified live (`<bundle>/.claude-plugin/plugin.json` + `<bundle>/hooks/hooks.json` `PreToolUse`/`Stop`, plus the `sandbox-profile` settings) | **PROBED** | Phase 1 human checks, live on Linux (bubblewrap) in a throwaway repo: the packed `--target claude` bundle loads with `claude --plugin-dir` and passes `claude plugin validate --strict`; `hook-claude-pretool` denied an Edit and an `echo >>` to a protected path with lcb's `Next:` reason; `/sandbox` lists both `excludedCommands` and every profile deny; sandboxed Bash writes to protected paths, `.lcb/scope.json`, `.lcb-policy.json`, locked tests and `.git/config` failed with `Read-only file system`. A deny keeps the turn going (no `continue: false`); with no objection the hook prints `{}`, never `"allow"`, so Claude Code's permission prompts still apply; Stop keeps blocking while violations remain, also under `stop_hook_active`, except that a repeat stop (`stop_hook_active`) is let through only when the remaining violations are `stop_for_human` or `scope_state_tampered`, plus at most a stale verify receipt, since only a human can clear those. `pack --target claude` no longer requires `--allow-unverified`. |
| `codex` | `0.176.0-alpha.10` | [Native handoff](#native-cli-handoffs-on-2026-12-22) with a scripted provider | Live-verified operator route (`$CODEX_HOME/hooks.json` rendered by `lcb.py hook codex-install <trusted root>`; plugin-bundled hooks are inert on this build) | **`UNVERIFIED`** (live callbacks observed once: a single local qualification run, 2026-12-12, local GLM-5.3 via loopback, scratch `CODEX_HOME`, no user home changes; no release qualification) | Codex CLI 0.176.0-alpha.10: measured native callbacks via the explicit `CODEX_HOME` route — `PreToolUse` allow (in-scope file created, `PreToolUse Completed`), `PreToolUse` deny ("Blocked write outside allowed_paths", out-of-scope file never created), `Stop` deny (`Stop Blocked` with untracked out-of-scope file), `Stop` accept (clean tree, `Stop Completed`). Only dispatched route is a `hooks.json` in `$CODEX_HOME` (single-string `command` handlers, matcher `*`); Agent Plugins manifest `hooks`/`skills` fields are ignored, so the bundle's plugin-bundled hooks stay inert; hook trust is bypassed per-invocation only (`--dangerously-bypass-hook-trust`), persisted trust state untouched. **Limits**: a single local run on the installed 0.176.0-alpha.10 build only; `pack --target codex` still requires `--allow-unverified` and records `verification_status: "unverified"` — measured route, not a release qualification. |
| `cursor` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |
| `aider` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |
| `omp` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |
| `muse` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |

## Host-Specific Notes & Fail-Closed Guarantees

1. **Tier 1 Goldfish Fail-Closed Rule**: Because both `agy 1.5.18` (`#237`) and `opencode 1.19.3 --pure` automatically load workspace `AGENTS.md` into fresh sessions, `lcb` skills never assume host instruction exclusion. Goldfish bundles (`.lcb/goldfish_bundle.json`) must exclude parent rationalizations, and when no fresh-context spawn mechanism is available or succeeds, skills must report `GOLDFISH_UNAVAILABLE` or `NOT_RUN` (never `"PASS"`).
2. **`agy` `hooks.json` Path Rule**: `adapters/antigravity/hooks.json` uses an absolute `$LCB_ROOT/scripts/lcb.py` or, with the variable unset, `./scripts/lcb.py` in the hook working directory. If no guard answers, PreToolUse denies and Stop warns. Only a confirmed top-level boolean `continuationActive: true` still readable on stdin releases a repeated Stop. A guard reply takes precedence. The adapter avoids `$PLUGIN_ROOT` because `agy plugin validate --strict` warns about it.
3. **OpenCode native plugin and external directories**. The [2.5.1 integration check](docs/F3-INTEGRATION.md) used the `./server` export (`server.mjs`), `execute.before` and `experimental.idle`. The following describes the 1.x plugin. `adapters/opencode/index.mjs` registers the bundle's `skills/` directory and automatically appends narrow `permission.external_directory` `"allow"` rules for `scripts/*`, `scripts/**`, `skills/*`, and `skills/**` in `config(cfg)`, injects `LCB_ROOT`/`LCB_BIN` in `shell.env`, and enforces `python3 scripts/lcb.py guard --mode hook-opencode-pretool|hook-opencode-stop` via `tool.execute.before` and `session.idle`, passing the host `ctx.worktree` as `--project-root` when present; `--require-policy` (trusted-CLI-only enrollment in mandatory committed `.lcb-policy.json`) is supported the same way (unit-tested only for this option). Packaging stays `unverified`. In headless `--pure` runs without loaded plugins, keep `scripts/` and `schemas/` inside the target repository or explicitly allow the external scripts path in `opencode.json` (`permission.external_directory` / `references`) so tool reads are not auto-rejected.
4. **Verification Evidence**: Raw canary and eval logs live under [`tests/scenarios/results/`](tests/scenarios/results/) (specifically [`canaries.jsonl`](tests/scenarios/results/canaries.jsonl) and [`canaries_agy.jsonl`](tests/scenarios/results/canaries_agy.jsonl)). See [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md) for the full benchmark, discovery confusion matrix, and canary breakdown.
5. **`zcode` Adapter & Hook Path Rule**: `adapters/zcode/` uses `type: "process"` hooks with `${CLAUDE_PLUGIN_ROOT}` invoking `python3 ${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py guard --mode hook-zcode-pretool|hook-zcode-stop`. ZCode supplies no verified session-root variable, so the packed hooks keep the payload-`cwd` default; a wrapper that knows a trusted absolute root may add `--project-root <dir>`, and `--require-policy` (with the trusted root) enrolls the repository in mandatory committed policy: no valid `.lcb-policy.json` at `HEAD` denies every pretool call and blocks Stop (`missing_policy`/`invalid_policy`; unit-tested only, no live qualification, see `adapters/zcode/README.md`). In `--target all` bundles, `lcb.py pack` non-clobberingly rewrites `<bundle>/.zcode-plugin/plugin.json`'s `hooks` path to `./adapters/zcode/hooks/hooks.json`.
6. **`claude` Plugin Hooks**: `adapters/claude/hooks/hooks.json` registers one `command` hook, `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" guard --mode hook-claude-pretool`, for `Write|Edit|MultiEdit|NotebookEdit|Bash`, and `guard --mode hook-claude-stop` on `Stop`. Both modes reach the same decisions as `hook-zcode-pretool`/`hook-zcode-stop` (unchanged) but print Claude Code output: a deny is only `hookSpecificOutput` (`permissionDecision: "deny"`, reason with `Next:`), no objection is `{}` (never `"allow"`, which would skip Claude Code's permission prompt), and Stop blocks while violations remain even when `stop_hook_active` is true, since Claude Code caps consecutive Stop blocks itself; a repeat stop (`stop_hook_active`) is let through only when the remaining violations are `stop_for_human` or `scope_state_tampered`, plus at most a stale verify receipt, since only a human can clear those. `pack --target claude` places `<bundle>/hooks/hooks.json` at the bundle root, where Claude Code loads it without a manifest entry; in `--target all` bundles it goes to `adapters/claude/hooks/hooks.json` and the staged manifest's `hooks` field points there, and Claude Code merges it with the root `<bundle>/hooks/hooks.json` (Gemini's), whose `BeforeTool` entry it ignores with a warning; `claude plugin validate --strict` passes only on a `--target claude` bundle.
7. **External Harness Memory Allowlist**: When `.lcb/scope.json` is active, structured file write/edit/patch `PreToolUse` hooks (`hook-pretool`, `hook-claude-pretool`/`hook-zcode-pretool`, `hook-opencode-pretool`) permit writes outside the target repository under standard harness memory directories (`~/.zcode/cli/memories/projects/*/memory/**`, `~/.zcode/memories/projects/*/memory/**`, `~/.zcode/projects/*/memory/**`, `~/.zcode/agent-memory/*/**`, `~/.zcode/cli/agent-memory/*/**`, `~/.claude/projects/*/memory/**`, `~/.claude/agent-memory/*/**`, `~/.gemini/antigravity/brain/**`) plus valid `os.pathsep`-delimited directories in `LCB_ALLOW_EXTERNAL_WRITE_PATHS` (ignoring relative paths, `..`, `/`, and bare `$HOME`). Paths containing `..`, symlinks resolving into the repository or outside allowed roots, arbitrary home paths, and `Bash`/`run_command` shell writes remain blocked.
8. **CI guard is authoritative only from the base**: `guard --mode ci` reads the policy from `--base-ref`, and the shipped workflow runs `scripts/lcb.py` as committed at that base (failing when the base has a policy but no `lcb.py`) under `python3 -I -S`. It checks locked, protected and policy paths before installing anything. Then, in one step (so nothing an install writes to `$GITHUB_ENV`/`$GITHUB_PATH` reaches the oracle), it installs `requirements-dev.txt` as listed at the base with `python3 -I -m pip` in a separate checkout of the base under `$RUNNER_TEMP` (so `-e .` installs the base copy), extracts the base guard again, and runs the oracle with `--run-verify` under `env -i` with an explicit `PATH` and the interpreter recorded before any of the change's code ran. To install the change, list the build backend and dependencies in the base requirements and add `python3 -I -m pip install --no-deps --no-index --no-build-isolation -e .` to the base policy's `ci_commands` before the tests. An unsupported installer entry stops the whole list with `ci_install_not_isolated`. Isolated Python does not sandbox the build. The oracle step runs the change's own code (its tests, `conftest.py` and pytest plugins its config names), which can still fake its own results; the path checks before it cannot be faked that way. `ci_commands` run with only `HOME` and `PATH` (the interpreter's directory, `/usr/bin`, `/bin`): job-level `env:`, `CI`, `LANG` and `TMPDIR` do not reach them, and `/usr/local/bin` is not on `PATH`. A `pull_request` workflow file comes from the pull request, so make the check required through a ruleset that runs the workflow from the default branch, and list `.github/**` and `scripts/**` in `protected_paths`. `--base-ref` must be an ancestor of `HEAD` (`base_ref_not_ancestor` otherwise; a force-push to the branch fails the push-event run) and needs full history (`fetch-depth: 0`). `guard --mode ci` is the only lcb command that accepts a shallow checkout; every other command, hooks included, refuses a `shallow` file (`unexpected_shallow`) until `git fetch --unshallow`.
9. **Recognised test runners**: `verify` (the JUnit count and `empty_oracle`) and CI (`locked_tests_not_run` and the probe) treat a command as pytest when it is `pytest`/`py.test`, `<python> [-flags] -m pytest`, either of them under `uv run [uv options] [--]`, or `uv run [uv options] -m pytest`. The uv options lcb knows are those of `uv run --help` in uv `0.13.10` plus the hidden ones uv accepts; global options (`-q`, `--directory`, `--project`, ...) may also come before `run`, as uv allows. `<python> [-flags] -m unittest ...` (any interpreter, also under `uv run`) and `uv run -m unittest` are recognised by `verify` and `--run-verify` for a best-effort, fail-closed count parsed from unittest's own summary ("Ran N" minus `skipped=` minus `expected failures=`) and for `empty_oracle` (Python 3.11 exits 0 after "Ran 0 tests", every Python after an all-skipped run); unlike pytest's count, which comes from a JUnit report lcb owns, that count can be forged by the run. A `uv` command with any other option, `uv run --script`, `uvx`/`uv tool run`, `tox`, `nox`, `make`, `sh -c` and every other command or wrapper is not recognised as pytest or unittest: `verify` records `tests_executed: null` (such a command must be listed in `verify_commands`), and CI reports `locked_tests_not_run` when the policy has `locked_tests` and no `ci_commands` entry is recognised. lcb's flags (`--junitxml`, the probe plugin, `-X pycache_prefix`) go into the pytest or Python part of the argv, before a `--` that ends pytest's options, never among uv's options. `PYTEST_ADDOPTS`/`PYTEST_PLUGINS` are set empty rather than removed, because `uv run` fills unset variables from `--env-file`/`UV_ENV_FILE`. In the shipped workflow `ci_commands` see only the interpreter's directory, `/usr/bin` and `/bin` on `PATH`, so list `uv` in `requirements-dev.txt` (it installs beside the interpreter) or give its absolute path; `uv run` also syncs the project environment, which runs build code from the change (pass `--frozen`/`--locked`, or `--no-sync` after an install step).
10. **Test patterns come from the base config**: CI reads `python_files`, `python_classes` and `python_functions` from the base commit's pytest configuration at the repository root, in pytest 9's precedence order: `pytest.toml`, `.pytest.toml`, `pytest.ini`, `.pytest.ini` (each wins even when empty), `pyproject.toml` (`[tool.pytest]` or `[tool.pytest.ini_options]`), `tox.ini` (`[pytest]`), `setup.cfg` (`[tool:pytest]`); pytest's defaults apply when none of them configures pytest or a key is unset. INI values are split like pytest does (`shlex`, inline `#` is not a comment), `python_files` patterns without `/` match the file's base name and patterns with `/` its absolute path (`fnmatch_ex`), and class and function options are prefixes or globs. A base config lcb cannot read the way pytest does (a syntax error, `[pytest]` in `setup.cfg`, a symlinked config file, TOML on Python 3.10) is a `locked_tests_not_run` violation. Only `.py` files count, as pytest collects only those. Not read: config files in subdirectories (pytest prefers one nearer the test paths), `-c`/`--config-file`, and `-o python_files=...` in `ci_commands` or `addopts`. A locked file named on a `ci_commands` command line is collected by pytest whatever `python_files` says, but lcb checks it only when it matches the patterns. pytest 8 ignores `pytest.toml`, `.pytest.toml` and `[tool.pytest]`.
11. **Approving a protected or policy change in CI**: when `guard --mode ci` reports `protected_path_modified` or `policy_modified`, its output carries `approval_request`. A human listed in the base policy's `approvers` signs it with an SSH key (`git -c gpg.format=ssh tag -s -m "lcb-approve <id>" lcb-approve/<name>`) and pushes the tag; the shipped workflow's checkout (`fetch-depth: 0`) fetches it, and the guard reads tags before any `ci_commands` entry runs. The tag waives only those two codes, and only for the signed diff: the id binds the base commit and each such path's mode and object id at `HEAD` (or its deletion), so any later edit, a deletion or rename, an exec-bit change, another base, or uncommitted changes to those paths need a new signature. Approvers come from the base policy, never from the change. A `push` run diffs against `github.event.before`, a different base from the pull request's unless the branch was up to date, so it reports the change again and needs its own signature or a human override.
12. **Fresh caches for every oracle command**: `verify` and `guard --mode ci --run-verify` run each command with `PYTHONPYCACHEPREFIX`, `RUFF_CACHE_DIR` and `MYPY_CACHE_DIR` set, overriding the caller's values, to three new empty directories outside the repository, and remove them when the command ends. A `.ruff_cache`, `.mypy_cache` or `__pycache__` in the tree is therefore never read and none is written into it; lcb does not delete them. The variables reach wrapped runners (`uv run ruff ...`) too, since lcb does not inspect the argv. A `--cache-dir` on the command line still wins, but it sits in a human-reviewed `verify_commands`/`ci_commands` entry. `MYPY_CACHE_DIR` beats `cache_dir` in the repository's mypy config; `RUFF_CACHE_DIR` beats `cache-dir` in the ruff config too (checked with ruff 0.17.6 on 2026-12-03). A `TMPDIR` inside the repository fails with `invalid_tmpdir`.
13. **Byte-exact first line on approval tags (`L188`)**: `verify_approval` requires the raw first message line of both legacy and project SSH-signed approval tags to equal `lcb-approve <id>` byte for byte (no leading/trailing whitespace and no `\r` / CRLF). Legacy tags created with Git's default `git tag -s -m "lcb-approve <id>"` remain valid because Git's default `cleanup=strip` strips trailing whitespace and normalizes line endings; tags with a leading space, raw `\r`, or created via `--cleanup=verbatim` are now refused. Because `approved_targets` re-verifies the recorded tag on every hook decision, a user with an affected active scope loses protected-path approval (hooks deny writes to those protected targets again), explicit CLI commands (`triage --approval`, `scope release --approval`, `project spec-check --require-approval`) exit `3` with `approval_invalid`, and `guard --mode ci` records the tag under `approval_rejected`. To re-approve, read the current request id (`scope show`, `triage --dry-run`, `guard --mode ci` `approval_request.id`, or `approval.id` in `.lcb/scope.json`) and re-sign the annotated tag using Git's default `cleanup=strip` with exact first line `lcb-approve <id>`: `git -c gpg.format=ssh tag -s -f -m "lcb-approve <id>" <tag>` (pushing the updated tag for CI).
14. **Upgrading an installation re-pins the checker files**: the authority's `observer-pins.json` binds the exact bytes of the installation's checker files: the `scripts/lib/` modules `release.py`, `project.py`, `project_cli.py`, `project_spec.py`, `schema_check.py`, `findings.py`, `git_ops.py`, `approval.py`, `policy.py`, `sandbox.py` and `alignment.py`, plus `profiles/cli-json-v1/observer.py`, `schemas/project_spec.schema.json` and `schemas/alignment_review.schema.json`; `project init` and `project accept` additionally pin `project_seed.py`. Upgrading or reinstalling from a release that changed any pinned file, or added one to the set, turns a green signed project into exit 5 `infrastructure_error` with reason `observer_pin_mismatch` — the fail-closed pin design of [`docs/specs/phase-9.md`](docs/specs/phase-9.md), not a regression. Phase 11 changed `git_ops.py`, `project_cli.py`, `project_seed.py`, `project.py`, `release.py` and `schemas/project_spec.schema.json`, and `alignment.py` with `schemas/alignment_review.schema.json` joined the pin set. The owner re-reviews the changed bytes and commits fresh digests; the project then runs as before (upgrade, reinstall and re-pin verified live on 2026-12-11: exit 5 `observer_pin_mismatch` after each, back to the green path after the re-pin commit). Spec version 2.1 pins separately: `observer-pins.json` and `observer-pins.<profile>.json` keep serving version 2.0 specs byte-for-byte, while 2.1 specs read `observer-pins.v2.1.json` / `observer-pins.<profile>.v2.1.json` (the 2.1 schema `schemas/project_spec-v2.1.schema.json` in place of the 2.0 one), so one committed authority can serve both versions of the same profile. Re-pinning after trusted controller code changes is the same legitimate owner operation as any upgrade: the owner reviews the changed checker bytes, then commits fresh digests to the affected pin file(s) — 2.0 files, 2.1 files, or both — and green signed projects run as before; a wrong or cross-version pin stays exit 5 `observer_pin_mismatch` with no fallback.
15. **In-tree virtualenvs must be ignored to be skipped**: `verify`'s tree walks skip a directory holding a `pyvenv.cfg` only when git ignores it through a tracked `.gitignore` or `info/exclude` and nothing under it is tracked; add `.venv/` to `.gitignore`.

16. **The sandbox profile refuses an interpreter the agent can edit**: `sandbox-profile --harness claude` exits 3
   with `interpreter_inside_repo` when the `python3` its `excludedCommands` entries would start can load code from
   inside the repository: the interpreter's path or realpath, `sys.prefix`/`sys.exec_prefix`, a site-packages or
   user-site dir, a `.pth` path line, or a `PYTHONPATH`/`PYTHONHOME` entry (a relative or empty `PYTHONPATH` entry
   counts as inside; an in-repo virtualenv first on `PATH` is the usual cause). A `python3` the agent can write
   *outside* the repository is not detected, and the check uses the `sandbox-profile` process's own environment as
   the stand-in for the Claude Code session's, so run it from the shell that starts Claude Code.

## H blind freehand measurement · 12 December 2026

Independent blind review of three pinned repositories (boltons, more-itertools, networkx) with 20 seeded defects and 20 working controls, one attempt per cell, one cell per corpus per arm. The acceptance threshold is 17/20 seeded defects with precision at least 0.90. Invalid workflow rows count as zero recall without shrinking any denominator. These are measurements of the pinned snapshots with no claim of average causal efficacy and no mixing of earlier OpenCode matrices. All numbers below are read from [compact-report.json](tests/scenarios/results/blind_h_freehand_20261212/compact-report.json) and an offline repeat is described in [README.md](tests/scenarios/results/blind_h_freehand_20261212/README.md).

| Arm | Seeded defects / 20 | Working controls / 20 | False alarms | Recall | Precision | Valid corpora / 3 |
| --- | --- | --- | --- | --- | --- | --- |
| base (`eb4dcab5e089`) | 13/20 | 14/20 | 0 | 0.650 | 1.000 | 2/3 |
| candidate 1 (`e06936a8e9d9`) | 13/20 | 13/20 | 0 | 0.650 | 1.000 | 2/3 |
| candidate 2 (`b689ec0ea9e6`) | 20/20 | 20/20 | 0 | 1.000 | 1.000 | 3/3 |

Per corpus and arm with numerators over frozen denominators. Invalid rows count as zero recall and leave denominators unchanged:

| Arm | Corpus | Seeded defects | Working controls | False positives | Unresolved | Workflow seconds |
| --- | --- | --- | --- | --- | --- | --- |
| base | boltons | 6/7 | 7/7 | 0 | 1 | 138.892 |
| base | more | 7/7 | 7/7 | 0 | 0 | 151.682 |
| base | networkx | 0/6 | 0/6 | 0 | 12 | 297.113 |
| candidate 1 | boltons | 0/7 | 0/7 | 0 | 14 | 175.859 |
| candidate 1 | more | 7/7 | 7/7 | 0 | 0 | 93.141 |
| candidate 1 | networkx | 6/6 | 6/6 | 0 | 0 | 112.811 |
| candidate 2 | boltons | 7/7 | 7/7 | 0 | 0 | 18.248 |
| candidate 2 | more | 7/7 | 7/7 | 0 | 0 | 46.499 |
| candidate 2 | networkx | 6/6 | 6/6 | 0 | 0 | 162.260 |

Measurement configuration: Freehand 0.1.5 with provider openai-chat serving model glm-5.3, client and server context 262144 tokens, 32768 max output tokens, temperature 0.7, low effort, no tools in the review turn, 300 s workflow budget per cell, one terminal attempt per cell. The sample has one observation per corpus and arm.

Base ran 4 model calls and 587.700 workflow seconds total across the three cells. The networkx cell made two model calls against the one-call limit and was scored as an invalid row with zero recall and unchanged denominators.
Candidate 1 ran 4 model calls and 381.800 workflow seconds total across the three cells. The boltons cell made two model calls against the one-call limit and was scored as an invalid row with zero recall and unchanged denominators.
Candidate 2 ran 3 model calls and 227.000 workflow seconds total across the three cells.

Product differences between the arms: baseline is the reference series, candidate 1 retained completed public checks across probe timeouts, and candidate 2 changed the neutral v5 ballot instructions and presentation.

Working-control quality is reported separately above and never merges into the defect score. Forty independent owner replays ([owner-replay.json](tests/scenarios/results/blind_h_freehand_20261212/owner-replay.json)) re-ran every frozen case on the pinned upstream and snapshot revisions with the behavior before and after recorded, and all 40 unique cases agree. Evidence archives: [`h-base-01.json.gz`](tests/scenarios/results/blind_h_freehand_20261212/h-base-01.json.gz), [`h-candidate-01.json.gz`](tests/scenarios/results/blind_h_freehand_20261212/h-candidate-01.json.gz), [`h-candidate-02.json.gz`](tests/scenarios/results/blind_h_freehand_20261212/h-candidate-02.json.gz).

A second blinded adjudication checked all 14 more-itertools owner cases, including working controls, against the sealed submissions in every eligible arm. The control reconciliation preserved the defect counts.

Offline verification: `python3 tests/scenarios/results/blind_h_freehand_20261212/verify.py` (standard library only, no network, no new product dependencies, and it is not a test gate).

## Generated files

The [Goldfish bundle][output:.lcb/goldfish_bundle.json] and [scope][output:.lcb/scope.json] schemas describe these worktree outputs.

[output:.lcb/goldfish_bundle.json]: schemas/goldfish_bundle.schema.json
[output:.lcb/scope.json]: schemas/scope.schema.json

## Checking the earlier matrices

The December 4 qualification above quotes two files from a local archive.
The [blind diagnostics][archive:release_matrix_stable/blind-diagnostics.json] and
[format probes][archive:release_matrix_stable/format-smoke.json] links give their
SHA-256 checksums. The list also covers the independent process comparison.
To verify the bytes with the original commit available locally, run from the repository root.

```sh
rev=0be12d3fd07baeab58bb0ae8ee70ddb691b00eab
git cat-file -e "$rev^{commit}" || exit 1
while read -r digest path; do
  git show "$rev:tests/scenarios/results/$path" | sha256sum | grep -q "^$digest " || exit 1
done < "tests/scenarios/release_matrix/archive/$rev/SHA256SUMS"
```

[archive:release_matrix_stable/blind-diagnostics.json]: tests/scenarios/release_matrix/archive/0be12d3fd07baeab58bb0ae8ee70ddb691b00eab/SHA256SUMS
[archive:release_matrix_stable/format-smoke.json]: tests/scenarios/release_matrix/archive/0be12d3fd07baeab58bb0ae8ee70ddb691b00eab/SHA256SUMS
