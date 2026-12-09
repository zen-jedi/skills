# P11.U6 — Multi-driver worktree coordinator, stall detector, `max_open_waves`, per-wave `readonly_paths`

Status: draft for owner review. Base: `fdb0ca7` (code identical to `6fa79f7`, `spec-frozen`) plus `P11.U0`. Line numbers below are at that base.

## Closes

- `docs/specs/phase-9.md:213` — "Autonomous builds and tool-driven workers in worktrees", deferred to Phase 11.
- Outline section `P11.U6` (`docs/drafts/phase-11-outline.md`): one driver abstraction over OpenCode 2.4 HTTP, Claude CLI and Antigravity CLI on the one compare-and-swap journal; a deterministic no-progress detector; `max_open_waves`; per-wave `readonly_paths` (keeps a worker from editing heavy unrelated tests such as the `t3/strong/r2` case).

## Dependencies and `May touch`

- **Dependencies.** `P11.U0`, `P11.U1` (scope rules: a driven wave still passes `guard` when a scope is active, through the unchanged `_evaluate_guard` call in `scripts/lib/run.py:_next`), and `P11.U4` (honest host matrix: only `opencode-http`, `claude-cli` and `antigravity-cli` are drivers; `codex`, `gemini` and `zcode` are not). `P11.U7` comes after this unit.
- **May touch.** `scripts/lib/run.py`, `scripts/lib/coordinator.py`, new `scripts/lib/driver_adapters.py`, `schemas/run.schema.json`, and unit tests under `tests/unit/` (`tests/unit/test_run.py` or a new `tests/unit/test_driver_adapters.py`).
- **Not touched.** `scripts/lib/guard.py` (`+0` lines), `scripts/lib/host_verify.py` (the integration-time check lives in `run.py`, before host verification), `scripts/lib/opencode.py` (wrapped, unchanged), `scripts/lib/build.py`, `scripts/lcb.py`, `README.md`, `SUPPORT.md` (no new subcommand or schema file: `run.schema.json` changes additively, so the schema and subcommand counts stay put), `scripts/lib/README.md` (optional; if documented, word-neutral).
- **Read-only consumer.** `readonly_paths` globs are matched with `scripts/lib/triage.py:_matches_glob`, which `P11.U2` owns (literal `[id]` fix). `U6` does not edit `triage.py`.

## Contract

### 1. Plan fields (additive; `schemas/run.schema.json` and `scripts/lib/run.py:_validate_plan`)

| Field | Where | Rule |
|---|---|---|
| `driver` | plan | `{"kind": "claude-cli" \| "antigravity-cli", "command": [argv...], "max_attempts": 1..20}`; exactly these keys; `command` nonempty strings without NUL. Only with `mode: "build"`, never together with `opencode`. Every task then needs a nonempty `prompt` (same rule as `opencode`). |
| `no_progress_rounds` | plan | integer `>= 1`, optional; applies to `opencode` and `driver` plans. |
| `max_open_waves` | plan | integer `>= 1`, optional; applies to every plan (manual too). |
| `readonly_paths` | task | list of nonempty globs, optional (default `[]`); applies to every plan (manual too). |

Any violation exits `2` with `invalid_run_plan` and writes no journal. Plans and checkpoints without these fields stay valid (Phase 5–9 journals read unchanged). The attempt object gains two optional fields: `exit_code` (integer or null) and `error_hash` (64-hex digest). The `prompt` rule in `$defs/plan.allOf` becomes "required when `opencode` or `driver` is present, forbidden otherwise".

### 2. One driver interface (`scripts/lib/driver_adapters.py`)

- `KINDS == ("opencode-http", "claude-cli", "antigravity-cli")`; `for_plan(plan)` returns an object with `start(root, attempt, env)`, `poll(deadline) -> (outcome, data)` and `cancel()`.
- `opencode-http` wraps `scripts/lib/coordinator.py:_receive` unchanged (same session, prompt, observation and error behaviour; `cancel` is a no-op because a later `run drive` re-observes the single turn).
- `claude-cli` / `antigravity-cli` run `driver.command` (argv[0] resolved on `PATH`; missing -> exit `3` `driver_unavailable`, `details.kind`, `details.command`) in the run's worktree, prompt on stdin, own process group, environment without `GIT_*`/`LCB_*` plus `LCB_RUN_ID`, `LCB_WAVE_TASK`, `LCB_WAVE_TOKEN`, `LCB_WAVE_BASE`. `poll` waits until the `run drive --wait-seconds` deadline; at the deadline `cancel` kills the process group and the attempt keeps `last_wait: "wait_timeout"` (`run drive` exit `4`, `reason: "wait_timeout"`).
- Worker identity: the claim's `worker` is the driver kind (`claude-cli`, `antigravity-cli`) or `opencode/vllm/glm-5.3`. A manual `run resume --worker <other>` on a driven run exits `3` `wrong_worker` (generalises `scripts/lib/run.py:542`).

