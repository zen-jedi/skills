# lcb

## System Overview

Autonomous, harness-independent large-codebase CLI sensors (`scripts/lcb.py`) and minimal skills (`skills/lcb-*/SKILL.md`), benchmarked in clean-room worktrees against [`deepseek-harness`](tests/scenarios/tasks.json).

### Tier Architecture

- **Tier 0 (Bare Host)**: Python 3 stdlib-only CLI ([`scripts/lcb.py`](scripts/lcb.py)), 17 JSON schemas ([`schemas/`](schemas/)), POSIX Git hooks ([`adapters/git-hooks/`](adapters/git-hooks/)), CI workflow ([`adapters/github-actions/lcb-guard.yml`](adapters/github-actions/lcb-guard.yml)), and canonical [`skills/lcb-*/SKILL.md`](skills/). Requires only `python3` (`3.11+`), `git`, and POSIX `sh`.
- **Tier 1 (Portable Goldfish)**: File-mediated `.lcb/goldfish_bundle.json` handoffs and grounded `[file:symbol]` / `[file:line]` verification via `lcb.py ground`. Fails closed (`GOLDFISH_UNAVAILABLE` / `NOT_RUN`) when no fresh-context child spawn exists, and never relies on host instruction exclusion (`#237`).
- **Tier 2 (Host Hook Enforcement)**: Thin host-specific wrappers under [`adapters/`](adapters/) backed by Tier 0 `lcb.py guard` (`PreToolUse` / `BeforeTool` / `Stop`). See [`SUPPORT.md`](SUPPORT.md) for live-probed vs `UNVERIFIED` hosts.

## Subdirectories & System Boundaries

