# Phase 13 R3 hermetic controls — one offline scenario runs every R3 control and records one `hermetic` observation

Status: **draft** (2026-12-16), waiting for the owner's review and freeze. One debt unit,
`P13.U21`. It is numbered in Phase 13 because the Stop hook and CI run only `P<n>.U<k>`
units; it consumes the F11 conformance family that `docs/specs/phase-13.md` froze. The rules
of `CLAUDE.md` apply unchanged: one unit per session; the unit is done when its acceptance
file passes and the Stop hook is clean; then one commit `feat(p13.u21): ...` that ticks its
line in `docs/PROGRESS.md` under
`## Phase 13 R3 hermetic controls (docs/specs/phase-13-r3-hermetic-controls.md)`.

The section below is normative. The full draft (problem with measurements, RED evidence,
known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u21/unit-u21.md`. The draft is background, not frozen: where the draft
and this file differ, this file decides, and the implementing session never edits the draft.

## Units

### P13.U21 — `tests/scenarios/r3_controls.py` runs every R3 control offline and writes one `hermetic` observation scoreable by `conformance record` and `adjudicate`

**Closes.** The roadmap's R3 threshold row (`docs/autonomy-roadmap.ru.md`,
«Как проверить, что автономность достигнута»): "Контрольные исходы для отсутствующего
reviewer, пустого набора тестов, старого SHA, отсутствующей политики, изменившегося
контракта и сбоя на каждом переходе. Ноль ложных `accepted` и ноль повторных интеграций на
этом наборе." — the control outcomes for a missing reviewer, an empty test set, a stale SHA,
a missing policy, a changed contract and a crash at each transition, with zero false
`accepted` and zero duplicate integrations over that set. Each control exists today as a
scattered test; nothing runs them as **one measured set** whose false-`accepted` and
duplicate-integration counts an operator can preregister and gate. No `docs/FOLLOWUPS.md`
gap is recorded by the drafts' own `docs/FOLLOWUPS.md` line (2026-12-16); the freeze appends nothing
there.

**Contract.**

- **One scenario module.** `tests/scenarios/r3_controls.py` (a standalone script beside
  `run_phase_a.py` and `run_opencode_delivery.py`, importing nothing outside the stdlib —
  its AST holds no `lib.*` or `scripts` import, pinned by the acceptance file, and it
  drives lcb only via `subprocess`) runs, offline (no network, no model, no OpenCode
  server), the six R3 controls on the shipped Stage A queue fixture
  (`tests/scenarios/phase_a/queue/`, committed into a throwaway repository at
  `<workdir>/repo`, exactly as `test_review_start.snapshot` commits it — the conformance
  preregistration and record below run against that same repository, whose committed
  files are the corpus):
  1. **missing reviewer** — `review check --ref <sha> --contract <contract> --reviewer
     <missing path> --output <dest>`: the report's `problems` holds `reviewer_unavailable`
     and its `status` is `partial`; the row is exactly `{"control": "missing_reviewer",
     "outcome": "refused", "evidence": "reviewer_unavailable"}`;
  2. **empty test set** — `verify -- pytest --collect-only -q tests` (a policy whose
     `verify_commands` allow pytest, on a repository with an empty `tests/`): exit 3
     `empty_oracle`; the row is exactly `{"control": "empty_test_set", "outcome":
     "refused", "evidence": "empty_oracle"}`;
  3. **stale SHA** — `review check` with a contract whose `sha` is not the snapshot's:
     `problems` holds `stale_contract`; the row is exactly `{"control": "stale_sha",
     "outcome": "refused", "evidence": "stale_contract"}`;
  4. **missing policy** — `guard --mode ci --base-ref <base> --run-verify` on a repository
     with no committed policy (the `--run-verify` flag is required: the `{"skipped":
     "no_policy"}` marker appears in `ci_commands` only on that path, `ci_guard.py:1001-1002`):
     the row is `{"control": "missing_policy", "outcome": "skipped", "evidence":
     "no_policy"}` (the guard itself may pass — the control outcome is the recorded skip,
     not a failure);
  5. **changed contract** — the only code path that emits `review_replay_mismatch` is
     `run resume`'s independent host replay of `review check`
     (`host_verify.py:366-386`), so the control drives exactly that: review-mode `run
     start` with the `review check` command as the task's `verify`, `verify` to publish
     the receipt, a mutation of the contract's cases after the reviewer ran (the P10.U6
     forged-receipt shape), then `run resume --token <token>` — the replay refuses with
     `review_replay_mismatch` and the journal stays untouched. The replay needs `bwrap`;
     where bwrap is missing the scenario records `{"outcome": "skipped", "evidence":
     "bwrap-unavailable: the changed-contract control needs bwrap for run resume's host
     replay"}` — a stated skip, never a silent pass (open question 2 asks the owner
     whether to require bwrap outright instead);
  6. **crash at every no-server transition** — the control is parameterised over every
     crash point that needs no server at `f305711`: `run-before-publish` and
     `run-after-publish` (`run.py:307,316`, driven as `run resume` on a claimed wave),
     `verify-before-receipt` (`guard.py:870`, driven as `verify -- <cmd>`),
     `build-after-fast-forward` (`build.py:283`, driven as `project build` on a
     fast-forward), and `project_before_base` / `project_after_base` (`project.py:297,300`,
     driven as `project init` on an existing tree) — each under `LCB_CRASH_AT=<point>` +
     `LCB_TEST_HOOKS=1` (SIGKILL), then the recovery command: exactly one next permissible
     step, the checkpoint published whole or not at all, and a repeat resume yields
     `already_integrated`. Each point records `{"point": <name>, "outcome": "recovered",
     "integration_ref_moves": <count>}` where the count comes from `git rev-list --count`
     inside `<workdir>/repo` (exactly 1 — never a second integration commit, the
     duplicate-integration control). The `opencode-*` points (`coordinator.py:155,157,256,
     302,312`) need an OpenCode server and are excluded — stated, not silent.
  Each control records one row under the observation's `control_rows` key (the only key;
  there is no `rows` alternative): `{"control": <name>, "outcome": "refused" | "skipped" |
  "recovered" | "false_accept" | "duplicate_integration", "evidence": <the refusal code,
  the skip marker, the recovery event or the offending observable>}` — for the crash
  control, `evidence` is `{"points": [<the per-point rows above>]}`. A control that ends
  with `accepted` where the contract refuses is `false_accept`; a second integration commit
  for one token is `duplicate_integration`.
