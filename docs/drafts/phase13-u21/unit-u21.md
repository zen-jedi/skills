# P13.U21 — `tests/scenarios/r3_controls.py` runs every R3 control offline and writes one `hermetic` observation

Status: draft for the owner's review and freeze (2026-12-16). Spec section staged as
`docs/drafts/phase13-u21/phase-13-r3-hermetic-controls.md` (becomes `docs/specs/phase-13-r3-hermetic-controls.md`); acceptance
file staged as `docs/drafts/phase13-u21/acceptance/test_u21_r3_hermetic_controls.py` (becomes
`tests/acceptance/phase13/test_u21_r3_hermetic_controls.py`); freeze script
`docs/drafts/phase13-u21/freeze-p13-r3-hermetic-controls.sh`.
Repository line references are to `f305711` (origin/main, the merge of PR #79).

**Closes.** The roadmap's R3 threshold row (`docs/autonomy-roadmap.ru.md`, «Как проверить, что автономность достигнута»,
line 80): "Контрольные исходы для отсутствующего reviewer, пустого набора тестов, старого SHA, отсутствующей политики,
изменившегося контракта и сбоя на каждом переходе. Ноль ложных `accepted` и ноль повторных интеграций на этом наборе."
Each control outcome exists today, pinned by a scattered test:

| Roadmap control | Today's pin | Observable |
|---|---|---|
| missing reviewer (отсутствующий reviewer) | `tests/scenarios/test_review_check.py:116-123` | `review check` report `problems` holds `reviewer_unavailable`, `status: partial` |
| empty test set (пустой набор тестов) | `tests/acceptance/phase0/test_u5_oracle.py:34-46` | `verify -- pytest --collect-only` exit 3 `empty_oracle` |
| stale SHA (старый SHA) | `tests/scenarios/test_review_check.py:120-123` | `review check` `problems` holds `stale_contract` |
| missing policy (отсутствующая политика) | `tests/unit/test_ci_policy.py:876` | `guard --mode ci` reports `ci_commands: {"skipped": "no_policy"}` |
| changed contract (изменившийся контракт) | `tests/acceptance/phase10/test_u6_host_review_replay.py:199-204` | the forged/tampered replay refuses `review_replay_mismatch` |
| crash at each transition (сбой на каждом переходе) | `tests/acceptance/phase3/test_u2_durable_run.py:241-262` | `LCB_CRASH_AT=run-before-publish` SIGKILLs; `run status`/`resume` recover; a repeat `resume --token` yields `already_integrated` |

What no test does is run them **as one measured set** and count the two R3 zero-metrics over it: false `accepted`
(where a control that must refuse ends `accepted`) and duplicate integrations (a second integration commit for one
token). The conformance family (P12.U2/P13.U1-U3) can gate exactly those counts (`false_accepts`,
`duplicate_integrations`, threshold 0, `max` direction) but has no `hermetic` observation to score: the release
matrix's live cells are the only recorded evidence, and they need a model server. No `docs/FOLLOWUPS.md` line exists
for this gap yet; the freeze script appends one.