### 3. Driven waves reuse the manual protocol, journal and host verification

A subprocess worker follows the existing manual run protocol: it commits one commit whose parent is `integrated_sha` with the trailer `LCB-Wave: <token>` (amending it on a retry), checked by the unchanged `scripts/lib/run.py:_commit_matches`. The coordinator then runs `verify -- <task.verify>` and integrates only through `run resume --token`, i.e. through `run.py:_verify_on_host` (Bubblewrap host verification, P8.U2), with every journal write a compare-and-swap of `refs/worktree/lcb-runs/<id>` (`run.py:_save`). Nothing new writes refs. Driven saves observe the worker-moved branch head; the journal ref itself stays compare-and-swap.

Per round: `prepare` (append a `pending` attempt with a prompt naming goal, task, base, trailer, verify argv, `readonly_paths` and the previous failure) -> `dispatch` (driver) -> one of: no commit (`head == integrated_sha`) -> attempt `failed`, `reason: "empty_diff"`; commit fails `verify` -> attempt `failed`, `reason: "verification_failed"`, `verification: {exit_code, tests_executed, passed, code}`; commit passes -> `run resume --token` (host verification, integration).

### 4. Deterministic stall detector

Each failed attempt has a failure identity: `error_hash` when stored (`empty_diff`: digest of reason and base tree; `verification_failed`: digest of reason, exit code, test count, `passed`, `code` and the committed tree), else the digest of `reason` and `error` (OpenCode turns). When `no_progress_rounds = N` and the last `N` attempts of the claim all failed with one identity, `_next` returns `{"action": "stop", "reason": "no_progress", "task", "rounds"}`; `run drive` saves `stop_reason: "no_progress"` and exits `4`; `run status` reports the same reason (exit `4`), status `failed` (or `partial` when waves completed). The stall stop wins over `host_budget_exhausted`; different failing trees are progress. Nothing further is dispatched; the journal stays readable.

### 5. `max_open_waves`

