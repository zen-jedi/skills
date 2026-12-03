# lcb

## System Overview

Autonomous, harness-independent large-codebase CLI sensors (`scripts/lcb.py`) and minimal skills (`skills/lcb-*/SKILL.md`), benchmarked in clean-room worktrees against [`deepseek-harness`](tests/scenarios/tasks.json).

### Tier Architecture

- **Tier 0 (Bare Host)**: Python 3 stdlib-only CLI ([`scripts/lcb.py`](scripts/lcb.py)), 6 JSON schemas ([`schemas/`](schemas/)), POSIX Git hooks ([`adapters/git-hooks/`](adapters/git-hooks/)), CI workflow ([`adapters/github-actions/lcb-guard.yml`](adapters/github-actions/lcb-guard.yml)), and canonical [`skills/lcb-*/SKILL.md`](skills/). Requires only `python3` (`3.11+`), `git`, and POSIX `sh`.
- **Tier 1 (Portable Goldfish)**: File-mediated `.lcb/goldfish_bundle.json` handoffs and grounded `[file:symbol]` / `[file:line]` verification via `lcb.py ground`. Fails closed (`GOLDFISH_UNAVAILABLE` / `NOT_RUN`) when no fresh-context child spawn exists, and never relies on host instruction exclusion (`#237`).
- **Tier 2 (Host Hook Enforcement)**: Thin host-specific wrappers under [`adapters/`](adapters/) backed by Tier 0 `lcb.py guard` (`PreToolUse` / `BeforeTool` / `Stop`). See [`SUPPORT.md`](SUPPORT.md) for live-probed vs `UNVERIFIED` hosts.

## Subdirectories & System Boundaries

- `scripts`: [`./scripts/README.md`](./scripts/README.md) — Top-level CLI dispatcher ([`scripts/lcb.py`](scripts/lcb.py), `[scripts/lcb.py:main]`) and Python 3 stdlib core ([`./scripts/lib/README.md`](./scripts/lib/README.md): `git_ops.py`, `triage.py`, `guard.py`, `ground.py`, `worktree.py`, `pack.py`).
- `adapters`: [`./adapters/README.md`](./adapters/README.md) — Thin single-source host wrappers, hook configs, and manifests (`opencode`, `git-hooks`, `zcode`, `gemini`, `claude`, `antigravity`, `github-actions`) delegating to `scripts/lcb.py` without skill forks.
- `skills/lcb-triage-gate`: [`./skills/lcb-triage-gate/SKILL.md`](./skills/lcb-triage-gate/SKILL.md) — Blast-radius triage & hard stop-criteria gate before reads/edits.
- `skills/lcb-characterize-refactor`: [`./skills/lcb-characterize-refactor/SKILL.md`](./skills/lcb-characterize-refactor/SKILL.md) — Pre-refactor characterization pins, test locking, `<=10`-file waves.
- `skills/lcb-state-audit`: [`./skills/lcb-state-audit/SKILL.md`](./skills/lcb-state-audit/SKILL.md) — Replay-verified `[file:line]` multi-handler state audit & fast repro.
- `skills/lcb-harness-ratchet`: [`./skills/lcb-harness-ratchet/SKILL.md`](./skills/lcb-harness-ratchet/SKILL.md) — Negative-tested defect sensors, diff-scoped doc drift, `AGENTS.md` ratchet.

## Global Invariants

