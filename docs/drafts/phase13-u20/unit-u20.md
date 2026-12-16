# P13.U20 — R2-R4 conformance vocabulary: assisted attempts, false stops, human requests and reviewer cost

Status: draft for the owner's review and freeze (2026-12-16). Spec section staged as
`docs/drafts/phase13-u20/phase-13-r2r4-vocabulary.md` (becomes `docs/specs/phase-13-r2r4-vocabulary.md`); acceptance
file staged as `docs/drafts/phase13-u20/acceptance/test_u20_r2r4_vocabulary.py` (becomes
`tests/acceptance/phase13/test_u20_r2r4_vocabulary.py`); freeze script
`docs/drafts/phase13-u20/freeze-p13-r2r4-vocabulary.sh`.
Repository line references are to `f305711` (origin/main, the merge of PR #79).

**Closes.** The roadmap's R3/R4 threshold rows (`docs/autonomy-roadmap.ru.md`, «Как проверить, что автономность
достигнута», lines 79-81). R3 ("Достоверность и восстановление") requires "Проверить и разрешённые операции, считать
ложные остановки и незапланированные обращения к человеку" — count false stops and unplanned human requests; R4
("Цена результата") requires "Публиковать ... долю задач с успехом во всех повторах" and "Отдельно измерять
время/расход на проверяющего" — the all-repeats success rate and the reviewer's separate time/cost. The frozen
conformance vocabulary (`docs/specs/phase-13.md` P13.U3) cannot express any of the four: `ATTEMPT_METRIC_FIELDS`
(`scripts/lib/conformance.py:70`) is `("passed", "timed_out", "false_accepts", "duplicate_integrations",
"wall_seconds", "tokens", "task_id")`, so an operator-hinted run is indistinguishable from an unassisted one, a
false stop and a human request have no field, and the reviewer's cost is folded into the attempt's `tokens` and
`wall_seconds`. The release matrix measures reviewer time (`assessment_seconds` → `judge_s` in
`tests/scenarios/release_matrix/report.py:68`) but has no token count and no conformance binding. No
`docs/FOLLOWUPS.md` line exists for this gap yet; the freeze script appends one.

**Dependencies.** After the P13.U3 freeze (already merged: the unit amends P13.U3's frozen section in
`docs/specs/phase-13.md` — the "Additive R2-R4 attempt fields" list and the `SUPPORTED_METRICS` sentence). After
the P13.U4 amendment freeze if that freeze runs first (`docs/drafts/phase13-debt/freeze-p13-u4-amendment.sh` pins
the whole-file blob of `docs/specs/phase-13-debt.md`, a different file, so the two commute; this unit's amendment
targets `docs/specs/phase-13.md`, which no other pending freeze touches). Independent of P13.U13-U16, P13.U19 and
P13.U21 (none touches `scripts/lib/conformance.py` or the two schemas; P13.U21 *consumes* this vocabulary when
frozen — its `false_stops` reporting is open question 1 there).

## Problem (measured on `f305711`)

`scripts/lib/conformance.py` (1034 lines) validates and copies seven optional attempt fields
(`ATTEMPT_METRIC_FIELDS`, line 70) and scores eight R2-R4 metrics (`R2R4_METRICS`, line 75). Measured against the
roadmap's R3/R4 rows:

| Roadmap requirement | Frozen vocabulary | Gap |
|---|---|---|
| R3: count false stops (ложные остановки) | no field, no metric | a run that stopped for nothing the operator can see is recorded as a non-passing attempt or not at all |
| R3: count unplanned human requests (незапланированные обращения) | no field, no metric | the count lives nowhere; `stop_for_human` exits are visible per invocation but never aggregated per cell |
| R4: all-repeats success rate (доля задач с успехом во всех повторах) | `first_attempt_rate` only | a task that passes on attempts 2..5 has no metric; the repeats dimension is dropped |
| R4: reviewer time/cost separately (отдельно время/расход на проверяющего) | `tokens`, `wall_seconds` are attempt totals | the reviewer's share is indistinguishable from the worker's; `report.py`'s `judge_s` exists only in the release matrix, unbound to any preregistration |
| R2: assisted runs counted separately (прогон с подсказкой учитывается отдельно) | no field | an operator-hinted pass and a clean pass score identically in `pass_rate` |

