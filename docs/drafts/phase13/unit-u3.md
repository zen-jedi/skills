# P13.U3 — F11 directional scoped R1–R4 conformance gates and small-sample uncertainty

Status: **draft (pending owner freeze)**. Target spec section: `docs/specs/phase-13.md` (`### P13.U3 — scoped R1–R4 conformance gates`).

## Mini-ADR (Option selection before any code change)

| Criterion | **Option A (Selected): `P13.U3` Directional Scoped R1–R4 Conformance Gates** | **Option B: Tech-debt bundle (`FOLLOWUPS.md` open items)** | **Option C: Repeated conformance re-measurement only** |
|---|---|---|---|
| **Extensibility** | **High.** Closes the exact gap between `tests/scenarios/release_matrix/protocol.json` (`build_per_format`, `false_accepts == 0`, `duplicate_integrations == 0`, latency/tokens) and `scripts/lib/conformance.py`, making F11 adjudicate R1–R4 uniformly across future harnesses, models, and profiles. | **Low.** Patches isolated edge defects (`prove-test` process group, `http-sqlite-v1` `NaN`/`Infinity`, `scope lock-tests` `pytest.ini`, `SUPPORT.md` prose). | **Zero.** Leaves `conformance.py` limited to 3 min-only review metrics (`recall`, `precision`, `control_quality`). |
| **Performance & efficiency impact** | **High.** Adds machine-checked upper-bound gates (`p50_wall_seconds`, `p95_wall_seconds`, `timeout_rate`, `tokens_per_pass`), explicit `direction: "min" \| "max"`, and exact 95% Wilson CIs for small samples. | **Indirect only.** Fixes `prove-test` cleanup / edge robustness without measuring end-to-end latency or token cost. | **None on product.** Currently blocked on host by sandbox proxy `403 Port 8002 not allowed for HTTP`. |
| **Blast radius (`checker_paths`, schemas, doc budget)** | **Zero observer-pin churn.** Touches only `scripts/lib/conformance.py`, `schemas/adjudication.schema.json`, `schemas/conformance_record.schema.json`, `tests/unit/test_conformance.py`, `README.md` — none in `scripts/lib/project_cli.py::checker_paths`. Keeps `scripts/lib/README.md` at `8,263 / 8,265` words. | **High pin churn.** Touching `profiles/http-sqlite-v1/driver.py` invalidates `observer-pins.http-sqlite-v1.json`; touching `guard.py`/`scope_rules.py` risks the `8,265`-word ratchet. | **Zero code churn**, but cannot score R2/R3/R4 thresholds without external glue. |
| **Reversibility** | **1-commit `git revert`.** Additive schemas (`v1.0` compatible); existing `registration_digest` values stay byte-identical. | Multi-file revert across unrelated subsystems (`prove_test.py`, `driver.py`, `guard.py`, docs). | N/A (external evidence files only). |

**Falsification / Kill Criterion:** Cancel or revert `P13.U3` if any of the following holds:
1. Any existing frozen Phase 12 or Phase 13 conformance test or legacy `registration_digest` changes behavior or bytes on existing inputs.
2. Any file in `scripts/lib/project_cli.py::checker_paths` or `scripts/lib/README.md` requires modification.
3. A `protocol.json`-equivalent combined review + build cell (`recall`, `precision`, `pass_rate`, `false_accepts == 0`, `duplicate_integrations == 0`, `p95_wall_seconds`, `tokens_per_pass`) cannot be preregistered, recorded, and adjudicated end-to-end using only `lcb conformance`.

---

## Contract

### 1. Backward compatibility (non-negotiable)
- All existing Phase 12/13 observations, `registration_digest` digests, and `adjudicate` outputs when `direction` is omitted and only `recall` / `precision` / `control_quality` are preregistered stay **byte-identical** (`schemas/conformance_record.schema.json` and `schemas/adjudication.schema.json` keep `schema_version: "1.0"`).