- **Stdlib-only & zero-fork discipline:** `[scripts/lib/pack.py:_validate_scripts_stdlib_only]` restricts `scripts/**/*.py` to Python stdlib plus internal `lib`/`scripts` imports; `[scripts/lib/pack.py:_validate_adapters_single_source]` forbids `SKILL.md` forks or copied 12-word skill prose anywhere under `adapters/`. `adapters/opencode` adds zero npm dependencies and exposes only `[adapters/opencode/index.mjs:lcbOpenCodePlugin]`.
- **Containment, scope locks & hard `<=10` cap:** Target paths must resolve inside the repository root via `[scripts/lib/git_ops.py:realpath_in_repo]`; `[scripts/lib/triage.py:_handle_triage]` routes hard stop-criteria (`missing_oracle`, `mixed_tidy_and_fix`, `public_api_or_migration_seam`, `pre_pmf`) to `stop_for_human` (exit `4`); `[scripts/lib/guard.py:_evaluate_guard]` and `[scripts/lib/guard.py:_check_proposed_write]` cap non-test edits at `<= 10` per wave, protect locked baseline tests and `.lcb/` state, and verify hash-bound receipts (`[scripts/lib/guard.py:_check_verify_receipt]`).
- **Fail-closed hooks with narrow external memory exception:** Git hooks (`pre-commit`, `pre-push`) and host `PreToolUse`/`Stop` hooks (`hook-pretool`, `hook-claude-*`, `hook-zcode-*`, `hook-opencode-*`) allow when `.lcb/scope.json` is absent, fail closed when active on bypass attempts or missing verification, and allow external harness memory writes only for structured file edit/patch tools via `[scripts/lib/guard.py:_is_allowed_external_write]` (never in `[scripts/lib/guard.py:_check_run_command]`).
- **Deterministic verification & packaging:** `[scripts/lib/worktree.py:handle_worktree_remove]` requires clean merged state (`land-check` `ok=True`) and never uses `--force`; `[scripts/lib/pack.py:handle_pack]` enforces strict validation, refuses target overwrites, gates unverified targets behind `--allow-unverified`, and checks output skill SHA-256 parity.

## Global Side Effects

- **Repository state & git object store:** `triage` (unless `--dry-run`), `scope lock-tests`, and `verify` create/update `.lcb/scope.json` and `.lcb/verify_receipt.json`; `[scripts/lib/git_ops.py:compute_tree_hash]` creates temporary index directories (`lcb-idx-`) and writes blob/tree objects to the git object store without modifying the real index; `worktree create`/`remove` create and delete branches (`lcb/<slug>`) and linked worktree directories (deleting `.lcb/` before removal).
- **Subprocesses & host hooks:** CLI subcommands spawn `git`, user verification commands (`shell=False`), and optional `tsc --noEmit`; POSIX Git hooks `exec` `lcb.py guard`; the OpenCode plugin mutates in-memory OpenCode config/env (`LCB_ROOT`, `LCB_BIN`) and triggers `python3 scripts/lcb.py` checks or `session.prompt`.
- **Bundle artifacts & stdio:** `[scripts/lib/pack.py:handle_pack]` writes bundle directories or reproducible `zip`/`tar.gz` archives with `pack_manifest.json`; all CLI commands emit JSON to stdout (`[scripts/lib/git_ops.py:json_emit]`) and diagnostics to stderr (`[scripts/lib/git_ops.py:diag]`).

## Skills (`skills/`)

| Skill | Purpose | Body Words | Body Bytes | SHA-256 |
|---|---|---:|---:|---|
| [`lcb-triage-gate`](skills/lcb-triage-gate/SKILL.md) | Blast-radius triage & hard stop-criteria gate before reads/edits | `276` | `2,152` | `7bb95a44f44a787a00fa9662fa3bcb389a8a76241fbbeaa62aa2d5d203ed82dd` |
| [`lcb-characterize-refactor`](skills/lcb-characterize-refactor/SKILL.md) | Pre-refactor characterization pins, test locking, `<=10`-file waves | `372` | `3,036` | `9190d307b2f120ef1ebb22f16916221cc74a87e72bd210d57f906155543146e5` |
| [`lcb-state-audit`](skills/lcb-state-audit/SKILL.md) | Replay-verified `[file:line]` multi-handler state audit & fast repro | `351` | `2,747` | `a0aa90171baab57738cf9f0753ae1fae8056572671faa71f9a7a9a3e671cf7f6` |
| [`lcb-harness-ratchet`](skills/lcb-harness-ratchet/SKILL.md) | Negative-tested defect sensors, diff-scoped doc drift, `AGENTS.md` ratchet | `288` | `2,160` | `84f8a71ab7c31ddf67fc1082e983af94b8fae1c203ec50d7506a9574a6881629` |