- `scripts`: [`./scripts/README.md`](./scripts/README.md) — Top-level CLI dispatcher ([`scripts/lcb.py`](scripts/lcb.py), `[scripts/lcb.py:main]`) and [Python 3 standard-library modules](./scripts/lib/README.md) for Git operations, triage, guard decisions, grounding, worktrees and packaging.
- `adapters`: [`./adapters/README.md`](./adapters/README.md) — Host integrations for `antigravity`, `claude`, `codex`, `gemini`, `opencode` and `zcode`, plus `git-hooks` and `github-actions`. The [Pi extension](SUPPORT.md#pausing-pi) handles pause and resume separately.
- `skills/lcb-spec-plan`: [`./skills/lcb-spec-plan/SKILL.md`](./skills/lcb-spec-plan/SKILL.md) — Pre-code TBD interview, door marking, and wave slicing.
- `skills/lcb-triage-gate`: [`./skills/lcb-triage-gate/SKILL.md`](./skills/lcb-triage-gate/SKILL.md) — Blast-radius triage & hard stop-criteria gate before reads/edits.
- `skills/lcb-greenfield-build`: [`./skills/lcb-greenfield-build/SKILL.md`](./skills/lcb-greenfield-build/SKILL.md) — Records CLI from an approved spec, checked with `project init/check/accept`.
- `skills/lcb-characterize-refactor`: [`./skills/lcb-characterize-refactor/SKILL.md`](./skills/lcb-characterize-refactor/SKILL.md) — Pre-refactor characterization pins, test locking, `<=10`-file waves.
- `skills/lcb-state-audit`: [`./skills/lcb-state-audit/SKILL.md`](./skills/lcb-state-audit/SKILL.md) — Replay-verified `[file:line]` multi-handler state audit & fast repro.
- `skills/lcb-deep-review`: [`./skills/lcb-deep-review/SKILL.md`](./skills/lcb-deep-review/SKILL.md) — Read-only replay-backed review with a two-axis merge verdict.
- `skills/lcb-harness-ratchet`: [`./skills/lcb-harness-ratchet/SKILL.md`](./skills/lcb-harness-ratchet/SKILL.md) — Negative-tested defect sensors, diff-scoped doc drift, `AGENTS.md` ratchet.

## Global Invariants

- **Stdlib-only & zero-fork discipline:** `[scripts/lib/pack.py:_validate_scripts_stdlib_only]` restricts `scripts/**/*.py` to Python stdlib plus internal `lib`/`scripts` imports; `[scripts/lib/pack.py:_validate_adapters_single_source]` forbids `SKILL.md` forks or copied 12-word skill prose anywhere under `adapters/`. `adapters/opencode` adds zero npm dependencies and exposes only `[adapters/opencode/index.mjs:lcbOpenCodePlugin]`.
- **Containment, scope locks & hard `<=10` cap:** Target paths must resolve inside the repository root via `[scripts/lib/git_ops.py:realpath_in_repo]`; `[scripts/lib/triage.py:_handle_triage]` routes hard stop-criteria (`missing_oracle`, `mixed_tidy_and_fix`, `public_api_or_migration_seam`, `pre_pmf`) to `stop_for_human` (exit `4`); `[scripts/lib/guard.py:_evaluate_guard]` and `[scripts/lib/guard.py:_check_proposed_write]` cap non-test edits at `<= 10` per wave, protect locked baseline tests and `.lcb/` state, and verify hash-bound receipts (`[scripts/lib/guard.py:_check_verify_receipt]`).
- **Fail-closed hooks with narrow external memory exception:** Git hooks (`pre-commit`, `pre-push`) and host tool and stop hooks (`hook-pretool`, `hook-stop`, `hook-claude-*`, `hook-codex-*`, `hook-gemini-*`, `hook-opencode-*`, `hook-zcode-*`) allow when `.lcb/scope.json` is absent, fail closed when active on writes they recognize or missing verification (reading a shell command is a hint, not a boundary: `docs/adr/0001-shell-writes.md`), and allow external harness memory writes only for structured file edit/patch tools via `[scripts/lib/guard.py:_is_allowed_external_write]` (never in `[scripts/lib/shell_guard.py:_check_run_command]`).
- **Deterministic verification & packaging:** `[scripts/lib/worktree.py:handle_worktree_remove]` requires clean merged state (`land-check` `ok=True`) and never uses `--force`; `[scripts/lib/pack.py:handle_pack]` enforces strict validation, refuses target overwrites, gates unverified targets behind `--allow-unverified`, and checks output skill SHA-256 parity.

### What each result establishes

Use the current artifact, inputs and command result together. A successful diagnostic
can narrow a problem while leaving the final decision open.

| Evidence | What was checked | What remains unverified |
|---|---|---|
| `ground` | A path, line, symbol or link resolves in the inspected scope. Optional `--review-sha <full-commit-id>` checks Git cleanliness and HEAD before and after the scan. `--assumptions` identifies selected mocks, skips and patches. | The interpretation of a citation and behavior hidden by uninspected assumptions. |
| `verify` and `guard` | The recorded command met its configured checks. The guard checks the current scope and applicable receipt bindings. | Whether the chosen tests cover the requirement. Wrapped commands can lack an empty-oracle check. |
| `prove-test` | A fresh `PROVEN` receipt binds a passing candidate and an in-scope assertion failure on the base to the named tests. | Untested behavior, other snapshots and general correctness. |
| `review` | A replay establishes only its reproduced findings on the pinned snapshot. | Gaps, unreplayed suggestions and undiscovered defects. Keep `unverified_extra` out of the verdict. |
| `project accept` | `accepted` records completion of the required checks on the bound inputs. `partial` leaves acceptance open. | Whether the approved spec captures user intent. Read `epistemic_level` separately. A critic assertion leaves author identity unverified. |
| `conformance` | The recorded protocol and evidence cover the named cells. | Other hosts, versions, models, workloads and resource limits. |

These conclusions depend on the trusted controller and installation, the approval
authority where required, and the actual isolation backend and tools. Digests detect
changed bytes. They cannot establish who produced an observation. A timing sample,
a routing score or a cached analysis never replaces fresh acceptance.

## Global Side Effects

- **Repository state & git object store:** `triage` (unless `--dry-run`), `scope lock-tests`, and `verify` create/update `.lcb/scope.json` and `.lcb/verify_receipt.json`; `[scripts/lib/git_ops.py:compute_tree_hash]` creates temporary index directories (`lcb-idx-`) and writes blob/tree objects to the git object store without modifying the real index; `worktree create`/`remove` create and delete branches (`lcb/<slug>`) and linked worktree directories (deleting `.lcb/` before removal).
- **Subprocesses & host hooks:** CLI subcommands spawn `git`, user verification commands (`shell=False`), and optional `tsc --noEmit`; POSIX Git hooks `exec` `lcb.py guard`; [OpenCode](adapters/opencode/README.md) uses `index.mjs` on 1.x and the `./server` export (`server.mjs`) on 2.x. Only the 1.x route supplies `LCB_ROOT` and `LCB_BIN` through `shell.env`.
- **Bundle artifacts & stdio:** `[scripts/lib/pack.py:handle_pack]` writes bundle directories or reproducible `zip`/`tar.gz` archives with `pack_manifest.json`; all CLI commands emit JSON to stdout (`[scripts/lib/git_ops.py:json_emit]`) and diagnostics to stderr (`[scripts/lib/git_ops.py:diag]`).

Generated JSON follows the [scope][output:.lcb/scope.json], [receipt][output:.lcb/verify_receipt.json] and [bundle][output:.lcb/goldfish_bundle.json] schemas.

[output:.lcb/scope.json]: schemas/scope.schema.json
[output:.lcb/verify_receipt.json]: schemas/verify_receipt.schema.json
[output:.lcb/goldfish_bundle.json]: schemas/goldfish_bundle.schema.json

## Skills (`skills/`)

The [seven skills](skills/) ship with nine `references/*.md` files. Read the linked references as needed. See the [inventory check](SUPPORT.md#seven-skill-inventory-on-2026-12-19) for the tested hosts.

All `7` canonical skills (`<= 450` words strict; byte budgets and SHA-256 digests are owned by `validate` and `pack_manifest.json`; the exact YAML frontmatter subset a `SKILL.md` may use is in [`docs/frontmatter-yaml-subset.md`](docs/frontmatter-yaml-subset.md)):

| Skill | Purpose |
|---|---|
| [`lcb-spec-plan`](skills/lcb-spec-plan/SKILL.md) | Before code: one-question TBD interview, `two_way`/`one_way` doors, `<=10`-file waves |
| [`lcb-triage-gate`](skills/lcb-triage-gate/SKILL.md) | Blast-radius triage & hard stop-criteria gate before reads/edits |
| [`lcb-greenfield-build`](skills/lcb-greenfield-build/SKILL.md) | Records CLI from an approved spec with `project init/check/accept`; [no measured gain](docs/adr/0002-build-skill.md) for other new code |
| [`lcb-characterize-refactor`](skills/lcb-characterize-refactor/SKILL.md) | Pre-refactor characterization pins, test locking, mutant-backed `prove-test`, `<=10`-file waves |
| [`lcb-state-audit`](skills/lcb-state-audit/SKILL.md) | Replay-verified `[file:line]` multi-handler state audit & fast repro proven with `prove-test` |
| [`lcb-deep-review`](skills/lcb-deep-review/SKILL.md) | Read-only PR/subsystem review: replayed findings vs `unverified_extra`, merge danger |
| [`lcb-harness-ratchet`](skills/lcb-harness-ratchet/SKILL.md) | Negative-tested defect sensors, diff-scoped doc drift, `AGENTS.md` ratchet |

## Clean-Room Evaluation Summary

**Seven skills, 2026-12-20.** The [Pi routing check](docs/EVAL_REPORT.md) at
`44573ab` matched 61/61 original and 22/22 supplemental cases used during tuning.
The [host inventory](SUPPORT.md) covers installation or discovery on four clients.
The four-skill benchmark below is historical.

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
python3 scripts/lcb.py pack --target zcode --format dir --output /tmp/lcb-zcode --allow-unverified
python3 scripts/lcb.py pack --target opencode --format dir --output /tmp/lcb-oc --allow-unverified
```

Global flags `--repo <path>` and `--pretty` work both before and after any subcommand.

**Partial clones.** Prepare the objects needed by the check before running lcb. Its Git reads
set `GIT_NO_LAZY_FETCH=1`. Use a Git build that honors this setting or use a full clone.
Upstream [Git 2.44.1](https://github.com/git/git/blob/v2.44.1/promisor-remote.c#L24-L30)
and [2.43.4](https://github.com/git/git/blob/v2.43.4/promisor-remote.c#L24-L30) include
the backport. [2.44.0](https://github.com/git/git/blob/v2.44.0/promisor-remote.c#L17-L34)
lacks it. To check a vendor build locally with the development dependencies installed, run
`python3 -m pytest -q tests/unit/test_git_partial_clone.py`. The test uses a local file remote.

For a filename with literal brackets, use `triage --literal-targets 'app/[id]/page.tsx'`.
Quote the path so the shell passes the brackets through. The file and its parent may be new.
Triage resolves links and records the repository-relative destination. You can add disjoint
`--targets` entries. Omit `--allowed-paths` when declaring literal files.

In `ground --diff`, explicit `./` and `../` paths start at the document's directory.
A standalone `./` file example may also refer to a command run from the project root.
Markdown link destinations and explicit symbol citations get no such fallback.
Other plain file paths start at the repository root. For generated JSON, link to the
checked-in schema using a Markdown reference definition such as the ones under
[Global Side Effects](#global-side-effects). The reference label is `output:<path>`.
The schema must have the same filename stem and end in `.schema.json`. A link directly
to the output still requires that file.

### Save full ground and triage reports

Use `--compact FILE` for a short JSON summary on stdout and the full UTF-8 report in a new file outside the checkout. Use an existing directory on a filesystem that supports hard links. The path is relative to the working directory. Existing files are never replaced.

```bash
python3 scripts/lcb.py --repo /path/to/repo ground --assumptions --compact /tmp/assumptions.json
python3 scripts/lcb.py --repo /path/to/repo triage --targets src/foo.py --dry-run --compact /tmp/triage.json
```

Each summary includes the absolute path, byte count and SHA-256 in `full_json`. Preview lists pair `items` with an `omitted` count. The 50,000-byte stdout limit applies even with `--pretty`. Without `--compact`, the full report still goes to stdout.

All four `--compact` commands stream the full report to disk and compute SHA-256 as they write. Each write is at most 64 KiB. The report data stays in memory, and the JSON encoder can hold a single long string at a time. It never builds a second string containing the entire document.

- `ground-summary-v1` reports occurrence counts, files scanned, reasons for skips and examples. Combine `--assumptions` with citations, diff, link or TypeScript checks. A failing check still returns 3 and saves the full report. A rejected `--review-sha` publishes nothing.
- `triage-summary-v1` reports the lane, stop criteria, warnings, impact counts and next action. A human stop retains the approval request and exit 4. Only `--dry-run` accepts this option. No scope is installed. The proposed scope, its timestamp, all tests and all next steps remain in the file.

### Compare project specifications

Run `python3 scripts/lcb.py --repo . project spec-diff --old before.json --new after.json`
in a standalone checkout. Both inputs undergo the same strict validation as unsigned
`project spec-check`. The command reads no approval authority or saved receipt, executes
no project code and writes no project state. Exit 0 means the comparison completed.
Invalid inputs return the normal CLI error without a partial report.

- `claims` and `waves` list additions, removals and edits by ID. `changed_fields` also
  detects array reordering. A moved claim affects both owners. `affected_waves` includes
  downstream dependencies from both revisions, and `affected_claims` includes the
  claims those waves own. A change to source, decisions, assumptions, profile, version
  or entrypoint conservatively affects every wave. Undeclared runtime edges are unknown.
- `checks` maps each affected wave still present in the new spec to its claim IDs
  and manual test selector in slice order. These are inspection hints. Always run
  the full required checks and obtain fresh approval before building.
- `stale_evidence` lists evidence categories bound to the old spec ID, including alignment
  when used. Even a whitespace-only edit changes that ID. Equal IDs say nothing about
  the checkout, authority or checker pins. `reuse_permitted` is always false.

For example, changing a counterexample in a storage wave also affects a dependent API
wave. An independent reporting wave stays outside that impact list. The acceptance
receipt for the original spec still cannot establish acceptance of the new spec.

### Replay affected public examples

Before signing, `project spec-check` and `project align-pack` flag identical input
histories with inconsistent expectations and claims with a single successful JSON
result. Add a contrasting example where the answer should vary. These cues change
neither the signing request nor the alignment packet ID.

After approval, use a standalone project checkout and a trusted LCB installation
with current observer pins. When upgrading, the owner must review the updated
checker hashes, including `project.py`, `project_cli.py`, `project_spec.py` and
`alignment.py`, and provision the pins for each installed profile and spec version.

```sh
python3 /opt/lcb/scripts/lcb.py --repo . project observe-changes \
  --spec /path/to/approved.json --base-ref HEAD~1 --ref HEAD
```

The command compares two commits, including both sides of renames. It matches
exact declared paths and follows dependent waves. Add `--previous-spec before.json`
to include requirement changes and the earlier graph. That input supplies no
executable examples. The pinned observer runs positive and counterexample steps
in order against the tip, using only the current approved spec.

The report binds the spec IDs, commit IDs, and observed steps to each claim ID.
Exit 0 reports a completed observation. Read `outcome` for `matched`, `mismatch`,
or `no_affected_claims`. The last outcome means nothing ran. Check
`undeclared_path_count` for changes outside the graph. Undeclared dependencies
may affect any claim. Invalid input, missing approval and failed execution return
nonzero. No outcome issues a receipt or permits reuse. Run the full `project check`
and `project accept` for acceptance.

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

- `running`: the next step is `claim`, `commit`, `verify`, `integrate`, `wait`, or a hosted review's `prepare` or `dispatch`.
- `waiting_for_input`: a stop (exit 4) requiring input, such as `head_diverged`, `working_tree_changed`, `policy_changed` or `guard_blocked`. Fix what `reason` names, and the next `resume` continues from the same checkpoint.
- `partial`: the budget is spent or a reply fails verification, with tasks left after at least one task was integrated (exit 4).
- `failed`: the budget is spent or a reply fails verification before any task was integrated, for example `budget: 0` (exit 4).
- `accepted`: every planned task is integrated with a matching receipt and the checkout still matches the integrated tip. If that stops holding, the same run reports `waiting_for_input`. This is the run's own bookkeeping, not an acceptance; CI remains the check that counts.

The checkpoint under `refs/worktree/lcb-runs/<id>` belongs to this worktree. Each publication records the normalized plan, policy version, owner, remaining claims and evidence in a single Git journal commit. Its first parent pins the integrated source revision once one exists. The target branch and other worktrees keep their own refs and indexes. Use `--id NAME` on all three commands for a separate run. [Run and plan schema](schemas/run.schema.json)

### Drive a review with OpenCode

On Linux, start OpenCode 2.4.3 with `opencode serve --hostname 127.0.0.1 --port 4096`. Configure its `vllm/glm-5.3` model and supply the server password to LCB in `OPENCODE_SERVER_PASSWORD`. For a `review` plan, add `"opencode": {"server": "http://127.0.0.1:4096", "max_attempts": 2}` and a `prompt` to each task. The task's `verify` argv receives the model's final text on stdin and must check it against the project's expected behavior. Use an independently repeatable verifier. The session uses the plan agent with read, glob and grep permissions.

```sh
python3 scripts/lcb.py --repo "$project" run start --id review --plan "$plan"
python3 scripts/lcb.py --repo "$project" run drive --id review --wait-seconds 120
python3 scripts/lcb.py --repo "$project" run status --id review
```

Reissue the same `drive` command after a disconnect or a host wait timeout. The journal records the prompt and session/message IDs before dispatch. `run drive --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, verifying and integrating always run. `--verify-seconds` (TD-28, default 900) bounds each verification the coordinator runs itself, including the second host checker; a deliberate expiry is a `verification_timeout` that cannot integrate. Recovery reads the OpenCode session and binds the accepted reply to the verification receipt by SHA-256. A terminal host failure or interruption permits a fresh session within the per-task attempt limit. A rejected reply stops the run. A reply of the form `{"status":"needs_input","question":"..."}` records the question for the owner. The drive response includes the remaining task IDs. Retain the OpenCode session store and the run's Git ref through recovery.

The fault runner creates a disposable inventory repository and kills the first coordinator process. Run it for each fault with the server and password from above.

```sh
for fault in interrupt lost-reply redelivery; do
  python3 tests/scenarios/run_opencode_delivery.py --server http://127.0.0.1:4096 --case "$fault"
done
```

[Recorded GLM runs](tests/scenarios/results/opencode_delivery.json)

### Build the import CLI with OpenCode

On Linux, point `--repo` at a new directory outside any existing checkout. The records CLI profile supplies the owner contract, starter and public test. The build records a failing cross-process import test before requesting any implementation. Use the local OpenCode server and password described above.

```sh
python3 scripts/lcb.py --repo "$project" project build --server http://127.0.0.1:4096 --brief "$brief"
python3 scripts/lcb.py --repo "$project" run status
python3 scripts/lcb.py --repo "$project" project accept --ref HEAD --brief "$brief"
```

Omit `--brief` for the standard reading-list contract. To specify JSON-array storage, supply a JSON file containing `{"profile":"records-cli-v1","storage_format":"json"}`. The first wave asks GLM for the store's `load` and `save` functions. LCB supplies the CLI adapter for this profile. The second wave asks for `merge(rows, text)`, which validates input and applies first-ID-wins handling. The coordinator keeps the accepted storage functions and accepts both bare Python and a single Python code block. Existing runs that submitted full files can continue with their original interface. LCB builds each candidate with a private Git index and runs the public test and owner checks on its committed snapshot in Bubblewrap. The final checks use fresh inputs and independently read the requested storage format.

Repeat the same `project build` command after an interruption. Once the journal exists, `run drive` also resumes it. The journal pins the verified candidate before fast-forward and records its token when the wave is accepted. Reaching the host wait limit leaves the active attempt available for recovery. The default `--max-attempts 3` applies per wave. The final receipt is under `run.completed.validate.build_receipt.observation`. Pass it to `project accept --receipt FILE` to replay it against the same commit in a clean clone.

The [recorded GLM runs](tests/scenarios/results/opencode_build.json) include the wave commits, session IDs, crash checkpoints and independent replay results. The live scenario takes `--case uninterrupted` or `--case recovery` and retains the generated project, its clean clone and receipts in the output directory.

```sh
python3 tests/scenarios/run_opencode_build.py --case recovery --server http://127.0.0.1:4096 --output "$output"
```

### Map a snapshot for review

`python3 scripts/lcb.py --repo /path/to/project review start --ref HEAD` prints a JSON map. Save the returned `sha` and pass it to `--ref` to reproduce the map with the same LCB version, Python runtime and available Git history. Output goes to stdout. For a limited survey, add `--budget 20`. The budget counts the supported source files (Python, JavaScript and TypeScript within the size limit) whose evidence the map reports, parse failures included. The inventory still names every tracked path, and `remaining` lists files deferred by the budget. Deferred files carry no evidence, and edges found in them are left out.

For a short handoff, add `--compact FILE` to either snapshot command. Choose a new file in an existing directory outside the checkout. Relative paths start at the caller's working directory.

```bash
python3 scripts/lcb.py --repo /path/to/project review start --ref HEAD --compact /tmp/review-map.json
python3 scripts/lcb.py --repo /path/to/project goldfish pack --ref HEAD --compact /tmp/goldfish-map.json
```

The file contains the exact full UTF-8 JSON for the same options, including `--pretty`. Publication requires hard-link support and never replaces an existing file. Standard output is a `review-summary-v1` object of at most 50,000 bytes. It gives the commit, coverage, counts by reason and edge kind, up to ten priority areas and the file's absolute path, byte count and SHA-256 in `full_json`. Use the file for consumers that expect a map. Compact mode changes only delivery. To reduce inspection, use the review budget or shard options.

Read `counts.remaining` (budget), `counts.shard_excluded` (other shards) and `counts.polyglot_pending` separately. A selected shard can be `inventoried` while other shards are still excluded. The summary counts the selected shard's `blob_reads` list and otherwise copies the map's polyglot read counter. Goldfish scope bundles and `--spec` packets do not accept `--compact`.

Each area carries its Git object ID, package, status, reason, and incoming consumers found in the snapshot. The Python analyzer records candidate calls, literal handler registrations, dynamic dispatch, and queue handoffs with source lines. A handoff links two called functions when their queue operations use positional parameters and the caller passes the same named argument. Runtime routing, mutable registrations and outside callers require further investigation. JavaScript and TypeScript files have import-level coverage, including committed relative dependencies. Submodules, symlinks and sources larger than 1 MiB have explicit coverage boundaries. Other languages stay at the `no_source_analyzer` boundary unless you pass `--polyglot`.

Add `--polyglot` to also map C, Go, Rust, Java and SQL call edges. That mode is opt-in and additive: the default output is unchanged, and every area the default mode maps is mapped identically. The polyglot analyzers work on the same committed blobs and recognize only direct, unambiguous in-project routine calls — same-file calls and simple qualified cross-file calls (Go import aliases or package names, Rust `crate::`/`self::`/`super::`/`use` paths, Java unique `Class.method` and `new Class` constructor calls, SQL `CALL` and unique routine invocations, including calls inside `$$` and `$tag$` dollar-quoted routine bodies). Method calls with unknown receivers, dynamic dispatch, overloads and anything ambiguous or unsupported are recorded as bounded `unresolved_call` evidence (at most 12 itemized per file plus a count) — never as a confirmed edge; a Rust name is never resolved to a same-named function in an unrelated file without an import relationship. Go method declarations and calls, Rust trait/`impl` method calls, Java instance-receiver calls and SQL routines defined outside the snapshot are the main known limits. Comments, string bodies and raw strings are masked before matching, so text inside them cannot produce an edge. The polyglot pass reads source text only: it never executes or imports project code and never fetches dependencies. `--budget` also bounds polyglot blob reads: when the candidates exceed the budget, a deterministic path-sorted selected-file scope is read, the map reports `blob_reads` and `polyglot_pending`, and every polyglot file outside the scope is a `polyglot_unbudgeted` boundary with `unresolved_import` evidence and status `partial` — never a silent drop.

For C, `review start --ref HEAD --polyglot` reads lowercase `.c` and `.h` files.
It follows directly included, quoted headers relative to the including file.
A direct call needs a visible definition or a declaration with a unique external
definition in the indexed files. File-local functions stay local, and an included
header can supply a static inline definition. The map marks `main` as an entrypoint.
Pointers, member calls, macros, conditional branches and missing headers can
leave unresolved evidence. The analyzer recognizes simple header guards. It
does not expand macros, search compiler include paths, resolve transitive
includes or infer build flags. This is source analysis, with no build or execution.

Use `ground --targets src/main.c:main include/api.h:parse` to check function
definitions, prototypes, typedefs, named tags and macros. `ground --diff HEAD`
checks for stale mentions of removed header names and externally visible
function definitions. Triage counts direct local header consumers using its
existing package and test-file rules.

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

### Record per-cell conformance evidence

Phase 12/13 deliver a `conformance` subcommand family for capability-scoped distribution evidence (`docs/specs/phase-12.md`, `docs/specs/phase-13.md`). One cell is one `(host, backend, profile)` combination and carries exactly one state from `live | hermetic | unavailable` — no synonyms. `live` is a real end-to-end run observed at a pinned revision; `hermetic` is a deterministic replay of pinned fixtures; `unavailable` is unmeasured and requires a non-empty reason, carries zero attempts and no counts.

```bash
# 1. Preregister before any run: bind cells, held-out corpus digests, attempts, thresholds
python3 scripts/lcb.py --repo . conformance preregister \
    --cells cells.json --output evidence/preregistration.json

# 2. Record one factual row per cell; --preregistration makes it a qualified row
python3 scripts/lcb.py --repo . conformance record \
    --observation observation.json \
    --output evidence/claude-bwrap-cli-json-v1.json \
    --preregistration evidence/preregistration.json

# 3. Inspect recorded rows (read-only; unbound observations stay readable but cannot qualify)
python3 scripts/lcb.py --repo . conformance show --input evidence/claude-bwrap-cli-json-v1.json

# 4. Adjudicate against the published preregistration
python3 scripts/lcb.py --repo . conformance adjudicate \
    --preregistration evidence/preregistration.json \
    --records evidence/claude-bwrap-cli-json-v1.json \
    --output evidence/adjudication.json
```

Bounded language, by design:

- **Evidence levels are exact.** `live` means a real run at a pinned commit; `hermetic` means a deterministic fixture replay at a pinned commit; `unavailable` means the run could not be made. Nothing else is claimed and a state is never inferred from another cell.
- **Freehand is an evidence producer only.** Recording a cell for a host — `freehand` included — is an evidence statement about one run, never a claim of interactive policy support for that host; that claim belongs to `pack`'s separate verification surface and the `SUPPORT.md` host matrix, which stay unchanged.
- **Chronology and independence are operator prerequisites, not CLI guarantees.** The registration digest is a pure function of the bound content (cell order, corpus order and date independent); turning "preregistered" into a dated fact still requires the operator to publish `registration_digest` out-of-band before any run. Distinct attempt numbers and distinct output digests are consistent with, not proof of, independent executions.
- **No cell is qualified by this mechanism.** Recording a row is possible for any shipped cell; qualifying every shipped host-matrix cell is not claimed, and `pack --target` verification flags are unchanged.

### Exit Codes

| Code | Meaning |
|---|---|
| `0` | Pass / safe |
| `1` | Unexpected internal or I/O error |
| `2` | CLI usage, missing config, or schema/JSON error |
| `3` | Policy / verification / grounding / worktree gate failure |
| `4` | Stop-criteria triggered (`stop_for_human`) |
| `5` | Required external binary missing (`verify` command or `tsc` with `--require-tsc`) or project-check infrastructure error (`observer_pin_mismatch`) |

### Upgrading an installation

Signed project checks and acceptance verify the installation's checker bytes against `observer-pins.json` committed in the authority's `project-approvals/` repository. Upgrading or reinstalling the installation from a release that changed a pinned checker file, or added one to the pinned set, therefore turns a green signed project into exit 5 `infrastructure_error` with reason `observer_pin_mismatch` until the owner re-reviews the changed files and commits fresh pin digests to the authority (the fail-closed pin design of `docs/specs/phase-9.md`, not a regression). Phase 11 changed the pinned `git_ops.py`, `project_cli.py`, `project_seed.py`, `project.py`, `release.py` and `schemas/project_spec.schema.json`, and grew the pin set with `alignment.py` and `schemas/alignment_review.schema.json`; see [SUPPORT.md](SUPPORT.md) for the full list.

### Deployment qualification (F6, read-only)

`python3 scripts/lcb.py [--repo PATH] deploy-qualify [--repo PATH] [--pretty]` (the global `--repo` before and the standard form after the subcommand are honored identically) is an operator-invoked, read-only probe of the three deployment zones (controller install, approval authority, workspace). It reports kernel-observed ownership, effective-account writability over a bounded, declared root set, and the *committed* authority pin file at the authority's HEAD (read via the trusted P9 APIs and compared against the actual installed checkout digests), with role-specific per-zone states — `verified | same_account | chmod_only | cannot_inspect` for the two protected zones, `usable | shared_account | cannot_inspect` for the workspace — and an honest overall verdict (`qualified | unisolated | incomplete`). Isolation is never inferred from path strings, a self-declared UID, or writability alone (a chmod-only shield reads `chmod_only`, never `qualified`), and the workspace may legitimately be executor-writable. It provisions nothing; see [`docs/deploy-qualification.md`](docs/deploy-qualification.md) for the operational prerequisites for a real multi-account private deployment, the three-independent-roles requirement (an account owning both protected zones reads `unisolated`, never `qualified`), and the disposable hosted CI step that measures the three-identity shape.


## System Verification

```bash
python3 -m pip install -r requirements-dev.txt
HOME=$(mktemp -d) pytest -v tests
ruff check scripts tests
python3 scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions
agy plugin validate --strict --json .
python3 scripts/lcb.py --repo . pack --target bare --format zip --output /tmp/lcb-bare.zip
```

### External review verdict

Use the bare bundle installed outside the candidate checkout. Supply an owner-controlled contract and reviewer, or a captured response file, outside that checkout. Each invocation checks the pinned snapshot in fresh isolation. Exit 0 and `accepted` mean the required cases were independently resolved, including confirmed defects. A partial verdict exits 3 and lists unresolved cases. Coverage lists paths without final evidence.

```sh
python3 -I -S "$bundle/scripts/lcb.py" --repo "$checkout" review report --ref "$sha" \
  --contract "$owner/contract.json" --response "$owner/response.json" > "$owner/first.json"
python3 -I -S "$bundle/scripts/lcb.py" --repo "$checkout" review report --ref "$sha" \
  --contract "$owner/contract.json" --response "$owner/response.json" --receipt "$owner/first.json"
```

Use `--reviewer FILE` to run a trusted reviewer directly. For `--response FILE`, capture an envelope with `sha` and `text`. The text holds one JSON object, optionally in a single Markdown fence. The full reviewer object contains `sha` and `proposals` with citations and traces. A single-component runtime case can also use a case ID mapped to `{"status":"defect","line":10}`. LCB computes the outcome from the contract and independent evidence.

### Discover cross-package behavior

```sh
python3 scripts/lcb.py --repo "$checkout" review discover --ref "$sha" --budget 16 --cache-dir "$external_cache"
```

Discovery uses the existing snapshot map to prioritize Python modules with executable docstrings. Each documented example supplies an input and an expected observation. The probe records direct calls between Python packages during that example and repeats candidate observations in a fresh, read-only Bubblewrap namespace. Each finding includes its expression, source line, expected and observed output, and edges in the form `[caller_file, call_line, callee_file, definition_line]`. A reproducible mismatch is a defect in the documented behavior; either the code or its documentation can need correction. A guarded result covers the specific example that ran.

For blind public-API review, add `--scope public-api`. This also checks examples that invoke the documented function inside one package. The report puts replayed defects and related working examples in `review_input.examples`. It lists suspicious unused arguments and identity updates separately in `static_leads_to_verify` for source inspection.

The budget limits modules selected for execution. Each gets at most two attempts, with a separate timeout per attempt. The full static inventory is built first. An optional trusted cache outside the checkout reuses per-file analysis for the same blob, path layout and analyzer version. The report lists parsed files, cache hits, modules selected and dependencies observed again. Runtime outcomes are recomputed on every invocation.

A successful survey command exits 0 and returns its coverage status. Unavailable isolation, missing dependencies, unsupported sources, dynamic boundaries, skipped examples and budget exhaustion appear in `gaps`. This profile relies on executable Python documentation and the installed interpreter. Projects with other interfaces or undocumented invariants need additional oracles. Probes execute subject code in the same isolated process as the observer; the survey supplies evidence for review, and issues no release receipt.

### Review from a bounded packet

LCB makes no claim that this review finds bugs: on 60 real bugs from 60 projects it found none ([decision](docs/adr/0003-blind-review.md)). It explains examples that already fail.

For a single OpenCode turn, prepare the evidence at the reviewed commit and keep the original reply alongside it.

```sh
python3 scripts/lcb.py --repo "$checkout" review packet --ref "$sha" --budget 8 --timeout 8 > packet.json
python3 scripts/lcb.py review expand --packet packet.json --reply raw-reply.txt
```

Ballot generations are explicit and versioned. The default is `--ballot-version 5`, the released public review packet: its discovery profile, option ordering, breadth and evidence selection are unchanged, and existing v5 packets, seals and caches keep working. Pass `--ballot-version 6` to opt into the richer ordinary-pytest profile: verified concrete call witnesses on guarded and defect rows, several genuinely distinct failing inputs per defect component, and spare control capacity filled with confirmed guarded replays from other components, all within the existing 16-defect and 28-control caps. The two generations use the same public ballot semantics and canonical CLI round trip; packet IDs, seal specs and the static inventory cache identity are bound to the generation, so an identical repo SHA and budget never share entries across generations and an old v5 seal is never replaced or mutated. An explicit unsupported version is a CLI usage error (exit 2).

For blind discovery with `--ballot-version 6`, documented modules still take the first budget slots. Within each group, the planner favours distinct public functions with self-calling examples or direct test assertions. It can pair a differently named test file when a resolved call in an `assert` inside `test_<function>` or `test_<function>_…` targets a local definition. It picks one test file per module, preferring additional functions, then total functions, a conventional filename and path proximity. Static calls only guide selection. The two isolated replays still have to agree. Use a fresh seal path to measure new discovery against a previously sealed snapshot.

In v6, vote with exact IDs in `accept`. Use `omit` for P exceptions to `PUBLIC`. Conflicts, non-string votes and unknown IDs produce gaps. An unknown exception withholds the group vote while preserving independent explicit votes. An invalid packet ID or malformed answer envelope still fails the turn.

New v6 packets also check whether replacing one independently failing dependency result restores a failing caller. The check uses two fresh isolated processes, at most 64 observations and at most four additional seconds per packet. It supports simple Python return expressions with one direct call and scalar literal contracts. Only when both votes are accepted can the specific explained observation move to `secondary_symptoms`. The supporting finding is marked `root_candidate`. Other failures remain `unresolved`. These roles apply to observed inputs. They do not establish a unique cause throughout the program. Additional model claims stay in `unverified_extra`.

For coordinator runs, `review expand --packet packet.json --run-result workflow.json --task audit` reads the completed answer from the saved `run drive` result. It matches the reviewed SHA, task prompt and submitted message, so a missing model echo of the packet ID is recoverable. A standalone reply must echo the ID. Use the emitted `prompt` as the coordinator task prompt. Set `opencode.packet_only` to `true` in a review plan to close additional file and tool access for that turn. The blind packet combines examples with assertions from a matching in-tree Python test module. The documentation and test observers share each replay’s existing wall-clock limit. Complete observations survive a later timeout and must recur on the second replay. The optional pytest observer uses system Python in the read-only namespace. Missing pytest, collection failures and timeouts leave gaps. The packet prioritizes confirmed defects and working observations on related APIs. The blind ballot uses one string ID per finding. A reply can accept individual public replay IDs (`P1`, etc.) or the `PUBLIC` group with selected public IDs in `omit`. It can also accept a relation (`R`) or a working boundary example (`W`) by the full ID printed for that claim. An unknown ID leaves a gap. Existing saved packets retain their original reply format. Omitted evidence is counted in the coverage gaps.

For named review, add `--cases public-brief.json` with an array of objects containing `id`, `component` (path and function joined with `::`) and `contract`. Expansion checks the packet digest and resolves submitted votes to the original case IDs and source lines. The returned `sha` and `text` envelope can be passed to `review report --response` for independent named-case verification.

The `review expand` result for a blind envelope also carries the packet's `coverage` and the envelope-level `probe_diagnostics` as sibling top-level fields next to `sha` and `text`, copied verbatim when the input records them. These are recorded mechanical limits of the inspection, not verdicts: `probe_diagnostics` counts rejected observations and unsupported sources, and `coverage` lists selected modules without public claims. They exist so an empty `gaps` list in the expanded ballot cannot be read as complete inspection. Nothing is invented — legacy and named inputs without these fields keep the original `{sha, text}` result — and deciding a grounded defect or guarded verdict still requires the owner contract (`review report` or `project accept`).

A blind packet includes small input variations for implicated public functions. The observer derives its seeds from calls in public examples and tests at the reviewed SHA. It replays small numbers, strings, collections and graph shapes within the existing module budget. The ballot prioritizes explicit public examples and documented graph or callback contracts. For graph-valued inputs it can replay a stated result on an edgeless or complete graph, compare a wrapper to the graph operation named in its documentation, and compare whole-graph and selected-edge predicates on a singleton. A documented per-item callback can be checked with a recording predicate. Where a function still lacks a passing public control, the packet includes small boundary witnesses. The prompt shows the expected and observed public mismatches and includes the documented context for boundary judgments. A supplemental finding can refer to a unique packet function by name. Unbound supplemental findings remain in the gaps while valid ballot votes retain their source locations. These samples report observed values. A reviewer must explicitly identify which values satisfy the public contract before they appear as working findings. For nested calls, a failing outer project function leaves the inner function unresolved. Transparent builtin materializers such as `list` can still expose the inner result.

A blind packet can be published once using `review packet --ref SHA --seal FILE`. A later process can supply the same file and `--expect-id ID` to verify that it uses the original evidence, prompt, SHA and replay limits. Omit the seal and retain `--expect-id` to check an independent cold build. A mismatch returns an error. The packet lists selected modules without a public claim. Its envelope retains the runtime gap counters in `probe_diagnostics`.

For an OpenCode server with a configured packet-specific model variant, set `opencode.packet_variant` in a `packet_only` review plan. The coordinator checks the variant on the session and the completed reply, including during recovery. Omitting it uses the existing model default.
