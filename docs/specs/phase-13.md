# Phase 13 — F11 independent repeated qualification: `conformance preregister` and `conformance adjudicate`

Status: **frozen**. Source: `docs/drafts/phase-12-13.md` (Round 1 draft, not
frozen) and `docs/specs/phase-12.md` (the `record`/`show` contract and the
`live | hermetic | unavailable` enum this phase builds on). Preregistration
and adjudication belong to F11 alone; no other vector owns them. There is no
Phase 14 and no roadmap-threshold adoption here — each roadmap number becomes
a preregistered, scoped gate or is not used.

## Exit

Phase 13 delivers the second half of the F11 conformance family:

- `conformance preregister --cells FILE --output FILE` binds immutable cell
  definitions, held-out corpus hashes, expected attempt counts and
  prespecified metric thresholds into one **portable, stable registration
  digest**, written once to the explicitly named output path;
- `conformance record --observation FILE --preregistration FILE --output FILE`
  (the Phase 12 command, one new flag) produces a **qualified** row bound to
  that digest;
- `conformance adjudicate --preregistration FILE --records FILE... --output FILE`
  scores the recorded rows against the preregistration with an explicit
  per-cell numerator, denominator, variation and failure list, refusing
  incomplete, reused, drifted or missing evidence.

## Shared contracts

| Invocation | Success | Refusals and evidence |
|---|---|---|
| `conformance preregister --cells FILE --output FILE` | Exit `0` writing `schema_version`, `registration_digest` and the bound `cells` to the explicitly named `--output`. Each cell carries the cell identity (`host`/`backend`/`profile` from the shipped inventories), the **explicit measurement `mode` (`live` or `hermetic`)**, `host_version`, `backend_version`, `profile_version`, `model`, `model_version`, `limits`, the **actual commit sha and tree object** of `HEAD`, the corpus entries (`path` + sha256 of the actual bytes), `expected_attempts >= 1` and `metrics` with finite numeric thresholds. The digest is a pure function of that bound content, **sorted by cell id and by corpus path**: cell order, corpus order and recording date never change it, so the same preregistration is byte-portable across hosts. Re-writing identical content is idempotent. | Exit `2` `invalid_preregistration` for a missing identity field, an empty corpus, a missing/unsafe/irregular corpus file, `expected_attempts < 1`, a missing or non-finite threshold, a cell preregistered twice, or a non-strict-JSON document. Exit `3` `immutable_evidence` when the output path already holds different bytes. Exit `2` `invalid_output_path` inside the source tree. Exit `3` `identity_mismatch` when `HEAD` cannot be resolved. |
| `conformance record ... --preregistration FILE` | Exit `0` with a qualified row: `qualified: true`, the `registration_digest`, re-hashed `corpus_digests` of the actual supplied bytes, a `mode` that is `live` or `hermetic`, and an `output` + `output_digest` on **every** counted attempt. | Exit `3` `identity_mismatch` when the cell is not covered, the row is recorded at a different commit/tree than the preregistered one, a corpus file's bytes changed, or the row's measured state is the **other** mode than the preregistered one. An `unavailable` row (non-empty `reason`, **zero attempts**, no counts) records as the unmeasured bound state. Exit `2` `invalid_counts` when a counted attempt names no output artifact or an `unavailable` row carries attempts. Exit `3` `preregistration_digest_mismatch` when the preregistration file's stored digest does not match its own content (tampering). |
| `conformance adjudicate --preregistration FILE --records FILE... --output FILE` | Exit `0` (and a report at the explicitly named `--output`) with, **per cell**: `attempts`, `expected_attempts`, `numerator`, `denominator`, `scores`, `variation` (`per_attempt_recall` and `recall_spread`), `gates` (`value`, `threshold`, `met` per preregistered metric) and `failures[]`. The denominator is all seeded rows — invalid workflow rows count in it and never shrink it. A cell's verdict is independent of every other cell's. | Exit `4` `threshold_not_met` when every covered cell has complete measured evidence and at least one preregistered gate fails. Exit `3` (`insufficient_attempts`, `missing_run_inference`, `cross_cell_reuse`, `identity_drift`) whenever any covered cell lacks complete measured evidence — **incomplete evidence takes precedence over a measured failure** — and the report is still emitted. Either way the command prints **one machine-readable JSON result**: per cell `gate_verdict` is `true` (measured, thresholds met), `false` (measured, below a preregistered threshold) or `null` (unmet evidence: no recorded run, or only `unavailable` records), so a run mixing measured and `unavailable` cells retains every cell's own outcome. Exit `3` `insufficient_attempts` when the recorded attempt numbers are not exactly `1..expected_attempts` (a missing attempt is never silently rescaled; `details.missing` names it). Exit `3` `cross_cell_reuse` when attempt numbers repeat across records of one cell or the same output bytes are counted twice (across cells or attempts). Exit `3` `missing_run_inference` when a covered cell has no recorded run — a verdict is never inferred from an absent run. Exit `3` `identity_drift` when a record's model/corpus/commit/registration identity differs from the preregistered one, a record is unqualified, or a record names a cell the preregistration does not cover. Exit `3` `preregistration_digest_mismatch` for a tampered preregistration. Exit `2` `zero_denominator` when every attempt seeds zero rows. |