### 2. Directional metric thresholds (`schemas/adjudication.schema.json` + `scripts/lib/conformance.py`)
- `metrics.<name>.threshold`: finite number `>= 0` (booleans, strings, `NaN`, `Inf`, and `< 0` are refused exit `2` `invalid_preregistration`).
  - **Rate metrics** (`recall`, `precision`, `control_quality`, `pass_rate`, `first_attempt_rate`, `timeout_rate`) must satisfy `0 <= threshold <= 1` (`> 1` is refused exit `2` `invalid_preregistration`).
  - **Count / latency / efficiency metrics** (`false_accepts`, `duplicate_integrations`, `p50_wall_seconds`, `p95_wall_seconds`, `tokens_per_pass`) allow any finite `threshold >= 0` (`adjudication.schema.json` drops the global `maximum: 1` on `threshold` and enforces rate `<= 1` cleanly in `conformance.py`).
- `metrics.<name>.direction` (optional string, enum `["min", "max"]`; any non-string or value outside `{"min", "max"}` is refused exit `2` `invalid_preregistration`):
  - **Default when omitted:** `"min"` for `recall`, `precision`, `control_quality`, `pass_rate`, `first_attempt_rate`; `"max"` for `false_accepts`, `duplicate_integrations`, `timeout_rate`, `p50_wall_seconds`, `p95_wall_seconds`, `tokens_per_pass`.
  - **Canonical binding stability:** Do **not** inject `"direction"` into the canonical preregistration dictionary (`_binding`) when `"direction"` was omitted in `--cells`, so all existing `P13.U1`/`P13.U2` `registration_digest` values remain byte-identical. When `"direction"` **is** explicitly provided, keep `"direction"` in the canonical binding (so explicit `"min"` vs `"max"` yields distinct `registration_digest`s).
  - **Evaluation:** `"min"` passes iff `value >= threshold`; `"max"` passes iff `value <= threshold`.
  - **Gate payload shape (`cell["gates"][name]`):** Keep exact `{"value", "threshold", "met"}` when `"direction"` was omitted AND the effective direction is `"min"` (preserving all existing assertions such as `tests/unit/test_conformance.py:848`); include `"direction": effective_direction` whenever the effective direction is `"max"` OR `"direction"` was explicitly supplied in the preregistration.

### 3. Optional per-attempt observation fields (`schemas/conformance_record.schema.json` + `_validate_attempt` + `_handle_record`)
Each attempt object may carry the following additive optional properties (strictly validated in `_validate_attempt` and copied verbatim into the recorded row when present in `_handle_record`):
- `passed`: boolean (`bool` only — never `int` such as `0`/`1`, else exit `2` `invalid_counts`).
- `timed_out`: boolean (`bool` only — never `int`, else exit `2` `invalid_counts`). **Contradiction refusal:** `passed is True and timed_out is True` in one attempt is refused exit `2` `invalid_counts`.
- `false_accepts`: integer `>= 0` (no `bool`, `float`, or `< 0` → exit `2` `invalid_counts`).
- `duplicate_integrations`: integer `>= 0` (no `bool`, `float`, or `< 0` → exit `2` `invalid_counts`).
- `wall_seconds`: finite number `>= 0` (no `bool`, `NaN`, `Inf`, or `< 0` → exit `2` `invalid_counts`).
- `tokens`: integer `>= 0` (no `bool`, `float`, or `< 0` → exit `2` `invalid_counts`).
- `task_id`: non-empty string (`isinstance(v, str) and bool(v.strip())`, else exit `2` `invalid_counts`). Groups attempts by task for `first_attempt_rate`.