The gap is invisible to every gate: `preregister` refuses only unknown metric *names*
(`_validate_metrics`, line 355, against `SUPPORTED_METRICS`), so an operator who wants to gate on false stops
today cannot even name the gate; `record` never schema-checks the raw observation against the record schema — it
runs the typed `_validate_attempt` checks (which know none of the new names) and copies only
`ATTEMPT_METRIC_FIELDS` into the row (line 520-528), so the five fields are silently dropped and the row passes
its own schema check (exit 0, fields absent).

## Contract

The normative text is the staged spec section (`phase-13-r2r4-vocabulary.md`, P13.U20). In short:

1. **The five fields.** `ATTEMPT_METRIC_FIELDS` grows to `("passed", "timed_out", "false_accepts",
   "duplicate_integrations", "wall_seconds", "tokens", "task_id", "assisted", "false_stops", "human_requests",
   "reviewer_tokens", "reviewer_wall_seconds")`. `_validate_attempt` (line 206) type-checks each exactly as its
   frozen sibling: `assisted` a boolean (`invalid_counts` otherwise), `false_stops`/`human_requests`/
   `reviewer_tokens` non-negative integers via `_count`, `reviewer_wall_seconds` a finite number `>= 0` (the
   `wall_seconds` rule, line 258-263). `record` never schema-checks the raw observation against the record
   schema — the typed `_validate_attempt` checks and the `ATTEMPT_METRIC_FIELDS` copy loop (line 520-528) are the
   whole path — so both the checks and the loop must learn the five names (a mistyped value is refused
   `invalid_counts` before any copy; a well-typed value is copied verbatim). The schema adds the five properties
   so the written row and `adjudicate`'s reader agree; `schema_version` stays `"1.0"`.
2. **`assisted` never flips `passed`, and leaves `pass_rate`.** The roadmap counts an operator-hinted run
   *separately* («прогон с подсказкой оператора учитывается отдельно»): `assisted: true` with `passed: true` is a
   valid, recorded, passing attempt (the flag marks a dependence, never a failure), but it leaves `pass_rate`'s
   numerator and denominator — the unassisted pass rate is the frozen metric's meaning, and a hinted pass must not
   inflate it. The exclusion is additive: old rows carry no `assisted`, so every attempt counts as unassisted and
   every old-shape record keeps its exact frozen `pass_rate` (pinned). The assisted share itself is reported
   separately by the new `assisted_rate` (attempts with `assisted: true` over all attempts, direction `max`,
   Wilson interval, the `_defined` partial-data rule). `first_attempt_rate` keeps its frozen definition.
3. **`all_repeats_rate`.** Grouped exactly as `_firsts` groups (line 715: every attempt carries `task_id` or none
   does; the earliest attempt per `task_id`, else the single global stream) — but over *all* attempts of each
   group, not the first: a group counts when every attempt is `passed: true` and no attempt is `assisted: true`
   (the same assisted exclusion `pass_rate` now applies, so the two rates stay comparable).
   The denominator is the group count. Partial data fails closed (`metric_not_measured`) when any attempt misses
   `passed`, or when any attempt in the cell carries `assisted` and any attempt misses it — the `_defined` rule.
   Direction `min`, rate (Wilson interval, added to the uncertainty block beside `pass_rate`).
4. **The count metrics.** `false_stops` and `human_requests` sum their fields (the `false_accepts` pattern, line
   913-916: `_defined` then `sum`); direction `max`. `reviewer_tokens_per_pass` sums `reviewer_tokens` and divides
   by the passing count — the `tokens_per_pass` pattern (line 922-930), zero passes fails closed, direction `max`.
   `reviewer_wall_seconds` is a recorded field only, not a gate metric (open question 3).
5. **The registries.** `SUPPORTED_METRICS` (line 53) gains `assisted_rate`, `all_repeats_rate`, `false_stops`,
   `human_requests`, `reviewer_tokens_per_pass`; `DEFAULT_DIRECTIONS` (line 59) maps them (`max`, `min`, `max`,
   `max`, `max`); `RATE_METRICS` (line 66) gains `assisted_rate` and `all_repeats_rate`; `R2R4_METRICS` (line 75)
   gains all five (so a build-only cell with `seeded == 0` and no `recall` adjudicates without `zero_denominator`,
   the line 861 rule).