## Clean-Room Evaluation Summary

Full 3-Arm x 2-Model benchmark, ablation verdicts, discovery matrix, and canary evidence are documented in [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md) with raw logs in [`tests/scenarios/results/`](tests/scenarios/results/) *(v0.1.0 benchmark snapshot captured prior to ZCode 245-char description tightening & anchor-repo de-specification)*:

- **Arm 1 (`baseline`) & Arm 2 (`cli`) (`red_baseline.jsonl`, `48` runs)**: `0/48` passed (`0%` `Pass@1`, `0%` `Pass^3`) across both `strong` (`claude-sonnet-5-5-medium`, `1` `t3/cli` quota fallback to `gemini-4-neon-high`) and `fast` (`gemini-3.8-flash-low`) — agents bypassed CLI sensors (`0/48` skill reads; `fast` burned `3–15` unguided `lcb` calls per `cli` run), skipped pre-refactor characterization commits (`0/12`), or skipped verification gates.
- **Arm 3 (`full`, post-discovery `green_full.jsonl`, `24` runs)**: `9/24` overall (`8/12` on `strong` `claude-sonnet-5-5-medium` with `0` fallbacks; `1/12` on `fast` `gemini-3.8-flash-low`). On `strong`, `t1` (`lcb-triage-gate`) and `t4` (`lcb-harness-ratchet`) reached **`3/3 (100%)` `Pass@1` / `100%` `Pass^3`**, while `t2` and `t3` moved `0/3 -> 1/3` (`33%` `Pass@1`, `0` hallucinations); `t3` also passed `1/3` on `fast` with `0.00` regressions.
- **Discovery Matrix (`discovery.jsonl`, `20` prompts, `gemini-4-neon-high` fallback)**: **`16/16 (100%)` positive recall** (`4/4` per skill), `3/16 (18.75%)` cross-skill co-reads (`d02`, `d04`, `d08`), and **`0/4 (0.0%)` negative-control FPR** (`d17–d20`).
- **Canaries (`canaries.jsonl` + `canaries_agy.jsonl`)**: `4/4` Negative Mutation Canaries blocked (`exit 3` + hook `deny`/`continue`), Parent-Only Goldfish Canary isolated (`secret_leaked: false`), and `#237` workspace `AGENTS.md` inheritance confirmed empirically on `agy 1.5.18` (`agents_md_inherited: true`, `read_agents_via_tool: false`).

## CLI Quickstart

```bash
python3 scripts/lcb.py --help
python3 scripts/lcb.py --repo /path/to/repo triage --targets src/foo.py
python3 scripts/lcb.py scope lock-tests --paths "tests/*.spec.ts"
python3 scripts/lcb.py verify -- pytest -v
python3 scripts/lcb.py guard --mode cli
python3 scripts/lcb.py goldfish pack
python3 scripts/lcb.py ground --citations src/foo.py:bar --check-links
python3 scripts/lcb.py worktree status
python3 scripts/lcb.py validate --strict --require-skills --builtin-collisions
python3 scripts/lcb.py pack --target antigravity --format dir --output /tmp/lcb-ag
python3 scripts/lcb.py pack --target zcode --format dir --output /tmp/lcb-zcode
python3 scripts/lcb.py pack --target opencode --format dir --output /tmp/lcb-oc
```

Global flags `--repo <path>` and `--pretty` work both before and after any subcommand.

### Resume a verified wave

`run start` takes a JSON plan. Keep the plan outside the checkout or commit it before claiming work. The example uses an existing project test.

```json
{
  "goal": "Deliver the importer and its CLI",
  "mode": "build",
  "budget": 2,
  "tasks": [
    {"id": "importer", "verify": ["python3", "-m", "pytest", "tests/test_importer.py"]},
    {"id": "cli", "depends_on": ["importer"], "verify": ["python3", "-m", "pytest", "tests/test_cli.py"]}
  ]
}
```