**Missing evidence cannot qualify.** An unbound observation (`qualified:
false`), an `unavailable` row, or a cell with no row at all never yields a
gate verdict; where the refusal codes above do not already stop the run, the
cell reports only its partial counts, its failure reasons and
`gate_verdict: null` — never a success and never a synthesized number.

**Small samples carry bounded conclusions.** A cell with fewer recorded
attempts than preregistered is refused outright (`insufficient_attempts`);
nothing is extrapolated across hosts, models, corpora or revisions.

## Units

### P13.U1 — preregistration

**Contract.** The `preregister` row of the table above, the schema
`schemas/adjudication.schema.json`, and the `--preregistration` flag on
`record`. One schema, one command; the digest is order- and date-independent
by construction.

**May touch.** `scripts/lib/conformance.py`, `schemas/adjudication.schema.json`,
`README.md`/`SUPPORT.md` rows, new unit tests, this spec.

**Acceptance.** `tests/acceptance/phase13/test_u1_preregister_and_adjudicate.py`
(behavioral: the normal CLI as a subprocess on benign synthetic fixtures — a
tiny committed corpus and per-attempt output files; no network).

### P13.U2 — adjudication and scoped gates

**Contract.** The `adjudicate` row of the table above, with the four F11
refusal codes (`insufficient_attempts`, `cross_cell_reuse`,
`missing_run_inference`, `identity_drift`), `preregistration_digest_mismatch`
and exit `4` `threshold_not_met`, all per cell.

**May touch.** The same files as P13.U1.

**Acceptance.** The same file as P13.U1 (the two commands are tested as one
workflow: preregister → record → adjudicate).

### P13.U3 — scoped R1–R4 conformance gates

**Contract.** Extends `conformance preregister`, `conformance record` and
`conformance adjudicate` additively (`schema_version` stays `"1.0"`) so F11
adjudicates directional R1–R4 scoped gates cleanly with zero observer-pin churn
and zero changes to legacy `registration_digest` values or `gates` payloads:

- **Directional metrics.** `metrics.<name>` accepts optional `direction`
  (`"min" | "max"`; default `"min"` for `recall`, `precision`,
  `control_quality`, `pass_rate`, `first_attempt_rate`, and `"max"` for
  `false_accepts`, `duplicate_integrations`, `timeout_rate`,
  `p50_wall_seconds`, `p95_wall_seconds`, `tokens_per_pass`). Omit
  `"direction"` from the canonical digest when omitted by caller; include it
  when explicitly given. Rate thresholds stay in `[0, 1]`; count/latency/token
  thresholds allow any finite number `>= 0`. `"min"` passes on `>= threshold`,
  `"max"` passes on `<= threshold`. Legacy omitted-min gates keep exact
  `{"value", "threshold", "met"}` shape; max or explicit-direction gates include
  `"direction"`.