### 4. Supported metrics (`SUPPORTED_METRICS`, 11 total) and adjudication rules
- Existing metrics (`recall`, `precision`, `control_quality`) remain unchanged.
  - **Build-only `zero_denominator` scoping:** Raise exit `2` `zero_denominator` when `sum(seeded) == 0` **only if** `"recall" in binding["metrics"]` (or when no non-review metrics are preregistered); when `sum(seeded) == 0` and `"recall"` is **not** preregistered (with at least one R2/R3/R4 metric preregistered), omit `"recall"` from `scores` and allow R2/R3/R4 adjudication to proceed cleanly with `numerator: 0, denominator: 0`.
- `pass_rate` (`min`, `[0, 1]`): defined iff **every** attempt supplies `passed` (bool); `value = sum(1 for a in attempts if a["passed"]) / len(attempts)`. If omitted on any attempt, fail closed with `metric_not_measured:pass_rate` (`gates["pass_rate"] = {"value": None, "threshold": ..., "met": None[, "direction": ...]}`, `gate_verdict: False`), never dropping attempts from the denominator.
- `first_attempt_rate` (`min`, `[0, 1]`):
  - If any attempt supplies `task_id`, then **every** attempt must supply `task_id` (else `metric_not_measured:first_attempt_rate`); group attempts by `task_id` and select the attempt with the minimum `attempt` integer per `task_id`.
  - Otherwise (no attempt supplies `task_id`), select the single attempt with the minimum `attempt` integer across the cell.
  - Defined iff every selected first attempt supplies `passed`; `value = sum(1 for a in firsts if a["passed"]) / len(firsts)`. Otherwise `metric_not_measured:first_attempt_rate`.
- `false_accepts` (`max`, `>= 0`): defined iff **every** attempt supplies `false_accepts`; `value = sum(a["false_accepts"] for a in attempts)`. Explicit `0` stays `0`, never `None`.
- `duplicate_integrations` (`max`, `>= 0`): defined iff **every** attempt supplies `duplicate_integrations`; `value = sum(a["duplicate_integrations"] for a in attempts)`. Explicit `0` stays `0`, never `None`.
- `timeout_rate` (`max`, `[0, 1]`): defined iff **every** attempt supplies `timed_out`; `value = sum(1 for a in attempts if a["timed_out"]) / len(attempts)`.
- `p50_wall_seconds` (`max`, `>= 0`): defined iff **every** attempt supplies `wall_seconds`; exact nearest-rank 50th percentile on sorted values: `vals[math.ceil(0.50 * len(vals)) - 1]`.
- `p95_wall_seconds` (`max`, `>= 0`): defined iff **every** attempt supplies `wall_seconds`; exact nearest-rank 95th percentile on sorted values: `vals[math.ceil(0.95 * len(vals)) - 1]`.
- `tokens_per_pass` (`max`, `>= 0`): defined iff **every** attempt supplies both `tokens` and `passed` **and** `passed_count >= 1`; `value = sum(a["tokens"] for a in attempts) / passed_count` (failed and timed-out attempts stay in the token numerator). When `passed_count == 0`, never divide by zero and never report `0`: emit `metric_not_measured:tokens_per_pass` (`value: None, met: None, direction: "max"`, `gate_verdict: False`, exit `4`).

### 5. Small-sample 95% Wilson uncertainty (`cell["uncertainty"]` on measured cells)
- Every measured cell (`measured: True`) emits an additive `uncertainty` mapping for each defined rate metric among:
  - `recall` (`k = numerator`, `n = denominator`),
  - `precision` (`k = precision_num`, `n = precision_den`),
  - `pass_rate` (`k = passed_count`, `n = len(attempts)`),
  - `timeout_rate` (`k = timeout_count`, `n = len(attempts)`).
- Formula (95% Wilson score interval, `z = 1.959963984540054`):
  - `p = k / n`, `z2 = z * z`, `denom = 1 + z2 / n`, `center = (p + z2 / (2 * n)) / denom`, `half = (z * math.sqrt((p * (1 - p) + z2 / (4 * n)) / n)) / denom`.
  - Entry: `{"low": max(0.0, round(center - half, 6)), "high": min(1.0, round(center + half, 6)), "n": n}`.

