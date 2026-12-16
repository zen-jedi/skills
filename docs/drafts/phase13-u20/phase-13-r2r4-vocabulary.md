# Phase 13 R2-R4 conformance vocabulary — assisted runs, false stops, human requests, reviewer cost

Status: **draft** (2026-12-16), waiting for the owner's review and freeze. One debt unit,
`P13.U20`. It is numbered in Phase 13 because the Stop hook and CI run only `P<n>.U<k>`
units; it extends the F11 conformance family that `docs/specs/phase-13.md` froze. The rules
of `CLAUDE.md` apply unchanged: one unit per session; the unit is done when its acceptance
file passes and the Stop hook is clean; then one commit `feat(p13.u20): ...` that ticks its
line in `docs/PROGRESS.md` under
`## Phase 13 R2-R4 conformance vocabulary (docs/specs/phase-13-r2r4-vocabulary.md)`.

The section below is normative. The full draft (problem with measurements, RED evidence,
known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u20/unit-u20.md`. The draft is background, not frozen: where the draft
and this file differ, this file decides, and the implementing session never edits the draft.

## Units

### P13.U20 — R2-R4 conformance vocabulary: assisted attempts, false stops, human requests and reviewer cost as first-class record fields and metrics

**Closes.** The roadmap's R3/R4 threshold rows (`docs/autonomy-roadmap.ru.md`,
«Как проверить, что автономность достигнута»): R3 requires counting "ложные остановки"
(false stops) and "незапланированные обращения к человеку" (unplanned human requests), and
R4 requires publishing "долю задач с успехом во всех повторах" (the all-repeats success
rate) and measuring "Отдельно ... время/расход на проверяющего" (reviewer time and cost
separately). None of the four is expressible in the frozen conformance vocabulary: an
operator-hinted attempt is indistinguishable from an unassisted one, a false stop and a
human request have no field, and the reviewer's tokens and wall time are folded into the
attempt's totals. The gap is recorded by the drafts' own `docs/FOLLOWUPS.md` line (2026-12-16); the freeze
appends nothing there.

**Contract.**

- **Additive attempt fields (`record`).** `ATTEMPT_METRIC_FIELDS`
  (`scripts/lib/conformance.py:70`) grows, in order, `"assisted"` (bool), `"false_stops"`
  (int `>= 0`), `"human_requests"` (int `>= 0`), `"reviewer_tokens"` (int `>= 0`) and
  `"reviewer_wall_seconds"` (finite number `>= 0`). Each is optional, strictly typed
  (`invalid_counts` on a mistyped value, exactly as `passed`/`tokens` are today), copied
  verbatim into the recorded row by the existing `ATTEMPT_METRIC_FIELDS` loop, and absent
  from every old row. `assisted: true` never flips `passed`: an assisted attempt that
  passed still counts as passed (the roadmap counts "прогон с подсказкой оператора
  учитывается отдельно" — separately, not as a failure); the R2 gate that must exclude it
  is the metric below. `schemas/conformance_record.schema.json` adds the five properties
  to `attempts.items.properties` (typed as above); `schema_version` stays `"1.0"` and
  `additionalProperties: false` keeps refusing anything else.
- **Assisted attempts leave `pass_rate` and `first_attempt_rate` alone; the new
  `all_repeats_rate` excludes them.** `pass_rate` and `first_attempt_rate` keep their
  frozen definitions over **all** attempts (an assisted pass is a pass — the operator hint
  is recorded, not punished; the frozen P13.U3 sentence "assisted" does not appear in is
  unchanged). The new rate metric `all_repeats_rate` is the share of `task_id`s (or of
  the single global stream, exactly as `_firsts` groups) whose **every** attempt is
  `passed: true` **and** `assisted` is not `true` on any of them: the roadmap's "доля задач
  с успехом во всех повторах" for unassisted runs. A `task_id` group with any attempt
  missing `passed`, or (when any attempt in the cell carries `assisted`) any attempt
  missing `assisted`, makes the metric `metric_not_measured` — the same fail-closed
  partial-data rule every R2-R4 metric follows (`_defined`).
- **New count metrics.** `false_stops` and `human_requests` sum their attempt fields over
  the cell (exactly as `false_accepts` and `duplicate_integrations` do: `max`-direction
  counts, `metric_not_measured` when any attempt omits the field). `reviewer_tokens_per_pass`
  divides the summed `reviewer_tokens` by the passing count (`passed: true`, assisted or
  not) — the same denominator rule as `tokens_per_pass`, zero passes fails closed with
  `metric_not_measured:reviewer_tokens_per_pass`, and `reviewer_wall_seconds` is **not**
  a gate metric (it is a recorded field the operator reads; open question 3 asks whether
  to add `p50_reviewer_wall_seconds` later).
- **New `SUPPORTED_METRICS`, `DEFAULT_DIRECTIONS`, `RATE_METRICS` entries.**
  `all_repeats_rate` (direction `min`, rate, Wilson interval), `false_stops` (`max`),
  `human_requests` (`max`), `reviewer_tokens_per_pass` (`max`). `R2R4_METRICS` grows by
  the four names so the build-only-cell rule (`seeded == 0` without `recall`) covers them.
  The registration digest changes **only** for preregistrations that name a new metric
  (the digest is a pure function of the bound content; a preregistration naming only the
  frozen metrics keeps its exact digest — pinned by the acceptance file).
- **Old rows and old preregistrations stay valid.** A record with no new field, adjudicated
  against a preregistration with no new metric, produces byte-identical adjudication
  output (pinned by the acceptance file with a P13.U3-shaped record). A new field on an
  attempt of a cell whose preregistration names no new metric is recorded (the field is
  honest data) and simply never scored.
- **Line budget.** `scripts/lib/conformance.py` is 1034 lines at `f305711`; no frozen
  acceptance pins its length (the phase-13 caps pin `pack.py < 1957` and `guard.py <=
  2433`). The implementing session keeps the file flat and single-module as
  `scripts/lcb.py`'s AST discovery requires.

**Compatibility.** Byte-identical: every preregistration, record and adjudication that
names none of the new metrics (the digest, the recorded rows, the scores, the gates, the
Wilson intervals and the exit codes are pure functions of unchanged inputs — pinned);
every refusal (a mistyped new field is refused as `invalid_counts` exactly as a mistyped
`tokens` is). Intended additions, measured on `f305711` and planted in the acceptance
file: a record carrying the new fields records them; a preregistration naming a new metric
gates on it; `assisted` attempts leave `pass_rate` and are reported as `assisted_rate`.
Amends four frozen sentences in `docs/specs/phase-13.md` P13.U3, each via the freeze
script's old-text-occurs-exactly-once replacement: the "Additive R2-R4 attempt fields"
list grows by the five names; the `SUPPORTED_METRICS` sentence gains the five metric
names; the directional-metrics sentence's default-direction lists gain `assisted_rate`
(max) and `all_repeats_rate` (min); and the Wilson-interval sentence's rate-metric list
gains `assisted_rate` and `all_repeats_rate`. The digest rule, the refusal codes and the
build-only-cell rule are untouched (the new metrics join `R2R4_METRICS`, which those rules
already parameterize).

**May touch.** `scripts/lib/conformance.py` (`ATTEMPT_METRIC_FIELDS`,
`SUPPORTED_METRICS`, `DEFAULT_DIRECTIONS`, `RATE_METRICS`, `R2R4_METRICS`,
`_validate_attempt`, the scoring block, the uncertainty block),
`schemas/conformance_record.schema.json` (the five attempt properties),
`schemas/adjudication.schema.json` (only if a new metric needs a threshold shape it lacks
— none does; the metrics object is `additionalProperties` with `threshold`/`direction`),
`tests/unit/test_conformance.py` (new cases beside the R2-R4 ones), `README.md` (the
conformance section's metric list only), `docs/FOLLOWUPS.md` (the freeze appends the
unit's line), `docs/PROGRESS.md`. Not touched: `scripts/lcb.py`, `scripts/lib/review.py`
(the registration site), `scripts/lib/release.py`, `tests/scenarios/release_matrix/*`,
the frozen `registration_digest` computation for old-metric preregistrations.

**Acceptance.** `tests/acceptance/phase13/test_u20_r2r4_vocabulary.py` (12 tests).

Full detail: `docs/drafts/phase13-u20/unit-u20.md`.
