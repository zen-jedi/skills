# P10.U7 — Epistemic provenance on `review_packet` `extra` findings and release receipts

Round 2 draft for owner review, based on `aa3f783` plus `P10.U3` and `P10.U5`, following Owner Decisions 6, 7b and 7c (`/var/tmp/lcb-phase10-inputs/owner-decisions-phase10-round1.md`) and Claude Round-1 Review Points 2, 3 and 4 (`/var/tmp/lcb-phase10-inputs/claude-review-bed07bf.md`). Read the shared contracts in `docs/drafts/phase-10.md`.

**Dependencies.** `U3` (`scripts/lib/release.py` stacks directly on `U3`'s single-pass `_base(..., checker_digests=digests)`, `_valid_project_base`, and `_project_base_moved`) and `U5` (`project accept --spec --alignment FILE` consumes `scripts/lib/alignment.py:verify_alignment` and `schemas/alignment_review.schema.json`; transitively `U1` via `U5`, so the standalone dependency stack is `U1 + U3 + U5 + U7`).

**May touch.** `scripts/lib/review_packet.py`, `scripts/lib/release.py`, and `schemas/release_receipt.schema.json`. (`scripts/lib/guard.py` remains untouched at `2,433` lines; stdlib-only.)

## Contract

1. **Separate unverified `extra` findings and explicit provenance (`scripts/lib/review_packet.py`, Owner Decision 7b).**
   - Unverified model-authored `extra` items are **never** merged into twice-replayed `findings` across **both** `expand_ballot` (`ballot_version` `1..5`) and legacy blind `expand` (zero version-downgrade bypasses).
   - Both `expand_ballot` and legacy blind `expand` return `{"findings": findings, "unverified_extra": unverified_extra, "gaps": unresolved}`.
   - Every expanded replayed entry in `findings` (`P*`, `R*`, `W*` ballot rows; legacy `options`, `relations`, `working` rows) is copied without mutating the input packet and tagged with `"provenance": "replayed"`.
   - Every entry returned by `extra_findings` into `unverified_extra` is normalized to the five canonical fields (`component`, `line`, `status`, `behavior`, `"provenance": "source_inspected_only"`), preventing any caller/model dict from spoofing `"provenance": "replayed"`.
2. **Additive epistemic provenance on release receipts (`schemas/release_receipt.schema.json` and `scripts/lib/release.py`, Owner Decision 6).**
   - `schemas/release_receipt.schema.json` adds optional top-level `epistemic_level` (`"source_inspected_only" | "mocked_unit" | "clean_room_replayed" | "critic_asserted" | "human_verified"` — intentionally excluding `"statement_aligned"` per Owner Decision 6 / Claude Point 2) and optional `alignment` metadata (`alignment_digest`, `packet_id`, `spec_id`, `critic_identity`, `critic_identity_provenance: "asserted"`, `epistemic_level: "critic_asserted"`, `claims_verified`, optional `critic_model`, `additionalProperties: false`). An `allOf` guard requires `alignment` whenever `epistemic_level == "critic_asserted"`. Existing Phase 5–9 receipts without `epistemic_level` or `alignment` remain 100% schema-valid and replay-compatible.
   - `project accept --spec` emits `epistemic_level = "clean_room_replayed"` by default whenever clean-room replay executes (and `"source_inspected_only"` when pre-replay failures prevent execution), leaving `replay` and `inputs` unchanged when `--alignment` is omitted.
   - `project accept --spec --alignment FILE` verifies `FILE` via `U5`'s `alignment.verify_alignment` against the exact `spec_id` (and packet binding for either ref-free `align-pack --spec F` or exact-commit `align-pack --spec F --ref <sha>`):
     - If all claims are `"aligned"` **and** clean-room replay succeeds with no problems: upgrades `epistemic_level` to `"critic_asserted"`, records `alignment` (including `alignment_digest` and `critic_identity` with `critic_identity_provenance: "asserted"`), records `inputs.alignment_digest`, and appends `["--alignment", str(path.resolve())]` to `replay`.
     - If `spec_id` mismatches (`spec_id_mismatch`), `packet_id` mismatches (`packet_id_mismatch`), claim coverage is incomplete (`incomplete_alignment`), or any claim verdict is non-aligned (`statement_alignment_failed`): fails closed with exit **3** and a schema-valid `partial` receipt carrying that problem code, without upgrading `epistemic_level` or attaching `alignment`.
     - If `FILE` is malformed, duplicate-key, extra-key, symlinked, schema-invalid (including any review attempting `epistemic_level: "statement_aligned"`), or `--alignment` is supplied without `--spec`: fails closed with exit **2** `invalid_alignment_review`.
     - If clean-room replay itself fails (e.g. `behavior_mismatch`), even an all-`aligned` review never upgrades `epistemic_level` to `"critic_asserted"`.
   - `_comparison` compares `alignment` and (whenever present on the prior receipt) `epistemic_level`, so dropping `--alignment` on replay flags `receipt_mismatch` while legacy Phase 5–9 receipts lacking `epistemic_level` still replay cleanly.
3. **Fail-closed `review report` coverage and unverified findings (`scripts/lib/release.py:_review_report`, Owner Decision 7c).**
   - **Explicit owner-approved behaviour change (Owner Decision 7c):** `review report` fails closed to `status: "partial"` (exit **3**) adding `"incomplete_coverage"` whenever `coverage.remaining` is non-empty (supported both when `snapshot.json` carries deferred files and via optional `review report --budget N`, validated nonnegative with exit 2 `invalid_review_budget`).
   - Whenever `_review_report` detects non-empty `unverified_extra` or any non-`"replayed"` `provenance` on `checked` findings/cases, `reviewer.json` output/proposals, or a saved `--response` payload, it fails closed to `status: "partial"` (exit **3**) adding `"unverified_finding"` and sets `epistemic_level = "source_inspected_only"`.
   - Clean, complete, clean-room replayed `review report` runs emit `epistemic_level = "clean_room_replayed"` and remain exit **0** `accepted`.
4. **Frozen Phase 5 test replacement (Phase 6 precedent, `docs/specs/phase-6.md:415-425`).**
   - Frozen `tests/acceptance/phase5/test_u3_review_packet.py` pinned pre-P10.U7 `expand` output shape on 4 assertions: `:71` (exact dict without `"unverified_extra"`), `:93` (legacy `extra` in `findings`), `:171` (exact `[relation]` without `"provenance"`), and `:285` (`ballot_version=3` `extra` item `("a.py::read", 8)` in `findings`). Under `P10.U7`'s unconditional split across `expand_ballot` and legacy blind `expand`, those 4 assertions fail intentionally (`4 failed, 16 passed`). A surgical replacement at `docs/drafts/phase10/replacements/phase5/test_u3_review_packet.py` updates only those 4 assertions while keeping all other 16 tests verbatim (`20 passed, 0 skipped`). The owner applies this replacement at Phase 10 freeze alongside `P10.U0`.

## Evidence and acceptance

Pre-phase code references at `aa3f783`: `scripts/lib/review_packet.py:476-560, 672-753`, `scripts/lib/release.py:48-67, 102-197, 200-373`, `schemas/release_receipt.schema.json:1-39`, `tests/acceptance/phase5/test_u3_review_packet.py:71, 93, 171, 285`, `tests/acceptance/phase5/test_u2_review_report.py:176-303`, and `tests/acceptance/phase9/test_u6_cli_release.py:27-338`.

Acceptance file: `docs/drafts/acceptance/phase10/test_u7_epistemic_provenance.py`. Freeze replacement file: `docs/drafts/phase10/replacements/phase5/test_u3_review_packet.py`. Move the entire `docs/drafts/acceptance/phase10/` directory to `tests/acceptance/phase10/` and apply the replacement when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 27 failed, 0 passed, 0 skipped (0 fixture errors) |
| With `U1 + U3 + U5 + p10u7-prototype.diff` | 27 passed, 0 skipped (`validate --strict --require-skills --builtin-collisions`: 4 skills, 34 scripts, 19 adapters, 0/0) |
| Combined Phase 10 stack acceptance (`U3 + U5 + U7`: `test_u3`, `test_u5`, `test_u7`) | 86 passed, 0 failed, 0 skipped |
| Phase 5 `test_u3_review_packet.py` (unreplaced) | 4 failed, 16 passed, 0 skipped (only `:71`, `:93`, `:171`, `:285`) |
| Phase 5 `test_u3_review_packet.py` (with freeze replacement) | 20 passed, 0 skipped |
| Existing regressions on `aa3f783 + U3 + U5 + U7` (`phase5/test_u3_review_packet.py` replaced, `phase5/test_u2_review_report.py`, `phase9/test_u6_cli_release.py`, `scenarios/test_review_check.py`, `unit/test_git_ops.py`, `unit/test_triage.py`) | 105 passed, 0 failed, 0 skipped; `validate --strict --require-skills --builtin-collisions` ok (4 skills, 34 scripts, 19 adapters, 0/0) |
| Prototype size (`p10u7-prototype.diff` on `aa3f783 + U3 + U5`) | 225 added and 28 removed lines (`scripts/lib/guard.py`: 2,433 lines, 0 lines touched) |

### Sensitivity of the acceptance tests (mutants, 0 fixture errors)

| Mutant (against `aa3f783 + U3 + U5 + U7`) | Collected / Failed | Killing assert(s) |
|---|---:|---|
| `U7-M1`: merge `extra` back into `findings` instead of `unverified_extra` in `review_packet.py:expand_ballot` | 27 / **7** | `test_u7_epistemic_provenance.py:184`, `:224` (`ballot_version` `1..5`), `:299` |
| `U7-M2`: ignore non-empty `coverage.remaining` in `release.py:_review_report` | 27 / **2** | `test_u7_epistemic_provenance.py:54` (CLI `--budget 1`), `:641` (snapshot `remaining`) |
| `U7-M3`: accept wrong-`spec_id` alignment file as `critic_asserted` in `release.py:_verify_spec_alignment` | 27 / **1** | `p9_helpers.py:40` via `test_u7_epistemic_provenance.py:487` (`test_project_accept_alignment_policy_refusals_fail_closed_partial[wrong_spec_id-spec_id_mismatch]`, rc `0` `"accepted"` vs expected `3`) |
| `U7-M4`: ignore `_has_unverified_findings` in `release.py:_review_report` | 27 / **3** | `test_u7_epistemic_provenance.py:54` (`reviewer_unverified_extra`, `proposal_source_inspected_only`, `response_unverified_extra`) |