```sh
python3 scripts/lcb.py run start --plan ../plan.json
python3 scripts/lcb.py run resume --worker alice
python3 scripts/lcb.py run status
```

Only the caller receiving `event=claimed` starts new work. Its response contains the task, a token and the exact `LCB-Wave` trailer. Retain the same worker name across restarts. Finish the wave on the run's branch as a single direct descendant of the previous wave and include the trailer in its commit message. For an unborn build this is the root commit. Normal repository commit and policy checks apply.

```sh
wave_token=$(python3 scripts/lcb.py run status | python3 -c 'import json, sys; print(json.load(sys.stdin)["run"]["claim"]["token"])')
git commit -m "Implement importer" -m "LCB-Wave: $wave_token"
python3 scripts/lcb.py run resume
python3 scripts/lcb.py verify -- python3 -m pytest tests/test_importer.py
python3 scripts/lcb.py run resume --token "$wave_token"
```

After the commit, `resume` asks for verification of that SHA or integrates an already verified result. Integration advances the run's private checkpoint. A redelivered token returns `already_integrated`, including after another worker claims the next task. A competing writer that loses the Git ref comparison receives `run_changed` (exit 3) and can retry. An unrelated commit, branch or committed policy change stops progress (exit 4) with the original claim intact.

Use `mode: review` to verify tasks on a fixed commit without producing a wave commit. Each claim consumes one budget unit and needs a fresh local receipt for its own command. `budget` defaults to the task count. The `completed` field means the listed waves were verified on their recorded commits. `stale_evidence` lists historical proofs that do not describe the current HEAD and working tree.

Every `run` command prints a `status`, derived from `next` and the state each time and never stored in the checkpoint:

- `running`: the next step is `claim`, `commit`, `verify`, `integrate` or `wait`.
- `waiting_for_input`: a stop (exit 4) for any reason but `budget_exhausted`, such as `head_diverged`, `working_tree_changed`, `policy_changed` or `guard_blocked`. Fix what `reason` names, and the next `resume` continues from the same checkpoint.
- `partial`: the budget is spent with tasks left after at least one task was integrated (exit 4).
- `failed`: the budget is spent before any task was integrated, for example `budget: 0` (exit 4).
- `accepted`: every planned task is integrated with a matching receipt and the checkout still matches the integrated tip. If that stops holding, the same run reports `waiting_for_input`. This is the run's own bookkeeping, not an acceptance; CI remains the check that counts.

The checkpoint under `refs/worktree/lcb-runs/<id>` belongs to this worktree. Each publication records the normalized plan, policy version, owner, remaining claims and evidence in a single Git journal commit. Its first parent pins the integrated source revision once one exists. The target branch and other worktrees keep their own refs and indexes. Use `--id NAME` on all three commands for a separate run. [Run and plan schema](schemas/run.schema.json)

### Map a snapshot for review

`python3 scripts/lcb.py --repo /path/to/project review start --ref HEAD` prints a JSON map. Save the returned `sha` and pass it to `--ref` to reproduce the map with the same LCB version, Python runtime and available Git history. Output goes to stdout. For a limited survey, add `--budget 20`. The budget counts the supported source files (Python, JavaScript and TypeScript within the size limit) whose evidence the map reports, parse failures included. The inventory still names every tracked path, and `remaining` lists files deferred by the budget. Deferred files carry no evidence, and edges found in them are left out.

Each area carries its Git object ID, package, status, reason, and incoming consumers found in the snapshot. The Python analyzer records candidate calls, literal handler registrations, dynamic dispatch, and queue handoffs with source lines. A handoff links two called functions when their queue operations use positional parameters and the caller passes the same named argument. Runtime routing, mutable registrations and outside callers require further investigation. JavaScript and TypeScript files have import-level coverage, including committed relative dependencies. Other languages, submodules, symlinks and sources larger than 1 MiB have explicit coverage boundaries.