- **Additive R2–R4 attempt fields (`record`).** Optional `passed` (bool),
  `timed_out` (bool; `passed and timed_out` is refused exit `2` `invalid_counts`),
  `false_accepts` (int `>= 0`), `duplicate_integrations` (int `>= 0`),
  `wall_seconds` (finite number `>= 0`), `tokens` (int `>= 0`), `task_id`
  (non-empty str).
- **R2–R4 scoring & uncertainty (`adjudicate`).** `SUPPORTED_METRICS` includes
  `pass_rate`, `first_attempt_rate` (earliest `attempt` per `task_id` or
  globally), `false_accepts`, `duplicate_integrations`, `timeout_rate`,
  `p50_wall_seconds`, `p95_wall_seconds` (exact nearest-rank percentile), and
  `tokens_per_pass` (total tokens across all attempts divided by passing count;
  zero passes fails closed with `metric_not_measured:tokens_per_pass`). Any
  omitted attempt field on a preregistered R2–R4 metric reports
  `metric_not_measured:<name>` without shrinking the denominator. Build-only
  cells (`seeded == 0` without `recall` preregistered) adjudicate without
  `zero_denominator` (while `recall` on `seeded == 0` keeps `zero_denominator`).
  Measured cells include `uncertainty` with exact 95% Wilson intervals
  (`{"low", "high", "n"}`) for defined rate metrics (`recall`, `precision`,
  `pass_rate`, `timeout_rate`). See `docs/drafts/phase13/unit-u3.md` for full
  boundary details.

**May touch.** `scripts/lib/conformance.py`, `schemas/adjudication.schema.json`,
`schemas/conformance_record.schema.json`, `tests/unit/test_conformance.py`,
`README.md`, `docs/PROGRESS.md`. Never touch `scripts/lcb.py`,
`scripts/lib/project_cli.py`, any `checker_paths` file, `scripts/lib/README.md`,
or `SUPPORT.md`.

**Acceptance.** `tests/acceptance/phase13/test_u3_scoped_gates.py` (14
behavioral CLI subprocess cases; no network, no model calls).

## Explicitly not delivered by the first release

The same limits as Phase 12 apply, sharpened for this phase:

- **Chronology is not automatically proven.** `preregistered_after_runs`
  style enforcement from local timestamps is deliberately absent: a local file
  cannot prove it was written first. The contract instead makes the
  registration digest a pure function of bound content, so an **external
  pre-run publication** — the operator publishing `registration_digest`
  out-of-band (signed tag, external registry) before any run and attesting
  that publication identity — is what turns "preregistered" into a dated fact.
  The repository documents this; it does not perform it.
- **Independent executions are not automatically proven.** Adjudication
  refuses repeated attempt numbers and reused output bytes, which is the
  in-repository part of independence; proving the runs were genuinely
  distinct executions needs the operator's external execution identity
  (per-execution host attestation or signed receipts), documented as an
  external prerequisite.
- **Host portability and model-derived observations** are not claimed: a gate
  verdict binds exactly the preregistered host/backend/profile/model/limits
  and commit, and the counts' provenance is the operator's attestation.
- **No remaining conformance cells** are delivered by adjudication; the first
  release provides the mechanism, not the measurements.

## Pending

The historical H measurement stays evidence at its measured revisions only;
Phase 13 re-measures under preregistration rather than reusing its numbers.
The remaining Phase 12/13 work — and only that work — stays pending in
`docs/drafts/phase-12-13.md` (the F4 hook-bypass option and key spellings are closed
in `scripts/lib/shell_guard.py` per the phase-12 crosswalk row, not pending);
the effective cumulative status of every accepted F1–F12 vector, frozen unit,
implementation and evidence boundary is the single authoritative crosswalk at
the end of `docs/specs/phase-12.md` (each row scopes its evidence exactly as
far as it exists, including the live-measured CI cells). The proposed R1–R4
roadmap thresholds stay proposals: each becomes a preregistered, scoped,
small-sample gate or is not adopted; no global criterion is claimed by this
phase.