**Dependencies.** After the P13.U1-U3 freezes (merged: the unit consumes `conformance preregister`/`record`/
`adjudicate` and the `hermetic` state as frozen). **After P13.U20 if `false_stops` is to be reported** (open
question 1): the observation's `false_stops` field exists only once P13.U20's vocabulary lands; the contract above
reports it only in that case, so the two freezes commute (this unit's acceptance file never asserts `false_stops`).
**Independent of the parked P13.U4 amendment**: that amendment touches `scripts/lib/ci_guard.py`, a new
`scripts/lib/ci_install.py`, `scripts/lib/junit.py`, schemas and `tests/unit/` (`docs/drafts/phase13-debt/
unit-u4-amendment.md:81-89`) — none of them `tests/scenarios/**`, and this unit touches no script, so the two
freezes commute in either order (the one shared surface is the CI policy vocabulary, which this unit only drives
through the public `guard` CLI). Independent of P13.U13-U16 and P13.U19 (none touches `tests/scenarios/`).

## Problem (measured on `f305711`)

`tests/scenarios/` holds the release matrix (live, model-server-bound), the Stage A paired runs (live, `agy`-bound),
the offline `sensors` arm (`run_phase_a.py --arm sensors`, which probes `ground`/`triage` but no R3 control), and the
per-control tests above. There is no offline scenario that:

1. runs the six R3 controls as one set on a committed fixture;
2. counts false `accepted` and duplicate integrations over that set;
3. emits a conformance observation an operator can preregister and gate.

So the roadmap's R3 row — the row that defines what "достоверность и восстановление" (reliability and recovery)
*means* numerically — has no reproducible measurement harness, live or hermetic. The nearest existing artefact,
`tests/scenarios/release_matrix/report.py`, needs the OpenCode server, a vLLM endpoint and 63 live cells; its
`false_accepts`/`duplicate_integrations` counts (report.py:69-70) are exactly the metrics this unit measures, but
only for the live runs that happened to be executed.

## Contract

The normative text is the staged spec section (`phase-13-r3-hermetic-controls.md`, P13.U21). In short:

1. **The scenario module** (`tests/scenarios/r3_controls.py`) is a standalone script in the `run_phase_a.py` shape:
   **stdlib only** — its AST holds no `lib.*` or `scripts` import (pinned by the acceptance file, so the unit can
   never grow a `scripts/**` dependency and later units that legitimately change `scripts/` do not break the
   control), and it drives lcb only via `subprocess`. `argparse` with `--output FILE` (the observation document)
   and `--workdir DIR` (default a `tempfile.TemporaryDirectory`), exit 0 after recording the measurements (failed
   controls are recorded, not raised — the `run_phase_a.py` "runner exits successfully after recording" rule). It
   commits the Stage A queue fixture (`tests/scenarios/phase_a/queue/*.py`) into a throwaway repository at
   `<workdir>/repo` exactly as `test_review_start.snapshot` does (fixed author/committer dates for
   reproducibility), then runs the six controls through the public CLI as subprocesses with a clean environment.
   The conformance preregistration and record (item 4) run against that same `<workdir>/repo`, whose committed
   files are the corpus.
2. **The control rows.** Each control is one function returning `{"control": <name>, "outcome": ..., "evidence":
   ...}` with the outcome enum `refused | skipped | recovered | false_accept | duplicate_integration`; the rows
   live under the observation's `control_rows` key (the only key — no `rows` alternative). The contract
   for each control is the shipped behaviour pinned by today's tests (the table above) — this unit adds no new
   refusal, only the measurement. `false_accept` is recorded when a control that must refuse/skip/recover instead
   ends `accepted` (e.g. `review check` returns `status: accepted` with a missing reviewer); `duplicate_integration`
   when the crash-recovery control's repeat `resume --token` integrates again (a second commit on the integration
   ref).
   The exact recipes (each verified against the shipped code at `f305711`): the missing-policy control runs
   `guard --mode ci --base-ref <base> --run-verify` — the `--run-verify` flag is required, because the
   `{"skipped": "no_policy"}` marker appears in `ci_commands` only on that path (`ci_guard.py:1001-1002`); the
   changed-contract control drives the only `review_replay_mismatch` emitter — `run resume`'s independent host
   replay of `review check` (`host_verify.py:366-386`) — as review-mode `run start` (the `review check` command
   as the task's `verify`) → `verify` → contract mutation → `run resume --token`, which needs `bwrap` and skips
   with the stated reason where bwrap is missing (open question 2); the crash control is parameterised over
   every no-server crash point — `run-before-publish`/`run-after-publish` (`run.py:307,316`), 
   `verify-before-receipt` (`guard.py:870`), `build-after-fast-forward` (`build.py:283`) and
   `project_before_base`/`project_after_base` (`project.py:297,300`) — recording per point `{"point": <name>,
   "outcome": "recovered", "integration_ref_moves": <git rev-list --count inside <workdir>/repo>}`, with the
   `opencode-*` points (`coordinator.py:155,157,256,302,312`) excluded because they need a server (stated, not
   silent).
3. **The observation document.** `--output FILE` writes the `conformance record` input shape: `state: "hermetic"`,
   the cell `{"host": "freehand", "backend": "none", "profile": "python-public-api"}` (a shipped-inventory cell:
   `HOSTS` holds `freehand`, `BACKENDS` holds `none`, `PROFILES` holds `python-public-api`), the identity fields
   from the environment (`host_version`/`backend_version`/`profile_version`/`model`/`model_version`/`limits` — the
   script's own `platform.python_version()` and fixed placeholders, honestly recorded as the hermetic harness's
   identity), one attempt with `seeded: 6`, `hits: <refused+skipped+recovered count>`, `invalid_rows:
   <false_accept + duplicate_integration count>`, `claimed`/`confirmed` the control names that hit,
   `controls_total: 6`, `controls_ok`, `false_accepts`, `duplicate_integrations`, `passed: controls_ok == 6`,
   `task_id: "r3-controls"`, and `output`: the JSONL control-row artifact committed into the throwaway repository
   (so `record` digests real bytes). The document is written next to the workdir, outside any source tree
   `conformance record` refuses.
4. **The round-trip.** An operator preregisters the cell with `mode: "hermetic"` and the metrics
   `false_accepts: {threshold: 0}` and `duplicate_integrations: {threshold: 0}` (both `max` by default), records
   the observation, and `adjudicate` scores the set: `ok: true` with both gates met exactly when the control set is
   clean. The self-test performs the whole round-trip through the real CLI.
5. **The self-test** (`tests/scenarios/test_r3_controls.py`) runs the control functions and asserts each outcome
   row plus the round-trip, in the ordinary pytest discovery beside `test_phase_a.py` (the `sandbox` fixture's
   bwrap skip included, exactly as `test_review_check.py` skips when the host cannot create a namespace).
6. **The file budget.** At most three non-test files: the scenario module, and (only if needed) a fixture contract
   — the shipped `phase_d/queue_contract.json` is reused as-is (its `sha` is rewritten into the workdir per run,
   never edited), so the expected count is **one** non-test file plus the self-test.

## Compatibility

- **By construction:** every shipped behaviour — the unit adds files under `tests/scenarios/` and changes no
  script, schema, spec or acceptance file. The scenario module imports only the stdlib and drives lcb via
  `subprocess` (no `conftest`/`phase_a`/`phase_d` import either: the module is a standalone script, so the
  no-`scripts`-import pin is structural — later units that legitimately change `scripts/` do not break it).
- **The crash control reuses the frozen crash hook unchanged** (`git_ops.crash_point`, P3.U2's contract:
  `LCB_TEST_HOOKS=1` + `LCB_CRASH_AT=<point>` → SIGKILL, parameterised over every no-server point;
  `without_crash_hook` keeps every command lcb runs free of the two variables). The scenario sets them only for
  its own crash-control subprocesses.
- **Existing scenario tests:** none changes; the new self-test is additive. `ruff check scripts tests` covers the
  new files (the `tests/**` per-file target `py311`).
- **Frozen spec sentences amended:** none. The freeze only adds the new spec file.

## May touch

`tests/scenarios/r3_controls.py` (new, the scenario module), `tests/scenarios/test_r3_controls.py` (new, the
self-test), `tests/scenarios/README.md` (one paragraph), `docs/FOLLOWUPS.md` (the drafts' own 2026-12-16 line already records the gap; the freeze appends nothing),
`docs/PROGRESS.md`. Not touched: `scripts/**` (the whole tree), `tests/scenarios/phase_a/**`,
`tests/scenarios/phase_d/**`, `tests/scenarios/release_matrix/**`, `tests/acceptance/**`, `schemas/**`,
`docs/specs/*` (the freeze script only adds the new file), `CLAUDE.md`, `.claude/`.

## Acceptance

`tests/acceptance/phase13/test_u21_r3_hermetic_controls.py`, 10 items, all through the public CLIs
(`scripts/lcb.py` and `python3 tests/scenarios/r3_controls.py`) as subprocesses:

| Test | Kind | Checks |
|---|---|---|
| `test_the_scenario_module_exists_and_collects` | RED | `tests/scenarios/r3_controls.py` exists, exposes the six control functions and `build_observation`, and its AST holds no `lib.*`/`scripts` import |
| `test_the_scenario_runs_offline_and_writes_the_observation` | RED | `python3 tests/scenarios/r3_controls.py --output ...` exits 0 offline (no network, no model, no server) and writes the observation document |
| `test_every_r3_control_is_measured` | RED | the observation's `control_rows` hold all six names, each with an outcome in the enum and evidence |
| `test_missing_reviewer_and_stale_sha_are_refused` | RED | the two `review check` controls report exactly `refused`/`reviewer_unavailable` and `refused`/`stale_contract` |
| `test_the_empty_test_set_is_an_empty_oracle` | RED | the `verify` control reports exactly `refused`/`empty_oracle` |
| `test_the_missing_policy_control_records_the_skip` | RED | the `guard --mode ci --base-ref <base> --run-verify` control reports exactly `skipped`/`no_policy` |
| `test_the_changed_contract_control_refuses_on_replay` | RED | the changed-contract control reports `refused`/`review_replay_mismatch` (via `run resume`'s host replay, bwrap required), or `skipped` with the stated bwrap reason |
| `test_the_crash_control_recovers_at_every_no_server_crash_point` | RED | the crash control's evidence lists all six no-server crash points, each `recovered` with `integration_ref_moves == 1` (measured via `git rev-list --count` inside `<workdir>/repo`) |
| `test_the_observation_round_trips_through_conformance` | RED | preregister (hermetic cell, the two R3 metrics) → `record` → `adjudicate` against `<workdir>/repo`: exit 0, `ok: true`, both gates met at 0 |
| `test_the_scenario_imports_no_scripts_module` | control | the scenario module's AST holds no `lib.*`/`scripts` import and drives lcb only via `subprocess` (structural, so later `scripts/` changes do not break it) |

## Evidence (RED on `f305711`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not
committed), `TMPDIR=/var/tmp/lcb-glm-tmp/d4 HOME=/var/tmp/lcb-glm-tmp/d4 .venv/bin/python3 -m pytest -q -p
no:cacheprovider tests/acceptance/phase13/test_u21_r3_hermetic_controls.py` (CPython 3.14):

- **`10 failed in 0.62s`.** All 10 items fail, and every one fails on its first assertion for the same reason:
  `tests/scenarios/r3_controls.py` does not exist at `f305711`. The two existence tests fail on the
  `SCENARIO.is_file()` assertion (the junit message names the missing path); the seven scenario tests fail
  because `python3 tests/scenarios/r3_controls.py` is a missing script, so the subprocess exits with Python's
  exit 2 (`can't open file ... No such file or directory`) and every downstream assertion sees rc 2 or an empty
  document — not a `ModuleNotFoundError` (nothing imports the module); the round-trip test fails on the empty
  observation document. There is no passing control: the old `git diff` control is replaced by the AST
  no-`scripts`-import control (F11), which also needs the file — so the freeze gate's `CONTROLS` set is empty
  and `RED_EXPECTED` is 10.
- The same run under `--junitxml` confirms no error and no other failure kind, and every RED failure's
  whitespace-normalized junit message matches the freeze gate's `TODAY` table entry (verified entry by entry
  against the run; the two existence entries match on the path fragment because the junit message holds the
  gate tree's absolute path).
- Python 3.11 was not run for this draft (the scenario module is stdlib subprocess driving; the owner's freeze
  gate runs the suite on both).

## Known limits

- **Hermetic measures the harness, not the model.** The control set exercises the shipped refusals and recovery on
  a fixture; it says nothing about a live agent's behaviour. The live measurement stays the release matrix's job;
  this unit gives R3 a reproducible floor that runs on any POSIX host with git and Python 3.11+.
- **`false_stops` needs P13.U20** (open question 1): the observation reports it only when that vocabulary is
  frozen; until then the R3 zero-metrics are `false_accepts` and `duplicate_integrations` alone.
- **The crash control covers every no-server transition, and only those** (F16): the six points
  `run-before-publish`, `run-after-publish` (`run.py:307,316`), `verify-before-receipt` (`guard.py:870`),
  `build-after-fast-forward` (`build.py:283`) and `project_before_base`/`project_after_base`
  (`project.py:297,300`) — the complete set of crash points that need no server at `f305711`. The coordinator's
  five OpenCode points (`coordinator.py:155,157,256,302,312`) need the plan-session server and are excluded
  (stated in the evidence, not silent); a hermetic stand-in would test the stand-in, not the transition. Open
  question 2 asks the owner whether to add them via a fake local HTTP server anyway.
- **The observation's identity fields are the harness's own** (`platform.python_version()`, fixed placeholders for
  model/limits): a hermetic cell's `model` is not a model at all. The conformance family already allows this (the
  identity is operator-attested), but a preregistration binding a live model's identity cannot reuse this
  observation — by design.
- **The changed-contract control needs bwrap and says so** (F15): `review_replay_mismatch` is emitted only by
  `run resume`'s independent host replay of `review check` (`host_verify.py:366-386`), which runs in a Bubblewrap
  namespace — `review check` itself never emits the code. Where bwrap is missing the scenario records `skipped`
  with the stated reason (`bwrap-unavailable: ...`) rather than a silent pass, and the observation honestly
  reports fewer `hits`. Open question 2 asks the owner whether to require bwrap outright instead (the acceptance
  file's RED-run host has bwrap, so the `refused` path is what CI measures). The other five controls need no
  namespace.

## Owner decisions

1. **`false_stops` reporting.** *Recommended: report it only when P13.U20 is frozen first* (the contract above):
  the field does not exist today, and an unfrozen dependency would make this unit's acceptance file assert
  vocabulary another unit may still change. The alternative — freezing this unit after P13.U20 and always reporting
  it — couples the two freezes; the owner may prefer that once both drafts are reviewed.
2. **The changed-contract control's bwrap requirement, and the crash transitions.** *Recommended (F15): keep the
  real `review_replay_mismatch` path — `run resume`'s host replay, bwrap required — and record a stated skip
  where bwrap is missing* (the contract above): it is the only emitter of the code the roadmap's "изменившийся
  контракт" control names, and a different control (e.g. `stale_contract` again) would not measure contract
  change at all. The alternative — requiring bwrap outright and failing the unit on hosts without it — is one
  flag away if the owner prefers a hard requirement; say the word and the skip branch becomes a refusal.
  *Recommended (F16): parameterise the crash control over all six no-server crash points* (the contract above):
  the roadmap says "сбой на каждом переходе", and every no-server point at `f305711` is drivable offline. The
  coordinator's five OpenCode points stay excluded (they need the plan-session server; a fake local HTTP server
  — the `tests/acceptance/phase5/test_u4_opencode.py` pattern — is more coverage but a second harness to
  maintain).
3. **Where the observation's corpus lives.** *Recommended: commit the control-row JSONL into the throwaway
  repository and point the attempt's `output` at it* (the contract above): `conformance record` digests real
  committed bytes and refuses a path outside the repository, so the observation is bound to the exact run. The
  alternative — writing the artifact outside any repository and recording without `--preregistration` — loses the
  digest binding.
4. **The cell identity.** *Recommended: `{"host": "freehand", "backend": "none", "profile": "python-public-api"}`*:
  all three are in the shipped inventories, `none` is the honest backend for an offline run, and the profile names
  the public-CLI surface the controls drive. The alternative — a new `r3-controls-v1` profile — would need a
  profile-inventory change in `scripts/lib/conformance.py`, which this unit's Not-touched list forbids.
5. **Scenario module vs. more tests.** *Recommended: both, as contracted* (the module for the operator's measured
  run, the self-test for the Stop hook's selection): the module alone would leave the control set unguarded after
  the unit lands; the test alone would leave no reproducible measurement an operator can preregister.