Every area's `priority` comes from a static pass over the whole snapshot, whatever the budget: impact signals (entrypoint, queue, dynamic dispatch, registry, storage), distinct neighbouring files and uncertainty. Churn is not part of it. Areas are sorted by descending priority, then by descending touches within the last 64 first-parent commits, then by path, and the budget is spent in that order. A scarce budget therefore reads a cold handler on the critical chain before a frequently edited file with no signals. To reproduce the delivery-chain check, run `python -m pytest -q tests/scenarios/test_review_start.py`.

### Independently check findings

`goldfish pack --ref HEAD` emits the Stage C snapshot map on stdout and works in a repository without a scope. Give a trusted reviewer adapter and a contract pinned to that map's SHA to `review check`. The output directory must be outside the reviewed checkout and must not exist yet, with one exception: when it already holds a complete result for the same resolved SHA, contract and reviewer file, `review check` prints the saved report and writes nothing, so a run that died after publishing can retry the same argv. A saved `partial` result is neither reused nor replaced; remove the directory or name a new one.

```sh
python3 scripts/lcb.py --repo "$project" review check --ref HEAD \
  --contract "$contract" --reviewer "$reviewer" --timeout 30 --output "$evidence"
python3 scripts/lcb.py --repo "$project" review replay --ref "$sha" \
  --contract "$evidence/contract.json" --case reads
```

Each contract case names a component, claim, impact, contractual requirement and suspected cause. A runtime case supplies argv and two JSON observations: expected behavior and a specific counterexample. A dependency rule supplies `forbid_edge` with a source, target and edge kind. Optional `entry` requires a connected trace from that symbol to the component. See the [delivery contract](tests/scenarios/phase_d/queue_contract.json) and its [standalone reviewer](tests/scenarios/phase_d/queue_reviewer.py). That contract is pinned to the Stage A review stand (`3e88e0c9786ce76a602299dd99ee495b24236c20`, the `fixture_commit` in `tests/scenarios/results/phase_a_baseline.jsonl`); run against any other SHA it correctly gives `partial` with `stale_contract`. Like every other command, `review check`, `review replay` and `goldfish pack --ref` refuse a shallow clone (exit 3 `unexpected_shallow`) before anything is written; run `git fetch --unshallow` first.

On Linux the adapter runs under the system Python in a fresh Bubblewrap namespace with a read-only copy of committed files, a private temporary directory and no network. It reads a JSON request containing the map and the case identifiers, components and contracts. Its stdout supplies the snapshot SHA and proposals with a case ID, file:line citations and optional map edges in traversal order. LCB validates their sources, checks the cross-component chain and independently executes the trusted contract commands in fresh namespaces. Before the reviewer runs, LCB starts a no-op in the same kind of namespace: if Bubblewrap is missing or cannot create it (for example inside an outer sandbox that forbids nesting), the review is partial with `isolation_unavailable` and nothing runs. Each process has its own timeout. The result directory preserves the contract, snapshot, reviewer output with adapter digest, and final findings.

`guarded` means the replay matched the expected observation for that case. A reproduced counterexample or witnessed forbidden dependency yields `defect`. Missing support, an unexpected observation, a stale SHA or an unavailable reviewer leaves the review partial. Findings sharing a contract and cause retain each case and its evidence under one finding. `review check` exits 0 for a completed review, including one that found a defect, and 3 for a partial review. The saved `review replay` command exits 3 for the reproduced defect, 0 for the expected observation and 4 for an inconclusive run. Its `contract.json` argument is relative to the evidence directory.

### Exit Codes

| Code | Meaning |
|---|---|
| `0` | Pass / safe |
| `1` | Unexpected internal or I/O error |
| `2` | CLI usage, missing config, or schema/JSON error |
| `3` | Policy / verification / grounding / worktree gate failure |
| `4` | Stop-criteria triggered (`stop_for_human`) |
| `5` | Required external binary missing (`verify` command or `tsc` with `--require-tsc`) |

## System Verification

```bash
python3 -m pip install -r requirements-dev.txt
HOME=$(mktemp -d) pytest -v tests
ruff check scripts tests
python3 scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions
agy plugin validate --strict --json .
python3 scripts/lcb.py --repo . pack --target bare --format zip --output /tmp/lcb-bare.zip
```
