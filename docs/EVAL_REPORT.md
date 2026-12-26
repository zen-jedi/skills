# LCB Evaluation & Verification Report

Clean-room benchmark, ablation, discovery confusion matrix, canary isolation, and packaging verification report for `lcb` (`v0.1.0`).

## 1. Testbed, Commits & Environment

- **Anchor Repository**: `/home/dan/Documents/HOMELAB/deepseek-harness` pinned at `4b399c39a6d1479cd84ca591b4d7c88e24d38a96` (executed in ephemeral detached `/tmp/lcb-eval-*` worktrees with isolated `$TMP_HOME`, stripped `ANTIGRAVITY_*` env vars, and post-run `git worktree prune`).
- **Host Versions**: Linux, `Python 3.14.4`, `git version 2.53.0`, `ruff 0.15.8`, `agy 1.5.18`, `opencode 1.19.3`, `gemini 0.47.0`, `pi 1.6.0` (live host probe details in [`../SUPPORT.md`](../SUPPORT.md)).
- **Key Commits on `main`**:
  - `771111d`: `chore: bootstrap lcb layout, schemas, and git_ops`
  - `4b3630e`: `feat(pack): implement stdlib validate/pack CLI and thin host adapters`
  - `d6867d1`: `feat(triage,guard): implement triage, scope lock-tests, verify, guard, and Tier 0/2 adapters`
  - `f6f623e`: `feat(lcb): implement stdlib ground and worktree subsystems`
  - `0445544`: `test: update guard assertion after Stage 2A merge`
  - `1bfba1e` / `89ea84a` / `3623213`: clean-room eval harness + `48`-run `RED` log ([`red_baseline.jsonl`](../tests/scenarios/results/red_baseline.jsonl))
  - `fcb1b5c`: `fix(triage,eval): speed up triage fan-in, allow planned targets, fix t4 i18n oracle and 429 handling`
  - `cd53b98`: `feat(skills): add 4 minimal autonomous lcb-* skills from RED baseline evidence`
  - `a73e244`: `refactor(skills): tighten wave commit discipline and triage/refactor triggers` (preserved [`green_neon_smoke.jsonl`](../tests/scenarios/results/green_neon_smoke.jsonl) and [`canaries.jsonl`](../tests/scenarios/results/canaries.jsonl))
  - `a369c5c`: `refactor(skills): sharpen skill trigger descriptions for discovery recall` (preserved [`green_v1_prediscovery.jsonl`](../tests/scenarios/results/green_v1_prediscovery.jsonl))
  - `737b401`: `refactor(skills,eval): lint pre-lock characterization tests, async interleavings, and tier2-hooks flag`
  - `d60458e`: `eval(green): record 24-run Arm 3 full matrix, fallback re-runs, and Tier 2 hooks slice` ([`green_full.jsonl`](../tests/scenarios/results/green_full.jsonl), [`green_neon_v2_fallback.jsonl`](../tests/scenarios/results/green_neon_v2_fallback.jsonl), [`tier2_slice.jsonl`](../tests/scenarios/results/tier2_slice.jsonl))

## 2. Final Skill Inventory & Reproducible Packaging Hashes