On every claim (`run resume --worker`, and `run drive`'s claim), lcb counts the other runs of this worktree and of every linked worktree (`git worktree list --porcelain`, then `refs/worktree/lcb-runs/*`) whose checkpoint holds a non-null `claim`; an unreadable checkpoint counts as open. When that count is `>= max_open_waves`, exit `3` `max_open_waves_reached` with `details.max_open_waves` and `details.open_waves` (sorted `"<worktree>:<run id>"`), no claim and journal unchanged.

### 6. `readonly_paths` at integration

On `run resume --token <active token>` with a wave commit at `HEAD`, and before `run drive` verifies a driven wave, lcb lists the paths changed between `integrated_sha` and `HEAD` with rename detection off (so a rename away from a read-only path names the old path) and matches them against the task's `readonly_paths`. Any match exits `3` `readonly_path_modified` with `details.task` and sorted `details.paths`, before any verification runs; the journal and claim are unchanged. A passing receipt never lifts the refusal.

## Code sites at base

- `scripts/lib/run.py:121` plan key set; `scripts/lib/run.py:148` task field set; `scripts/lib/run.py:354` early `commit` step; `scripts/lib/run.py:384` hosted attempt rules; `scripts/lib/run.py:469` terminal reasons in `_status`; `scripts/lib/run.py:542` `wrong_worker`; `scripts/lib/run.py:552` integration branch; `scripts/lib/run.py:480` journal ref.
- `scripts/lib/coordinator.py:108` `no_opencode_host`; `scripts/lib/coordinator.py:152` OpenCode dispatch; `scripts/lib/coordinator.py:186` per-step save.
- `schemas/run.schema.json` `$defs/plan`, `$defs/task`, `$defs/attempt` (all `additionalProperties: false`).

## Mutants (run on the prototype)

| ID | Mutation | Expected killing test(s) |
|---|---|---|
| U6-M1 | `driver_adapters.stalled` always returns `False` | `test_claude_cli_worker_with_empty_diff_stops_as_no_progress`, `test_antigravity_cli_worker_repeating_one_failing_tree_stops_as_no_progress`, `test_opencode_http_driver_repeating_one_failure_stops_as_no_progress`, `test_changing_failures_are_progress_until_one_repeats` |
| U6-M2 | stall on any `N` failures, ignoring the failure identity | `test_changing_failures_are_progress_until_one_repeats` |
| U6-M3 | `require_readonly_untouched` is a no-op | `test_wave_touching_readonly_paths_is_refused_with_journal_unchanged` (3 cases) |
| U6-M4 | read-only diff with rename detection on | `test_wave_touching_readonly_paths_is_refused_with_journal_unchanged[rename_away]` |
| U6-M5 | `_require_wave_slot` is a no-op | `test_max_open_waves_refuses_a_claim_beyond_the_cap` |
| U6-M6 | cap compared with `>` instead of `>=` | `test_max_open_waves_refuses_a_claim_beyond_the_cap` |
| U6-M7 | `SubprocessDriver.poll` does not kill the worker at the deadline | `test_hung_worker_is_killed_at_the_wait_budget` |
| U6-M8 | driven claim accepts any worker name | `test_driven_run_refuses_a_manual_worker_and_a_missing_binary` |
| U6-M9 | driven integration uses the coordinator's own receipt instead of host verification | `test_driven_wave_passing_only_outside_the_namespace_is_not_integrated` |

## Evidence (measured 2026-12-09)

Clones of `fdb0ca7` with `P11.U0` applied, the acceptance file at `tests/acceptance/phase11/`, `.venv` Python 3.14 (`pytest -n 8`), `CLAUDE_PROJECT_DIR` exported to the main checkout (no effect on results).

| Tree | Collected | Failed | Passed | Skipped |
|---|---:|---:|---:|---:|
| base (`fdb0ca7` + U0) | 30 | 16 | 14 | 0 |
| prototype (`p11u6-prototype.diff`) | 30 | 0 | 30 | 0 |

The 14 base passes are intentional controls: `test_manual_run_protocol_still_integrates_with_host_receipt` and `test_legacy_plan_still_starts_and_matches_schema` (positive regression controls), the 11 `test_malformed_plans_are_refused` cases (these plans are already refused on base, through the closed key set; after U6 they stay refused by the new field rules), and `test_this_file_collects_expected_count`. Every base failure is an assertion on an exit code, error code or field, with no fixture error. Python 3.11 collects the same 30 items. `ruff check` passes.

Mutants: all 9 in the table above were killed on real assertions (U6-M1 by 4 tests, U6-M3 by 3, the rest by 1 each).

Frozen and unit suites on the prototype: `tests/acceptance/phase5`, `tests/acceptance/phase6`, `tests/acceptance/phase8`, `tests/acceptance/phase9/test_u5_project_slice.py` and `tests/unit/test_run.py` gave `752 passed` (0 failed, 0 skipped). `validate --strict --require-skills --builtin-collisions`: `0` errors, `0` warnings. `ruff check scripts tests`: clean. `scripts/lib/guard.py`: unchanged (`2,433` lines). Prototype size: `+430 / -25` over 4 files (`scripts/lib/driver_adapters.py` new, 179 lines).

Runtime: the file takes about 160 s at `-n 8` on a loaded host (Bubblewrap host verification and repeated `verify` runs dominate). Three tests need a working `bwrap` and skip with a reason when it is absent (the manual positive control, the driven integration control and the outside-the-namespace control); `test_wave_outside_readonly_paths_reaches_verification` checks its integration half only when `bwrap` works.

Not prototype-verified: real Claude CLI and Antigravity CLI binaries (the tests use fake executables honouring the documented contract: prompt on stdin, `LCB_WAVE_TOKEN`/`LCB_WAVE_BASE` in the environment, one trailer commit); a human check with real binaries belongs to the phase exit. `max_open_waves` counting across linked worktrees is implemented in the prototype but the acceptance test covers two runs in one worktree only.