6. **Additivity, pinned.** A P13.U3-shaped record (no new fields) against a P13.U3-shaped preregistration (no new
   metrics) produces a byte-identical adjudication report — the acceptance file pins the full report equality.
   The registration digest changes only when a preregistration names a new metric (the digest is a pure function
   of the bound content, line 649-651); the acceptance file pins that an old-metric preregistration keeps its
   exact digest.

## Compatibility

- **By construction:** every old-metric preregistration's digest; every old record's recorded row; every
  old-shape adjudication's scores, gates, uncertainty and exit codes (pinned); every refusal code and shape
  (a mistyped new field is `invalid_counts` like a mistyped `tokens`).
- **Intended additions:** the five fields record; the four metrics gate; assisted attempts are excluded from
  `all_repeats_rate` and reported through it (the rate drops when a group's attempts are assisted — the
  observable the roadmap wants).
- **Frozen acceptance files:** `tests/acceptance/phase13/test_u3_scoped_gates.py` (14 cases, all old-metric) and
  `tests/acceptance/phase12/test_u2_conformance_record_show.py` (old-shape records) run unchanged — none names a
  new field or metric, so additivity covers them. `tests/acceptance/phase13/test_u1_preregister_and_adjudicate.py`
  likewise.
- **Unit tests whose pinned behaviour changes:** none flips; `tests/unit/test_conformance.py` gains cases beside
  the R2-R4 ones (a listed May touch).