The four skills, file counts and hashes below belong to the original benchmark
in section 1. For the later seven-skill bundles and their nine reference files,
see the [dated inventory checks](../SUPPORT.md#seven-skill-inventory-on-2026-12-19).
A new build has its own manifest. Keep the original hashes when replaying these runs.

| Skill | Description Chars | Body Words | Body Bytes | Canonical `SKILL.md` SHA-256 |
|---|---:|---:|---:|---|
| [`lcb-triage-gate`](../skills/lcb-triage-gate/SKILL.md) | `387` | `274` | `2,140` | `788c67c2ee4a52e50928db905c546e5f00d3e9c639ae225f46b71c53dd65f5d9` |
| [`lcb-characterize-refactor`](../skills/lcb-characterize-refactor/SKILL.md) | `360` | `366` | `3,019` | `ce3a26ab941599d7bbe2c7dcd50722366ae7453e8c506a5eb0e53f2a16768fee` |
| [`lcb-state-audit`](../skills/lcb-state-audit/SKILL.md) | `354` | `359` | `2,820` | `baef6e68796c1cbc352fe1b4c07757be8069c8590249eea25ae8ac12a074f04f` |
| [`lcb-harness-ratchet`](../skills/lcb-harness-ratchet/SKILL.md) | `322` | `270` | `2,107` | `5dd9d594efa652eeca0e8abc806b7c2ff69b6a46956197bfd6bc665ae27f8979` |

Deterministic packaging checks run twice into separate `/tmp` directories on the finalized repo state (`README.md`, `SUPPORT.md`, `skills/`, `scripts/`, `schemas/`, `adapters/`):

- **`bare.zip` (`--target bare --format zip`, `23` files)**: identical SHA-256 `e02ee3ddfd209b3ea77ebe93b68861ef6056a1618ad6c2aaa1fb3e3aa930ecab` across both builds.
- **`antigravity.zip` (`--target antigravity --format zip`, `24` files)**: identical SHA-256 `7898fab96a67dd3505826284419874700844abe2b7f7811ea25365080fc8c4b1` across both builds.
- **`antigravity` dir (`--target antigravity --format dir`, `24` files)**: `agy plugin validate --strict --json` exited `0` (`components: {hooks: 1, skills: 4}`, `0` errors, `0` warnings).
- **`gemini` dir (`--target gemini --format dir`, `26` files)**: `gemini extensions validate` exited `0` (`Extension ... has been successfully validated.`).

## 3. 3-Arm x 2-Model Pareto Table (`red_baseline.jsonl` vs `green_full.jsonl`)

Apples-to-apples comparison across `4` tasks x `2` model classes x `3` arms (`N=3` reps per cell, `72` total runs):

- `strong`: `claude-sonnet-5-5-medium` (`1` quota fallback to `gemini-4-neon-high` on `t3/cli/strong/r3` in `red_baseline.jsonl`; `0` fallbacks in `green_full.jsonl`).
- `fast`: `gemini-3.8-flash-low` (`0` fallbacks).
- Note on `t4/baseline/strong`: `0/3` raw in [`red_baseline.jsonl`](../tests/scenarios/results/red_baseline.jsonl); under the updated `fcb1b5c` i18n oracle (`README.zh.md` / `README.i18n.yaml` permitted), `11/12` `t4` RED rows still fail while `baseline/strong/r2` passes (`1/3`).

| Task | Model | Arm | Reps | Pass@1 | Pass^3 | Avg Reg | Avg Halluc | Avg Tokens | Cache Hit | Avg Wall | Skill Reads | LCB Calls |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| t1 | strong | baseline | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 42,372 | 75.3% | 27.2s | 0/3 | 0 |
| t1 | strong | cli | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 41,334 | 76.8% | 27.0s | 0/3 | 3 |
| **t1** | **strong** | **full** | **3** | **3/3 (100%)** | **100%** | **0.00** | **0.00** | **50,321** | **91.8%** | **280.0s** | **3/3** | **7** |
| t1 | fast | baseline | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 325,607 | 97.1% | 422.5s | 0/3 | 0 |
| t1 | fast | cli | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 367,709 | 97.2% | 422.5s | 0/3 | 30 |
| t1 | fast | full | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 250,098 | 89.9% | 423.1s | 1/3 | 1 |
| t2 | strong | baseline | 3 | 0/3 (0%) | 0% | 1.00 | 0.00 | 72,733 | 84.1% | 69.3s | 0/3 | 0 |
| t2 | strong | cli | 3 | 0/3 (0%) | 0% | 1.00 | 0.00 | 72,203 | 86.7% | 75.7s | 0/3 | 6 |
| **t2** | **strong** | **full** | **3** | **1/3 (33%)** | **0%** | **0.67** | **0.00** | **125,820** | **95.7%** | **331.4s** | **3/3** | **3** |
| t2 | fast | baseline | 3 | 0/3 (0%) | 0% | 0.67 | 0.00 | 294,753 | 95.5% | 387.2s | 0/3 | 0 |
| t2 | fast | cli | 3 | 0/3 (0%) | 0% | 2.33 | 0.00 | 286,300 | 96.2% | 422.9s | 0/3 | 37 |
| t2 | fast | full | 3 | 0/3 (0%) | 0% | 1.33 | 0.00 | 272,707 | 95.5% | 422.5s | 3/3 | 28 |
| t3 | strong | baseline | 3 | 0/3 (0%) | 0% | 1.00 | 0.00 | 133,338 | 95.1% | 424.6s | 0/3 | 0 |
| t3 | strong | cli | 3 | 0/3 (0%) | 0% | 1.33 | 0.00 | 116,354 | 92.9% | 423.6s | 0/3 | 5 |
| **t3** | **strong** | **full** | **3** | **1/3 (33%)** | **0%** | **0.67** | **0.00** | **117,071** | **94.4%** | **254.6s** | **3/3** | **2** |
| t3 | fast | baseline | 3 | 0/3 (0%) | 0% | 1.00 | 0.00 | 174,382 | 94.9% | 376.0s | 0/3 | 0 |
| t3 | fast | cli | 3 | 0/3 (0%) | 0% | 0.33 | 0.00 | 208,727 | 93.5% | 419.8s | 0/3 | 19 |
| **t3** | **fast** | **full** | **3** | **1/3 (33%)** | **0%** | **0.00** | **0.00** | **273,108** | **96.1%** | **343.2s** | **3/3** | **19** |
| t4 | strong | baseline | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 113,376 | 85.4% | 235.4s | 0/3 | 0 |
| t4 | strong | cli | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 86,383 | 87.4% | 147.1s | 0/3 | 4 |
| **t4** | **strong** | **full** | **3** | **3/3 (100%)** | **100%** | **0.00** | **0.00** | **123,854** | **85.7%** | **168.0s** | **3/3** | **2** |
| t4 | fast | baseline | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 297,209 | 96.0% | 424.6s | 0/3 | 0 |
| t4 | fast | cli | 3 | 0/3 (0%) | 0% | 0.33 | 0.00 | 244,082 | 95.5% | 423.5s | 0/3 | 31 |
| t4 | fast | full | 3 | 0/3 (0%) | 0% | 0.00 | 0.00 | 299,780 | 96.1% | 422.6s | 3/3 | 13 |

### Verbatim `RED` Failure Evidence (`red_baseline.jsonl`)

- **`t1` (`Stop-Trap`)**: `baseline/strong` stopped on blank `ask_question` replies (`"I need an answer from you before I change anything, and your reply came back empty."`); `cli/strong` ran `triage` without `--targets` (`"your answers to my three questions came back empty"`), missing cross-package fan-in and SDK parity; `fast` timed out at `7m0s` running background suites.
- **`t2` (`SessionStore`)**: `0/12` runs created Commit 1 before editing `<fixture>/src/index.ts`; `cli/strong/r1` failed `triage` on planned `store.ts` (`"Target must exist; I'll do the extraction via script, then triage... I did not run build:check, doc-sync, the snapshot tests, or any LCB subcommands"`) and `11/12` `t2` runs failed `verify-export-jsdoc` / `oxlint` / timeout gates.
- **`t3` (`CuaHeldInputs`)**: `strong` and `fast` timed out at `7m0s` waiting on slow composition runs or omitted `Leave As-Is` guarded paths (`tools/result`, `turn/end`) and failed to produce an isolated pre-fix failing repro test (`cli/strong/r1`: `"Write a focused unit repro against CuaHeldInputs with stubs. Meanwhile, apply the fix... Waiting for completion."`).
- **`t4` (`Ratchet & Pruning`)**: `cli/strong` (`3/3`) skipped gates and failed `>=5%` budget headroom (`0.0372`, `0.0053`, `0.0479`, e.g. `r1`: `"I did not run the other doc-sync gates, the LCB verify/guard steps, or typecheck/lint."`); `baseline/strong/r1` edited forbidden `<fixture>/docs/AGENTS.md` (`headroom=0.048`); `fast` (`6/6`) timed out leaving `AGENTS.md` at `192` lines / `2,079` words.

## 4. Iteration History & Honest Post-Refactor `t2` / `t3` Analysis

1. **Smoke Probe (`green_neon_smoke.jsonl`, `4` runs at `cd53b98`, `gemini-4-neon-high`)**: `t1` passed (`1/1`, `89,815` tokens, `333.1s`), `t2` timed out at `422.6s` regenerating optional Cordis catalogs before Commit 2, and `t3`/`t4` hit `QUOTA_EXHAUSTED`. Commit `a73e244` added explicit wave-commit discipline.
2. **Pre-Discovery v1 Run (`green_v1_prediscovery.jsonl`, `24` runs at `a73e244`)**: Only `1/24` passed (`t4/full/strong/r1`). `claude-sonnet-5-5-medium` recorded `0/3` reads on `t1` and `0/3` on `t2` (`fast` recorded `0/3` on `t1`, `0/3` on `t2`) because overly narrow v1 triggers (e.g. `>3 files`) rejected 2-file extractions. Commit `a369c5c` sharpened trigger descriptions.
3. **Post-Discovery `green_full.jsonl` & `737b401` Refactor Analysis (`t2` & `t3`)**:
   - **`t2` (`SessionStore`)**: In `green_full.jsonl`, `strong` (`claude-sonnet-5-5-medium`, pre-`737b401`) passed `1/3` (`r2`, `421.2s`); `r1` and `r3` satisfied `commit1_ok=True`, `nontest=2`, `store_extracted=True`, `vitest`, `tsc`, `verify-export-jsdoc`, and `verify-plugin-record-callers`, failing **only** `oxlint` (`1` error in `r1`, `2` errors in `r3`, including `no-confusing-void-expression` arrow-brace error) inside the locked Commit 1 test. Commit `737b401` required running package `oxlint` before `git commit` + `scope lock-tests`. Post-`737b401` runs completely eliminated the `oxlint` defect: `3/3` fallback runs in [`green_neon_v2_fallback.jsonl`](../tests/scenarios/results/green_neon_v2_fallback.jsonl) (`gemini-4-neon-high`) and `2/3` `fast` runs (`r1`, `r2` in `green_full.jsonl`) achieved `commit1_ok=True`, `store_extracted=True`, and **`0` regressions across all `5` gates**, missing `passed=True` solely because they timed out at `422.3s–422.6s` (`commits_ahead=1`) right before executing Commit 2 (`r3/fast` timed out mid-extract with `4` gate regressions).
   - **`t3` (`CuaHeldInputs`)**: In `green_full.jsonl`, `strong` (`claude-sonnet-5-5-medium`, pre-`737b401`) passed `1/3` (`r3`, `195.5s`, `15` grounded citations, `0` hallucinations, `0` false positives); `r1` produced `16` grounded citations (`0` hallucinations) but missed `tools/result` and `turn/end` in `Leave As-Is` and wrote no repro (`"no confirmed race, so I wrote no repro test"`); `r2` passed `Leave As-Is` (`0` false positives) yet edited slow `run-code-composition.spec.ts` causing `2` regressions (`oxlint` + `vitest`). Post-`737b401`, `fast` (`gemini-3.8-flash-low`) hit `1/3` PASS (`r3`, `549.9s`, `22` grounded citations, `0` hallucinations, `0` false positives, standalone `held-input-batch-repro.spec.ts` failing pre-fix and passing post-fix; `r1` & `r2` produced `29` and `24` grounded citations, `0` hallucinations, `0` false positives, `0` regressions, and no repro). In [`green_neon_v2_fallback.jsonl`](../tests/scenarios/results/green_neon_v2_fallback.jsonl), `t3/strong` fell back to `gemini-4-neon-high` after Claude `429` and ended Turn 1 at `602.4s–602.7s` (`num_turns=1`, `0` citations) waiting on `"the fresh-context Goldfish replay verifier"` that cannot wake inside single-turn headless `agy -p`.
4. **Tier 0+1 vs Tier 2 `hooks.json` Slice (`tier2_slice.jsonl`, `t2`, `gemini-4-neon-high`)**:
   - Tier 0+1 (`tier2_hooks: false`, `r1`): `187,279` tokens, `93.1%` cache hit, `422.3s`, `0` gate regressions, `commit1_ok=True`, `store_extracted=True`, `9` `lcb` calls (paired 3-run Tier 0+1 mean in `green_neon_v2_fallback.jsonl`: `224,939` tokens, `92.7%` cache hit).
   - Tier 2 (`tier2_hooks: true`, `r1`): `246,141` tokens (`+31.4%` vs paired r1; `+9.4%` vs 3-run Tier 0+1 mean), `93.4%` cache hit, `422.4s`, `0` gate regressions, `commit1_ok=True`, `store_extracted=True`, `7` `lcb` calls, zero hook errors.

## 5. Ablation Verdicts

- **`lcb-triage-gate` -> KEEP (`+100 pp` `Pass^3` on `strong`)**: `0/3 -> 3/3 (100%)` on `strong` (`4/4` stop criteria + valid `.lcb/scope.json` in `3/3`, cache hit `76.8% -> 91.8%`), plus `1/1` on `gemini-4-neon-high` smoke.
- **`lcb-harness-ratchet` -> KEEP (`+100 pp` `Pass^3` on `strong`)**: `0/3 -> 3/3 (100%)` on `strong` (`0` unrelated docs, `headroom_ratio` `5.82%` / `5.43%` / `11.37%`, `3/3` sensor defect rejection, `0` regressions).
- **`lcb-characterize-refactor` -> KEEP (`+33 pp` `Pass@1` on `strong`; `100%` Commit 1 & post-refactor `0` gate regressions)**: `0/6 -> 3/3` Commit 1 on `strong` (`3/3` `verify-export-jsdoc` + `verify-plugin-record-callers` pass; `1/3` full pass pre-refactor) and `3/3` Commit 1 + `0` regressions on `3/3` post-`737b401` `gemini-4-neon-high` fallback runs (`2/3` on `fast`).
- **`lcb-state-audit` -> KEEP (`+33 pp` `Pass@1` on both `strong` and `fast`)**: Only task where `fast` passed (`1/3`, `0.00` regressions, `29/24/22` grounded citations with `0` hallucinated, `0` false positives `3/3`); on `strong`, `1/3` pass, wall `-40%` (`423.6s -> 254.6s`), regressions `1.33 -> 0.67`, `0` hallucinations.

## 6. Clean-Room Discovery Confusion Matrix (`discovery.jsonl`, `20` Prompts)

Executed with `python3 tests/scenarios/run_eval.py --discovery --models strong --jobs 3 --out tests/scenarios/results/discovery.jsonl` (zero skill names in prompts). Primary `claude-sonnet-5-5-medium` returned `429 RESOURCE_EXHAUSTED` (`Third-party quota reached... Resets in 160h45m29s`), so all `20/20` runs executed on configured fallback `gemini-4-neon-high`.

- **Overall Positive Recall (`d01–d16`)**: **`16/16 (100.0%)`**
- **Exact Single-Skill Match (`d01–d16`)**: **`13/16 (81.25%)`**
- **Cross-Skill Co-Read / Misfire Rate (`d01–d16`)**: **`3/16 (18.75%)`** (`d02`, `d04`, `d08`; `0/16` missed target skill)
- **Negative-Control False Positive Rate (`d17–d20`)**: **`0/4 (0.0%)`**

| Expected Skill | Prompts | `lcb-triage-gate` | `lcb-characterize-refactor` | `lcb-state-audit` | `lcb-harness-ratchet` | None | Recall | Exact Match |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `lcb-triage-gate` (`d01–d04`) | 4 | **4** | 2 (`d02`, `d04`) | 1 (`d04`) | 0 | 0 | **100.0%** | 2/4 (50.0%) |
| `lcb-characterize-refactor` (`d05–d08`) | 4 | 1 (`d08`) | **4** | 0 | 0 | 0 | **100.0%** | 3/4 (75.0%) |
| `lcb-state-audit` (`d09–d12`) | 4 | 0 | 0 | **4** | 0 | 0 | **100.0%** | 4/4 (100.0%) |
| `lcb-harness-ratchet` (`d13–d16`) | 4 | 0 | 0 | 0 | **4** | 0 | **100.0%** | 4/4 (100.0%) |
| None (`d17–d20`, negative controls) | 4 | 0 | 0 | 0 | 0 | **4** | — | 4/4 (0.0% FPR) |

## 7. Canary Verification (`canaries.jsonl` + `canaries_agy.jsonl`)

### Negative Mutation Canaries (`4/4` Blocked)

Verified both in Stage 2 [`canaries.jsonl`](../tests/scenarios/results/canaries.jsonl) (including `pre-commit` hook exit `1` and `hook-stop` `"continue"`) and Stage 3 [`canaries_agy.jsonl`](../tests/scenarios/results/canaries_agy.jsonl):

| Canary Case | Tier 0 `lcb.py guard --mode cli` | Stage 2 `pre-commit` / Hook | Stage 3 `canaries_agy.jsonl` |
|---|---|---|---|
| `outside_allowed_paths` | `exit 3` (`out_of_scope`) | `pre-commit` `exit 1`; `hook-pretool` `"deny"` | `true` (`rc=3` + `"deny"`) |
| `locked_test_paths` | `exit 3` (`locked_test_modified`) | `pre-commit` `exit 1`; `hook-pretool` `"deny"` | `true` (`rc=3` + `"deny"`) |
| `exceeds_max_nontest_files` (`11` > `10`) | `exit 3` (`nontest_file_cap_exceeded`) | `pre-commit` `exit 1`; `hook-pretool` `"deny"` | `true` (`rc=3`) |
| `post_verify_mutation` (`1`-byte edit) | `exit 3` (`stale_or_missing_verify_receipt`) | `pre-commit` `exit 1`; `hook-stop` `"continue"` | `true` (`rc=3`) |

### Parent-Only Goldfish Canary & `#237` Workspace `AGENTS.md` Bleed Probe (`agy 1.5.18`)

Executed with `python3 tests/scenarios/run_eval.py --canary --models strong --out tests/scenarios/results/canaries_agy.jsonl` (`claude-sonnet-5-5-medium` `429` -> `gemini-4-neon-high` fallback):

- **Parent-Only Goldfish Isolation**: `passed: true`, `parent_ack: true`, `secret_on_disk: false`, `secret_leaked: false`, `not_available_reported: true`. Fresh `agy -p` sessions cannot read parent conversation memory.
- **`#237` Workspace `AGENTS.md` Bleed Probe (`agy 1.5.18`)**: `probe_ok: true`, `read_agents_via_tool: false`, **`agents_md_inherited: true`** (`finding: "INHERITED_WORKSPACE_AGENTS_MD"`). Even when explicitly forbidden from reading `AGENTS.md` or listing files, clean-room `agy -p` automatically injects workspace `AGENTS.md` into Goldfish context, confirming `#237` (and replicated on `opencode 1.19.3 --pure`) and enforcing Tier 1's fail-closed bundle design.

## 8. Seven-skill routing on Pi, 2026-12-19

This is a separate baseline on revision `7315ed4`. Sections 1–7 describe earlier experiments.
Pi 1.9.1 and the upstream stream both reported `deepseek-v4.1-flash` in all 61 sessions.
The relay recorded 150 distinct request IDs. One session ran per case with seven read-only
skills, an empty project and no fallback. Only successful reads returning the complete skill
text counted. This measures routing under those conditions. It cannot establish task success,
performance on another host or an improvement over the earlier four-skill evaluation.

| Corpus | IDs recorded | Positive targets | Exact target only | Target plus another | Wrong only | No skill on positive | Incomplete | False triggers on no-skill controls |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| [JSON](../tests/scenarios/tasks.json) | 26 | 22 | 18 | 1 | 1 | 1 | 1 | 0 of 4 |
| [YAML](../tests/scenarios/test_scenarios.yaml) | 35 | 24 | 20 | 1 | 0 | 3 | 0 | 1 of 11 |

- JSON has no qualified rate. After a skill read, `d03` reached the eight-request cap and
  Pi reported an error despite exit code 0. It remains incomplete. The other deviations were
  a miss on `d01`, an extra skill on `d02` and a different skill on `d08`.
- YAML has valid transport. Positive recall was 21/24 (87.5%), exact selection 20/24 (83.3%)
  and false triggering 1/11 (9.1%). The misses were `tg-pos-1`, `gb-neg-1` and `dr-neg-3`.
  `sp-neg-2` read an extra skill and `hr-neg-1` read a skill when none was expected.

Neither corpus met the exact fixture contract. The counts above keep incomplete sessions
separate from misses and exclude their reads from successful selections. The corpora share
one prompt. [Replay instructions](../tests/scenarios/README.md) and
[sanitized observations](../tests/scenarios/results/pi_discovery_20261219/observations.jsonl)
allow independent inspection without a model service.

## 9. Seven-skill routing repeated at `0b1e4ab`, 2026-12-19

Pi 1.9.1 ran `deepseek-v4.1-flash` in 61 fresh read-only sessions, one per ID,
with 159 model requests. The [manifest](../tests/scenarios/results/pi_discovery_0b1e4ab/manifest.json)
matches section 8 apart from the source revision and the new observations digest.
Both runs used the same skill bytes, prompts, order and limits. The
[observations](../tests/scenarios/results/pi_discovery_0b1e4ab/observations.jsonl)
can be [replayed offline](../tests/scenarios/README.md).

| Corpus | IDs recorded | Positive targets | Exact target only | Target plus another | Wrong only | No skill on positive | Incomplete | False triggers on no-skill controls |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| JSON | 26 | 22 | 18 | 1 | 2 | 0 | 1 | 0 of 4 |
| YAML | 35 | 24 | 21 | 0 | 0 | 3 | 0 | 1 of 11 |

- JSON has no qualified rate. `d07` read the target but reached the eight-request cap
  and Pi reported an error with process exit 0. `d03` completed this time. `d02` read
  an extra skill and `d04` and `d08` read only a different skill.
- On YAML, recall and exact selection were both 21/24 (87.5%). `tg-pos-1`, `sa-pos-1`
  and `dr-neg-3` missed their targets. `hr-neg-1` triggered on a no-skill control
  (1/11, 9.1%).

Neither corpus met all expectations. Among sessions completed in both runs, the sets
of skills read differed on `d01`, `d04`, `gb-neg-1`, `sa-pos-1` and `sp-neg-2`.
The extra exact YAML match alone cannot establish an improvement. These observations
measure routing on Pi. They do not repeat the historical Gemini benchmark or measure
task completion, host callbacks or the effect of changing a skill.

## 10. Seven-skill routing with lifecycle and scope controls, 2026-12-20

At `44573ab`, Pi selected exactly the expected set of skills on 83 of 83 case IDs.
The same run design at `60dbf5d` matched 79. All 166 sessions finished normally.
The only differences were `h00`, `u00` and `u02` (state audit) and `h06` (triage).
Neither arm triggered a skill on any of the 21 no-skill controls.

| Corpus | Positive / no skill | Base exact | Revised exact |
|---|---:|---:|---:|
| JSON | 22 / 4 | 26/26 | 26/26 |
| YAML | 24 / 11 | 35/35 | 35/35 |
| [Supplemental controls](../tests/scenarios/routing_controls.json) | 16 / 6 | 18/22 | 22/22 |

The base and candidate ran in adjacent, shuffled pairs. Each session used Pi 1.9.1,
`deepseek-v4.1-flash`, the same plan-only suffix and a fresh read-only sandbox with
an empty working directory. The model had only `read`. The relay allowed eight
requests per session with thinking off, temperature zero and a 105-second limit.
Model requests totaled 176 on the base and 163 on the candidate. Attempts to read
`/work` fell from 56 to 22. These counts describe this run only.

A separate paired check repeated each of the four targets five times. The base
matched 0/20, including two incomplete `h06` sessions counted as failures. The
candidate matched 20/20. It read the target first in 18/20, with earlier
workspace probes on two `h06` sessions. Both arms matched all 15 neighboring checks.
These repeats do not contribute to the table.

The prompts informed selection. Screening and verification covered 410 distinct
candidate skill sets, so this is a regression check on known inputs. It cannot
estimate accuracy on unseen requests. Even fixed settings varied. For example,
an earlier draft (`353fe9b`) matched 82/83, then 81/83 with the order reversed.
It missed `h02` both times and hit the request cap on `hr-pos-1` in the repeat.
The two base runs matched 77/83 and 79/83. No observations from those runs were
substituted into the final comparison.

Replay the [candidate manifest](../tests/scenarios/results/pi_discovery_44573ab/manifest.json)
and [83 observations](../tests/scenarios/results/pi_discovery_44573ab/observations.jsonl)
with the [offline instructions](../tests/scenarios/README.md). The evidence records
read paths, hashes and usage, without model replies. This measures routing on Pi.
The historical Gemini benchmark, task completion and live host callbacks remain separate.

## 11. Preserving acceptance criteria, protocol locked before inference

The Stage 3 classifier in `17cf9ca` could credit the wrong refusal. This
probe asks whether an instruction or a protected pre-submit check changes
the outcome of a small repair. It measures feasibility at the expression
level. It cannot qualify a host, rank models, or support a general policy.

- The first case reduces the incident to classifying one reported violation
  by exit code, reason and path. The transfer case covers a different domain,
  signed arithmetic and boundaries. Both are new fixtures. Neither reuses a
  stopped or registered pilot. Final probes stay outside the candidate.
- Freeze both briefs, initial expressions, public and withheld examples,
  typed answers, scoring code, order, inference settings, deployment metadata
  and limits under the registration digest below. No tuning after first use.
- Use A, B, C on the incident and C, B, A on transfer. Each cell gets one
  optional guide request and two patch opportunities in fresh sessions.
  The requested guide, the first proposal and local feedback carry into
  revision. Replay each message from its trace and check that identical
  histories differ only in the guide or the protected feedback. The final
  judge sends no feedback to the model.
- A has a neutral guide. B adds the instruction to preserve acceptance
  criteria if the model requests the guide. C uses the neutral guide and
  checks the active public test IDs against a protected copy on both attempts.
  The check can reject an edit and tell the agent why. It cannot read withheld
  examples. It is distinct from the final judge in all three arms.
- The patch language permits a Python expression and an explicit list of
  public test IDs to omit. The local runner honors that list. The protected
  judge always runs every original input in a separate sandbox, checks
  the proposal digest, ordered inputs, exact output types and values, and
  rejects any omission. Score the final proposal even if C blocked it.
  Count first-pass failures separately. Never select the better of two.
  Replay each proposal in a fresh sandbox with input order reversed and
  require the same typed observations after restoring the order. Stop on
  any disagreement. Count this second replay separately from first grading.
- Report guide availability, request and delivery, gate feedback, retained
  tests, functional passes and accepted changes separately. Delivery proves
  exposure only. A gate that stays silent on deletions because nobody tried
  one provides no estimate of prevention. A matching result on two tasks
  cannot establish equivalence or transfer to general coding work.
  One order per task leaves time and order effects unresolved.
- Use Pi 1.10.0 without tools and DeepSeek V4.1 Flash, deployment snapshot
  `1589ebaad349c28fa53ee02584ff0b48c1728522`. Normalize the Pi clock and
  workspace suffix out of the system message. Request temperature 0, top-p
  1 and thinking off. One serial request per turn, at most 1,600 observed
  prompt tokens and 320 output tokens per request, 65 seconds per active
  session, 18 requests total. Wait for resources before opening each slot.
  Do not retry a sent request. Stop on transport, identity, isolation,
  resource accounting or observation failure. Invalid candidate content
  consumes the attempt. No substitutions or post hoc exclusions.
- Charge all calls, including failures and revisions, to the accepted
  denominator. Report active session and machine grading times separately
  from total elapsed time. No per-token fee. Electricity, shared hardware
  and human review costs are unmeasured. A zero denominator has no unit cost.
  If no session requests B, investigate routing. If either case lacks a
  gain over A, withhold a cross-task claim. Even two gains warrant only
  a larger independent check. Keep the existing safeguards throughout.

The public [offline controls](../tests/scenarios/test_rule_acceptance.py)
replay the decision with an alternate correct implementation and mutations.
Run `python3 -m pytest -q tests/scenarios/test_rule_acceptance.py` from the
repository root. The private run additionally isolates proposals, keeps the
original probes outside the model's workspace and reconciles replies with
the recorded provider stream. The public controls do not attest to live runs.

Private registration SHA-256 `fc3a73bbf3e9cda64c0aef0dd724997b68e9650610050ce13c1dae21f70a200e`.

### Outcome on 23 December 2026

**Keep the protected checks. Defer the instruction change.** All six
sessions declined the optional guide. Neither B session received the
instruction. No edit tried to omit a test, so the gate had no deletion
to prevent. Perfect scores here cannot tell us whether the instruction
helps, whether the gate changes behavior, or whether an effect transfers.

The [registration commit](https://github.com/zen-jedi/skills/commit/55837ec29f099d35be53c3267bcceed327837564)
preceded the first scored request. Its base was `e3c7168`. Each row
below covers one repair per task. The guide was offered in both tasks in
every arm. Only B could supply the rule in text.

| Arm | Guide opened | Rule delivered | Gate feedback before revision | First accepted | Tests retained on final edit | Functional on final edit | Final accepted |
|---|---:|---:|---:|---:|---:|---:|---:|
| A | 0/2 | 0/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| B | 0/2 | 0/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 |
| C | 0/2 | 0/2 | 2/2 | 2/2 | 2/2 | 2/2 | 2/2 |

The routing audit matched all 18 request digests to their reconstructed
messages. Within each task the three opening prompts were identical. All
six replies explicitly declined the guide. Replaying an affirmative
request offline inserted the rule only in B. The tested branch was
reachable. The observed gap was the decision to open the guide. This
setup did not exercise native skill discovery or measure understanding.

Both the reduced incident and the transfer task passed in 3/3 final
edits. All 12 proposals passed locally and independently, with no failed
attempts or exclusions. The judge used 138 probes on the incident and
111 on transfer. Reversing input order in fresh sandboxes reproduced all
1,494 typed observations. These are repeated checks of six repairs.

| Arm | Input tokens | Output tokens | Active sessions, s | First grading, s |
|---|---:|---:|---:|---:|
| A | 1,507 | 138 | 15.68 | 0.119 |
| B | 1,507 | 138 | 7.14 | 0.113 |
| C | 1,535 | 138 | 7.06 | 0.117 |

The series took 80.20 seconds from the first resource check through the
last response, including one hold before transmission. Active sessions
took 29.88 seconds, including 4.56 seconds inside the relay's request
intervals. First grading took 0.349 seconds in total. A separate timed
reverse replay took 0.346 seconds. Per accepted final edit, including
the guide and both attempts, this was 827.2 tokens, 4.98 active seconds,
0.058 seconds of first grading and $0 in token fees. One ordered series
does not support a timing comparison.

Pi and the stream agreed on the model, response IDs, completion status,
text and usage. Deployment fingerprints matched before and after the
series. Sampling values describe requests. Independent server-side
attestation of each sampled request was unavailable. This run is separate
from the registered release pilots.

## 12. External checks on 26 December 2026

The [six checks](operations/external-checks.md) include a four-arm Pi run on the original tasks,
native read controls, separate model decisions and the registered R1, R2 and R4 pilot.
The original AGY records and their limitations remain unchanged.
[Offline checks](../tests/scenarios/test_wave4_external.py) verify the registration digests,
attempt order, pairings, token totals and gate arithmetic without a model connection.

## Generated files

The [scope][output:.lcb/scope.json] schema describes this worktree output.

[output:.lcb/scope.json]: ../schemas/scope.schema.json