---

## May touch (for implementers once frozen)

- `scripts/lib/conformance.py`
- `schemas/adjudication.schema.json`
- `schemas/conformance_record.schema.json`
- `tests/unit/test_conformance.py`
- `README.md` (if subcommand docs/counts are updated; `SUPPORT.md` and `scripts/lib/README.md` are **not** touched)
- `docs/PROGRESS.md` (tick `P13.U3` only in the completing commit)

Explicitly out of scope (must stay untouched): `scripts/lcb.py`, `scripts/lib/project_cli.py`, all `checker_paths` modules/profiles, `scripts/lib/README.md`, `SUPPORT.md`, and all frozen paths.

## Acceptance

- `docs/drafts/phase13/acceptance/test_u3_scoped_gates.py` (moves to `tests/acceptance/phase13/test_u3_scoped_gates.py` on freeze), 14 behavioral subprocess items.

## Mutants (to kill during implementation verification)

| ID | Mutation in `conformance.py` / schemas | Expected test killing it |
|---|---|---|
| `U3-M1` | Evaluate `direction == "max"` with `>=` instead of `<=` | `test_max_direction_gates_enforce_upper_bounds_for_r3_and_r4` |
| `U3-M2` | Accept `threshold > 1` for rate metric (`pass_rate` / `timeout_rate`) | `test_preregister_rejects_invalid_directions_and_out_of_range_thresholds` |
| `U3-M3` | Raise `zero_denominator` for build-only cell (`seeded == 0`, no `recall` gate) | `test_r2_build_only_cell_adjudicates_without_seeded_defects` |
| `U3-M4` | Omit attempts missing `passed` from `pass_rate` denominator instead of failing closed | `test_partial_attempt_metrics_fail_closed_without_shrinking_denominator` |
| `U3-M5` | Allow `passed: true` and `timed_out: true` on one attempt | `test_record_rejects_contradictory_and_non_integer_r2_r4_fields` |
| `U3-M6` | Sum tokens only from passing attempts in `tokens_per_pass` | `test_r4_latency_percentiles_and_tokens_per_pass_include_failed_attempts` |
| `U3-M7` | Return `0` or raise `ZeroDivisionError` in `tokens_per_pass` when `passed_count == 0` | `test_tokens_per_pass_with_zero_passes_reports_metric_not_measured` |
| `U3-M8` | Inject default `"direction"` into canonical digest when omitted | `test_legacy_preregistration_digest_and_gate_shape_stay_byte_compatible` |

## Evidence (pre-freeze RED baseline on `origin/main` `3bafd468`)

- **Python 3.14.4 (`.venv/bin/python3`):** `docs/drafts/phase13/acceptance/test_u3_scoped_gates.py` — **14 collected, 2 passed** (`test_legacy_preregistration_digest_and_gate_shape_stay_byte_compatible`, `test_self_collects_exact_count`), **12 failed** (`2.46 s` pytest, `2.693 s` cgroup wall, `44,536 KiB` RSS).
- **Python 3.11.14 (`uv` scratch venv + `requirements-dev.txt`):** `docs/drafts/phase13/acceptance/test_u3_scoped_gates.py` — **14 collected, 2 passed, 12 failed** (`4.66 s` pytest, `4.869 s` cgroup wall, `37,256 KiB` RSS).
- **Lint:** `.venv/bin/ruff check scripts tests docs/drafts/phase13/acceptance/test_u3_scoped_gates.py` exited `0`.
- **Freeze & CI parity:** `docs/drafts/phase13/freeze-p13-u3.sh` inserts `### P13.U3` into `docs/specs/phase-13.md` (blob-pinned to `f3761c670e0960e95d6c9598a557426bce2416b8`), moves the acceptance file via `git mv`, and appends the unticked line to `docs/PROGRESS.md`.
