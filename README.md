# lcb

## System Overview

Autonomous, harness-independent large-codebase CLI sensors (`scripts/lcb.py`) and minimal skills (`skills/lcb-*/SKILL.md`), benchmarked in clean-room worktrees against [`deepseek-harness`](tests/scenarios/tasks.json).

### Tier Architecture

- **Tier 0 (Bare Host)**: Python 3 stdlib-only CLI ([`scripts/lcb.py`](scripts/lcb.py)), 12 JSON schemas ([`schemas/`](schemas/)), POSIX Git hooks ([`adapters/git-hooks/`](adapters/git-hooks/)), CI workflow ([`adapters/github-actions/lcb-guard.yml`](adapters/github-actions/lcb-guard.yml)), and canonical [`skills/lcb-*/SKILL.md`](skills/). Requires only `python3` (`3.11+`), `git`, and POSIX `sh`.
- **Tier 2 (Host Hook Enforcement)**: Thin host-specific wrappers under [`adapters/`](adapters/) backed by Tier 0 `lcb.py guard` (`PreToolUse` / `BeforeTool` / `Stop`). See [`SUPPORT.md`](SUPPORT.md) for live-probed vs `UNVERIFIED` hosts.

## Subdirectories & System Boundaries

- `scripts`: [`./scripts/README.md`](./scripts/README.md) — Top-level CLI dispatcher ([`scripts/lcb.py`](scripts/lcb.py), `[scripts/lcb.py:main]`) and [Python 3 standard-library modules](./scripts/lib/README.md) for Git operations, triage, guard decisions, grounding and packaging.
- `adapters`: [`./adapters/README.md`](./adapters/README.md) — Host integrations for `antigravity`, `claude`, `codex`, `gemini`, `opencode` and `zcode`, plus `git-hooks` and `github-actions`. The [Pi extension](SUPPORT.md#pausing-pi) handles pause and resume separately.
- `skills/lcb-spec-plan`: [`./skills/lcb-spec-plan/SKILL.md`](./skills/lcb-spec-plan/SKILL.md) — Pre-code TBD interview, door marking, and wave slicing.
- `skills/lcb-triage-gate`: [`./skills/lcb-triage-gate/SKILL.md`](./skills/lcb-triage-gate/SKILL.md) — Blast-radius triage before reads/edits.
- `skills/lcb-greenfield-build`: [`./skills/lcb-greenfield-build/SKILL.md`](./skills/lcb-greenfield-build/SKILL.md) — Records CLI from an approved spec, checked with `project init/check/accept`.
- `skills/lcb-characterize-refactor`: [`./skills/lcb-characterize-refactor/SKILL.md`](./skills/lcb-characterize-refactor/SKILL.md) — Pre-refactor characterization pins, test locking, waves.
- `skills/lcb-state-audit`: [`./skills/lcb-state-audit/SKILL.md`](./skills/lcb-state-audit/SKILL.md) — Replay-verified `[file:line]` multi-handler state audit & fast repro.
- `skills/lcb-deep-review`: [`./skills/lcb-deep-review/SKILL.md`](./skills/lcb-deep-review/SKILL.md) — Read-only review with grounded citations and a two-axis merge verdict.
- `skills/lcb-harness-ratchet`: [`./skills/lcb-harness-ratchet/SKILL.md`](./skills/lcb-harness-ratchet/SKILL.md) — Negative-tested defect sensors, diff-scoped doc drift, `AGENTS.md` ratchet.

## Global Invariants

- **Stdlib-only & zero-fork discipline:** `[scripts/lib/pack.py:_validate_scripts_stdlib_only]` restricts `scripts/**/*.py` to Python stdlib plus internal `lib`/`scripts` imports; `[scripts/lib/pack.py:_validate_adapters_single_source]` forbids `SKILL.md` forks or copied 12-word skill prose anywhere under `adapters/`. `adapters/opencode` adds zero npm dependencies and exposes only `[adapters/opencode/index.mjs:lcbOpenCodePlugin]`.
- **Containment & scope locks:** Target paths must resolve inside the repository root via `[scripts/lib/git_ops.py:realpath_in_repo]`; `[scripts/lib/triage.py:_handle_triage]` reports stop criteria (`missing_oracle`, `mixed_tidy_and_fix`, `public_api_or_migration_seam`) as warnings and never blocks on them; `[scripts/lib/guard.py:_evaluate_guard]` and `[scripts/lib/guard.py:_check_proposed_write]` refuse files outside the scope, protect locked baseline tests and `.lcb/` state.
- **Fail-closed hooks with narrow external memory exception:** Git hooks (`pre-commit`, `pre-push`) and host tool and stop hooks (`hook-pretool`, `hook-stop`, `hook-claude-*`, `hook-codex-*`, `hook-gemini-*`, `hook-opencode-*`, `hook-zcode-*`) allow when `.lcb/scope.json` is absent, fail closed when active on writes they recognize (reading a shell command is a hint, not a boundary: `docs/adr/0001-shell-writes.md`), and allow external harness memory writes only for structured file edit/patch tools via `[scripts/lib/guard.py:_is_allowed_external_write]` (never in `[scripts/lib/shell_guard.py:_check_run_command]`).
- **Deterministic verification & packaging:** `[scripts/lib/pack.py:handle_pack]` enforces strict validation, refuses target overwrites, gates unverified targets behind `--allow-unverified`, and checks output skill SHA-256 parity.

### What each result establishes

Use the current artifact, inputs and command result together. A successful diagnostic
can narrow a problem while leaving the final decision open.

| Evidence | What was checked | What remains unverified |
|---|---|---|
| `ground` | A path, line, symbol or link resolves in the inspected scope. Optional `--review-sha <full-commit-id>` checks Git cleanliness and HEAD before and after the scan. `--assumptions` identifies selected mocks, skips and patches. | The interpretation of a citation and behavior hidden by uninspected assumptions. |
| `guard` | The changed files stay inside the current scope and its locked tests are unchanged. In CI with `--run-verify`, the policy's commands also passed and executed tests. | Locally, whether any test was run. Anywhere, whether the chosen tests cover the requirement. |
| `prove-test` | A fresh `PROVEN` receipt records that a named test file fails or errors on the base code. `base_passed` records that the named tests already pass there. | The cause of the failure, the result on the changed code, other snapshots and general correctness. |
| `project accept` | `accepted` records completion of the required checks on the bound inputs. `partial` leaves acceptance open. | Whether the approved spec captures user intent. Read `epistemic_level` separately. A critic assertion leaves author identity unverified. |

These conclusions depend on the trusted controller and installation, the approval
authority where required, and the actual isolation backend and tools. Digests detect
changed bytes. They cannot establish who produced an observation. A timing sample,
a routing score or a cached analysis never replaces fresh acceptance.

## Global Side Effects

- **Repository state & git object store:** `triage` (unless `--dry-run`) and `scope lock-tests` create/update `.lcb/scope.json`; `[scripts/lib/git_ops.py:compute_tree_hash]` creates temporary index directories (`lcb-idx-`) and writes blob/tree objects to the git object store without modifying the real index.
- **Subprocesses & host hooks:** CLI subcommands spawn `git`, the test commands of `prove-test` and `guard --mode ci --run-verify` (`shell=False`), and optional `tsc --noEmit`; POSIX Git hooks `exec` `lcb.py guard`; [OpenCode](adapters/opencode/README.md) uses `index.mjs` on 1.x and the `./server` export (`server.mjs`) on 2.x. Only the 1.x route supplies `LCB_ROOT` and `LCB_BIN` through `shell.env`.
- **Bundle artifacts & stdio:** `[scripts/lib/pack.py:handle_pack]` writes bundle directories or reproducible `zip`/`tar.gz` archives with `pack_manifest.json`; all CLI commands emit JSON to stdout (`[scripts/lib/git_ops.py:json_emit]`) and diagnostics to stderr (`[scripts/lib/git_ops.py:diag]`).

Generated JSON follows the [scope][output:.lcb/scope.json] schema.

[output:.lcb/scope.json]: schemas/scope.schema.json

## Skills (`skills/`)

The [seven skills](skills/) ship with nine `references/*.md` files. Read the linked references as needed. See the [inventory check](SUPPORT.md#seven-skill-inventory-on-2026-12-19) for the tested hosts.

All `7` canonical skills (`<= 450` words strict; byte budgets and SHA-256 digests are owned by `validate` and `pack_manifest.json`; the exact YAML frontmatter subset a `SKILL.md` may use is in [`docs/frontmatter-yaml-subset.md`](docs/frontmatter-yaml-subset.md)):

| Skill | Purpose |
|---|---|
| [`lcb-spec-plan`](skills/lcb-spec-plan/SKILL.md) | Before code: one-question TBD interview, `two_way`/`one_way` doors, waves |
| [`lcb-triage-gate`](skills/lcb-triage-gate/SKILL.md) | Blast-radius triage before reads/edits |
| [`lcb-greenfield-build`](skills/lcb-greenfield-build/SKILL.md) | Records CLI from an approved spec with `project init/check/accept`; [no measured gain](docs/adr/0002-build-skill.md) for other new code |
| [`lcb-characterize-refactor`](skills/lcb-characterize-refactor/SKILL.md) | Pre-refactor characterization pins, test locking, mutant-backed `prove-test`, waves |
| [`lcb-state-audit`](skills/lcb-state-audit/SKILL.md) | Replay-verified `[file:line]` multi-handler state audit & fast repro proven with `prove-test` |
| [`lcb-deep-review`](skills/lcb-deep-review/SKILL.md) | Read-only PR/subsystem review: verified findings vs `unverified_extra`, merge danger |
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
pytest -v
python3 scripts/lcb.py guard --mode cli
python3 scripts/lcb.py ground --citations src/foo.py:bar --check-links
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

`ground --diff` reports functions, classes and other exported names that the change removed or
renamed while a document near the changed file still mentions them. It checks nothing else in
those documents. Add `--check-links` to check their relative links, and use `--citations` for
individual `file:line` or `file:symbol` references.

### Limit shell writes to recorded directories

In a standalone Linux checkout with a committed LCB policy, use an LCB installation outside the checkout.
After `triage` records whole directories, opt in per command.

```bash
python3 scripts/lcb.py --repo /path/to/repo triage --targets src --verification-cmd pytest
python3 scripts/lcb.py --repo /path/to/repo sandbox-exec -- sh -ec 'cd src && git status --porcelain'
```

Check `scope show` first. Every allowed entry must have the directory form `src/**`.
One file entry refuses the whole command. The command runs in bwrap and returns its own status.
Keep the existing hooks and finished-tree guard.
See [requirements and limits](docs/operations/isolation-backend.md#scoped-commands).

### Save full ground and triage reports

Use `--compact FILE` for a short JSON summary on stdout and the full UTF-8 report in a new file outside the checkout. Use an existing directory on a filesystem that supports hard links. The path is relative to the working directory. Existing files are never replaced.

```bash
python3 scripts/lcb.py --repo /path/to/repo ground --assumptions --compact /tmp/assumptions.json
python3 scripts/lcb.py --repo /path/to/repo triage --targets src/foo.py --dry-run --compact /tmp/triage.json
```

Each summary includes the absolute path, byte count and SHA-256 in `full_json`. Preview lists pair `items` with an `omitted` count. The 50,000-byte stdout limit applies even with `--pretty`. Without `--compact`, the full report still goes to stdout.

Both `--compact` commands stream the full report to disk and compute SHA-256 as they write. Each write is at most 64 KiB. The report data stays in memory, and the JSON encoder can hold a single long string at a time. It never builds a second string containing the entire document.

- `ground-summary-v1` reports occurrence counts, files scanned, reasons for skips and examples. Combine `--assumptions` with citations, diff, link or TypeScript checks. A failing check still returns 3 and saves the full report. A rejected `--review-sha` publishes nothing.
- `triage-summary-v1` reports the lane, stop criteria, warnings, impact counts and next action. Only `--dry-run` accepts this option. No scope is installed. The proposed scope, its timestamp, all tests and all next steps remain in the file.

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
  and test selector in wave order. These are inspection hints. Always run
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

### Build the import CLI with OpenCode

On Linux, point `--repo` at a new directory outside any existing checkout. The records CLI profile supplies the owner contract, starter and public test. The build records a failing cross-process import test before requesting any implementation. Start OpenCode 2.4.3 with `opencode serve --hostname 127.0.0.1 --port 4096`, configure its `vllm/glm-5.3` model and supply the server password to LCB in `OPENCODE_SERVER_PASSWORD`. Each attempt has its own session of the plan agent with read, glob and grep permissions.

```sh
python3 scripts/lcb.py --repo "$project" project build --server http://127.0.0.1:4096 --brief "$brief"
python3 scripts/lcb.py --repo "$project" project accept --ref HEAD --brief "$brief"
```

Omit `--brief` for the standard reading-list contract. To specify JSON-array storage, supply a JSON file containing `{"profile":"records-cli-v1","storage_format":"json"}`. The first wave asks GLM for the store's `load` and `save` functions. LCB supplies the CLI adapter for this profile. The second wave asks for `merge(rows, text)`, which validates input and applies first-ID-wins handling. The coordinator keeps the accepted storage functions and accepts both bare Python and a single Python code block. Existing runs that submitted full files can continue with their original interface. LCB builds each candidate with a private Git index and runs the public test and owner checks on its committed snapshot in Bubblewrap. The final checks use fresh inputs and independently read the requested storage format.

Repeat the same `project build` command after an interruption. The journal under `refs/worktree/lcb-runs/<id>` belongs to this worktree ([schema](schemas/run.schema.json)). It records the prompt and session/message IDs before dispatch, so keep the OpenCode session store through recovery. It pins the verified candidate before fast-forward and records its token when the wave is accepted. `--wait-seconds` bounds only the wait for OpenCode, and reaching it leaves the active attempt available for recovery. A reply of the form `{"status":"needs_input","question":"..."}` stops the build and records the question for the owner. The default `--max-attempts 3` applies per wave. The final receipt is under `run.completed.validate.build_receipt.observation`. Pass it to `project accept --receipt FILE` to replay it against the same commit in a clean clone.

The [recorded GLM runs](tests/scenarios/results/opencode_build.json) include the wave commits, session IDs, crash checkpoints and independent replay results. The live scenario takes `--case uninterrupted` or `--case recovery` and retains the generated project, its clean clone and receipts in the output directory.

```sh
python3 tests/scenarios/run_opencode_build.py --case recovery --server http://127.0.0.1:4096 --output "$output"
```

### Check C names and header consumers

Use `ground --targets src/main.c:main include/api.h:parse` to check function
definitions, prototypes, typedefs, named tags and macros. `ground --diff HEAD`
checks for stale mentions of removed header names and externally visible
function definitions. Triage counts direct local header consumers using its
existing package and test-file rules.

### Exit Codes

| Code | Meaning |
|---|---|
| `0` | Pass / safe |
| `1` | Unexpected internal or I/O error |
| `2` | CLI usage, missing config, or schema/JSON error |
| `3` | Policy / verification / grounding gate failure |
| `4` | A human has to act (`scope_state_tampered`) or a run waits |
| `5` | Required external binary missing (`prove-test` runner or `tsc` with `--require-tsc`) or project-check infrastructure error (`observer_pin_mismatch`) |

### Upgrading an installation

Signed project checks and acceptance verify the installation's checker bytes against `observer-pins.json` committed in the authority's `project-approvals/` repository. Upgrading or reinstalling the installation from a release that changed a pinned checker file, or added one to the pinned set, therefore turns a green signed project into exit 5 `infrastructure_error` with reason `observer_pin_mismatch` until the owner re-reviews the changed files and commits fresh pin digests to the authority (the fail-closed pin design of `docs/specs/phase-9.md`, not a regression). Phase 11 changed the pinned `git_ops.py`, `project_cli.py`, `project_seed.py`, `project.py`, `release.py` and `schemas/project_spec.schema.json`, and grew the pin set with `alignment.py` and `schemas/alignment_review.schema.json`; see [SUPPORT.md](SUPPORT.md) for the full list.

## System Verification

```bash
python3 -m pip install -r requirements-dev.txt
HOME=$(mktemp -d) pytest -v tests
ruff check scripts tests
python3 scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions
agy plugin validate --strict --json .
python3 scripts/lcb.py --repo . pack --target bare --format zip --output /tmp/lcb-bare.zip
```