- **Frozen spec sentences amended** (the freeze script applies them, each old text exactly once at `f305711`):
  1. `docs/specs/phase-13.md` P13.U3, the attempt-fields list:
     "- **Additive R2-R4 attempt fields (`record`).** Optional `passed` (bool),
     `timed_out` (bool; `passed and timed_out` is refused exit `2` `invalid_counts`),
     `false_accepts` (int `>= 0`), `duplicate_integrations` (int `>= 0`),
     `wall_seconds` (finite number `>= 0`), `tokens` (int `>= 0`), `task_id`
     (non-empty str)."
     becomes the same list plus ", `assisted` (bool), `false_stops` (int `>= 0`),
     `human_requests` (int `>= 0`), `reviewer_tokens` (int `>= 0`),
     `reviewer_wall_seconds` (finite number `>= 0`) (P13.U20; `assisted` never flips
     `passed` — the assisted share is scored by `all_repeats_rate`)" before the final
     period.
  2. `docs/specs/phase-13.md` P13.U3, the scoring sentence's metric enumeration
     ("`SUPPORTED_METRICS` includes `pass_rate`, `first_attempt_rate` ... and
     `tokens_per_pass`") gains "`assisted_rate` (the assisted share), `all_repeats_rate`
     (the share of task groups whose every attempt passed unassisted), `false_stops`,
     `human_requests` (summed counts) and `reviewer_tokens_per_pass` (P13.U20)" — the
     freeze script states the exact old and new text.
  3. `docs/specs/phase-13.md` P13.U3, the directional-metrics sentence's default-direction
     lists (phase-13.md:79-83): the `min` list gains `all_repeats_rate` and the `max` list
     gains `assisted_rate`, `false_stops`, `human_requests`, `reviewer_tokens_per_pass`.
  4. `docs/specs/phase-13.md` P13.U3, the Wilson-interval sentence's rate-metric list
     (phase-13.md:105-107): gains `assisted_rate` and `all_repeats_rate`.
  No other frozen sentence changes: the digest rule, the refusal codes and the
  build-only-cell rule are untouched (the new metrics join `R2R4_METRICS`, which those rules already parameterize).

## May touch

`scripts/lib/conformance.py` (the five constants, `_validate_attempt`, the scoring and uncertainty blocks; the
file stays flat and single-module), `schemas/conformance_record.schema.json` (the five attempt properties),
`schemas/adjudication.schema.json` (no change expected; only if a review round needs one),
`tests/unit/test_conformance.py` (new cases), `README.md` (the conformance section's metric list only),
`docs/PROGRESS.md` (the drafts' own 2026-12-16 `docs/FOLLOWUPS.md` line already records the gap; the freeze
appends nothing there). Not touched: `scripts/lcb.py`,
`scripts/lib/review.py`, `scripts/lib/release.py`, `tests/scenarios/release_matrix/*`, `docs/specs/phase-13.md`
(amended only by the freeze script).

## Acceptance

`tests/acceptance/phase13/test_u20_r2r4_vocabulary.py`, 12 items, all through the public `lcb.py conformance` CLI
as subprocesses on benign synthetic committed corpora (the `p13_helpers` + `test_u1` fixture shape: a repo with a
two-file corpus and per-attempt output artifacts):

| Test | Kind | Checks |
|---|---|---|
| `test_record_persists_the_five_new_attempt_fields` | RED | a record with all five fields: the recorded row carries them verbatim |
| `test_record_rejects_mistyped_new_fields` | RED | `assisted: "yes"`, `false_stops: -1`, `reviewer_wall_seconds: "x"`: each exit 2 `invalid_counts` |
| `test_pass_rate_excludes_assisted_attempts` | RED | one assisted pass + one unassisted fail: `pass_rate` is 0.0 (the assisted attempt leaves numerator and denominator), not 0.5 |
| `test_assisted_rate_reports_the_assisted_share` | RED | 2 of 3 attempts assisted: `assisted_rate` is 2/3, direction `max` (today `unsupported_metric` at preregister) |
| `test_all_repeats_rate_scores_unassisted_groups` | RED | 2 task groups, one all-pass-unassisted, one with a failed attempt: `all_repeats_rate == 0.5` |
| `test_all_repeats_rate_excludes_assisted_groups` | RED | a group whose every attempt passed but one is assisted: the group does not count (rate 0.0 while `pass_rate` is 1.0) |
| `test_all_repeats_rate_fails_closed_on_partial_assisted_data` | RED | one attempt with `assisted`, one without: `metric_not_measured:all_repeats_rate`, the gate value is `null` |
| `test_false_stops_and_human_requests_sum_over_the_cell` | RED | attempts with `false_stops` 1/0 and `human_requests` 0/1: scores 1 and 1, `max` gates |
| `test_reviewer_tokens_per_pass_uses_the_passing_denominator` | RED | `reviewer_tokens` 100/50 with one pass: 150.0; zero passes: `metric_not_measured` |
| `test_an_old_shape_record_adjudicates_byte_identically` | control | a P13.U3-shaped record + preregistration: the whole cell dict equals today's exactly (every key, `registration_digest` re-derived from the frozen formula), the recorded row's attempt keys are exactly the frozen set, exit 4 `threshold_not_met` |
| `test_an_old_metric_preregistration_keeps_its_digest` | control | a preregistration naming only frozen metrics: its `registration_digest` equals the one computed before this unit (hard-coded expected digest) |
| `test_self_collects_exact_count` | control | the file holds exactly 12 test items |

## Evidence (RED on `f305711`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not
committed), `TMPDIR=/var/tmp/lcb-glm-tmp/d4 HOME=/var/tmp/lcb-glm-tmp/d4 .venv/bin/python3 -m pytest -q -p
no:cacheprovider tests/acceptance/phase13/test_u20_r2r4_vocabulary.py` (CPython 3.14):

- **`9 failed, 3 passed in 33.08s`.** The 9 failures are exactly the planted items, each with today's exact
  observable: `test_record_persists_the_five_new_attempt_fields` fails because the recorded row carries `None`
  where the fields should be — today `record` never schema-checks the raw observation and **silently drops**
  unknown attempt keys (exit 0, the row omits them; the copy loop iterates only the frozen
  `ATTEMPT_METRIC_FIELDS`); `test_record_rejects_mistyped_new_fields` fails because the same mistyped payloads
  record cleanly today (`ok: True`, no `invalid_counts` — there is no type check for a field that does not
  exist); `test_pass_rate_excludes_assisted_attempts` fails with today's `pass_rate` 0.5 where the assisted
  exclusion would give 0.0 (the assisted pass is indistinguishable today); the six remaining metric tests fail
  at preregistration with today's `unsupported_metric` refusal naming the frozen metric list (today
  `preregister` refuses `assisted_rate`/`all_repeats_rate`/`false_stops`/`human_requests`/
  `reviewer_tokens_per_pass` as unknown names, so the gate cannot even be named). The 3 passes are the controls
  (the old-shape adjudication with today's exact `threshold_not_met` exit 4 report and the whole cell dict
  compared, the old-metric digest re-derived from the frozen formula, the self-count).