- **One `hermetic` observation.** The script's `--output FILE` writes a conformance
  observation document (the `conformance record` input shape): `state: "hermetic"`, the
  cell `{"host": "freehand", "backend": "none", "profile": "python-public-api"}`, one
  attempt whose `seeded`/`hits`/`invalid_rows`/`claimed`/`confirmed` are the control-set
  counts (seeded = 6 controls, hits = the controls that ended in their refused/skipped/
  recovered outcome, claimed/confirmed = the control names), `controls_total: 6`,
  `controls_ok: <the non-false-accept, non-duplicate count>`, `false_accepts` and
  `duplicate_integrations` summed from the rows, `passed: controls_ok == 6`, `task_id:
  "r3-controls"`, and an `output` artifact (the JSONL of the control rows, committed into
  the throwaway repository so `record` can digest it). The document is valid input to
  `conformance record --preregistration` against a cell preregistered with `mode:
  "hermetic"` and the R3 metrics (`false_accepts`, `duplicate_integrations`, each with
  threshold 0), so `adjudicate` scores the set. `false_stops` is **not** reported unless
  P13.U20 is frozen first (open question 1).
- **The self-test.** `tests/scenarios/test_r3_controls.py` (beside `test_phase_a.py`, in
  the ordinary pytest discovery) runs the scenario module's control functions against the
  same fixtures and asserts every control's outcome row: the exact refusal/skip rows, the
  per-point crash rows over all six no-server crash points, and the zero
  `false_accepts`/`duplicate_integrations` counts, plus the observation document's shape
  (the `conformance record` + `adjudicate` round-trip on a real preregistration against
  `<workdir>/repo`, exit 0 with both gates met).
- **File budget.** The unit adds at most three non-test files: the scenario module
  (`tests/scenarios/r3_controls.py`), its fixture contract if the shipped
  `phase_d/queue_contract.json` cannot be reused as-is (it can: its `sha` is rewritten per
  run by the script, never edited), and nothing else. The self-test
  (`tests/scenarios/test_r3_controls.py`) is a test file.
- **No `scripts/lib/` change.** The controls are driven entirely through the public CLI
  (`review check`, `verify`, `guard --mode ci`, `run start/status/resume`) as subprocesses
  with a clean environment (the `conftest`/`p0_helpers` isolation shape: disposable `HOME`,
  `GIT_CONFIG_NOSYSTEM=1`, no ambient `GIT_*`/`CLAUDE_*`/`LCB_*` except the crash hook the
  crash control deliberately sets). `scripts/lib/conformance.py`, `guard.py`, `findings.py`
  and `run.py` are not touched.

**Compatibility.** Byte-identical: every shipped behaviour (the unit adds files under
`tests/scenarios/` and changes no script, schema or spec); every existing scenario test
(the new module imports `conftest`/`phase_a`/`phase_d` read-only, exactly as
`test_review_check.py` does). Intended additions, measured on `f305711` and planted in the
acceptance file: the scenario module exists, runs offline, and its observation round-trips
through `conformance record` + `adjudicate` — today the module does not exist (the RED
evidence is the module-level import failure). The crash control reuses the frozen
`LCB_CRASH_AT` hook (`git_ops.crash_point`, P3.U2's contract) unchanged. Amends no frozen
spec sentence; the freeze only adds the new spec file.

**May touch.** `tests/scenarios/r3_controls.py` (new, the scenario module),
`tests/scenarios/test_r3_controls.py` (new, the self-test), `tests/scenarios/README.md`
(one paragraph describing the run), `docs/FOLLOWUPS.md` (the freeze appends the unit's
line), `docs/PROGRESS.md`. Not touched: `scripts/**` (the whole tree),
`tests/scenarios/phase_a/**`, `tests/scenarios/phase_d/**`, `tests/acceptance/**`,
`schemas/**`, `docs/specs/*` (the freeze script only adds the new file).

**Acceptance.** `tests/acceptance/phase13/test_u21_r3_hermetic_controls.py` (10 tests).

Full detail: `docs/drafts/phase13-u21/unit-u21.md`.