- The same run under `--junitxml` confirms no error and no other failure kind, and every RED failure's
  whitespace-normalized junit message starts with the exact today-observable the freeze gate's `TODAY` table
  records (verified entry by entry against the run).
- Python 3.11 was not run for this draft (the changes are stdlib JSON arithmetic; the owner's freeze gate runs
  the suite on both).

## Known limits

- **The fields are operator-attested.** `assisted`, `false_stops` and `human_requests` are counts the operator
  records, not values lcb derives: the conformance family's whole evidence boundary (P13.U1's "the counts'
  provenance is the operator's attestation") applies unchanged. A future unit could derive `false_stops` from
  run journals; that is not this one.
- **`reviewer_wall_seconds` is not a gate metric.** It is recorded and summed nowhere: the operator reads it per
  attempt. A percentile gate (`p50_reviewer_wall_seconds`) needs a second scoring block; open question 3.
- **`all_repeats_rate` needs `task_id` grouping to mean anything.** Without `task_id`s it measures the single
  global stream (every attempt passed unassisted) — the same degenerate case `first_attempt_rate` already
  documents; the acceptance file's grouping tests always carry `task_id`s.
- **The release matrix is not rewired.** `tests/scenarios/release_matrix/report.py` keeps its own `judge_s`; a
  later unit may map its rows onto this vocabulary. This unit only makes the vocabulary expressible.

## Owner decisions

1. **`assisted` semantics.** *Recommended (the review round's F7 resolution): attempts with `assisted: true`
   leave `pass_rate`'s numerator and denominator, and the assisted share is reported separately as the rate
   metric `assisted_rate`* (attempts with `assisted: true` over all attempts, direction `max`). The roadmap says
   assisted runs are counted separately ("учитывается отдельно") — a separate rate is the literal reading, and
   the exclusion is additive: old rows carry no `assisted`, so every attempt counts as unassisted and every
   old-shape record keeps its exact frozen `pass_rate` (pinned by the acceptance file's whole-cell control). The
   alternative — keeping `pass_rate` over all attempts and separating only through `all_repeats_rate` — leaves
   the headline pass rate inflated by hinted passes, which is what R2 asks to expose. A count alternative
   (`assisted_attempts`) was rejected: a rate is comparable across cells with different attempt counts, and
   `false_stops`/`human_requests` already cover the raw counts pattern.
2. **The all-repeats denominator.** *Recommended: task groups (the `_firsts` grouping), unassisted only.* The
   alternative — all attempts must pass, assisted or not — would make the metric equal `pass_rate == 1.0` for
   single-attempt cells and hide exactly the assisted share R2 wants separated.
3. **Reviewer wall time.** *Recommended: record `reviewer_wall_seconds`, gate only `reviewer_tokens_per_pass`.*
   The token count is the cost the roadmap's R4 row prices; wall time is host-noisy and the release matrix
   already publishes `judge_s` for the live runs. The alternative — `p50_reviewer_wall_seconds` as a fifth
   metric — is one more scoring block and one more Wilson-less percentile; add it when a preregistration needs it.
4. **Schema version.** *Recommended: stay `"1.0"`.* The five properties are optional additions to an
   `additionalProperties: false` object whose required set is unchanged; old readers ignore unknown-but-now-known
   fields only after upgrading, which is the same position every P13.U3 field was in. The alternative — `"1.1"` —
   would fork the reader for no refusal-behaviour change.
5. **Naming.** *Recommended: `false_stops`/`human_requests` (the roadmap's «ложные остановки»/«обращения к
   человеку»), `all_repeats_rate` (R4's «доля задач с успехом во всех повторах»), `reviewer_tokens_per_pass` (the
   `tokens_per_pass` sibling).* The alternatives (`spurious_stops`, `human_contacts`, `repeat_success_rate`)
   rename roadmap concepts for no gain.
