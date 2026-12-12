# Phase 12/13 — capability-scoped distribution conformance and independent repeated qualification

Status: **draft for owner review (Round 1), not frozen**. Based on `5a6c288d6493f35f77e33fa92cec05d0f8278e3b` (`spec-frozen`, phases 0–11 merged), `docs/specs/phase-9.md` (its Phase 12/13 deferral rows), `docs/specs/phase-10.md`, `docs/specs/phase-11.md`, the proposal-only `docs/autonomy-roadmap.ru.md` (R1–R4 name themselves proposals; none is an accepted threshold), and the authoritative future-vector IDs in the delivery ledger of the 12 December 2026 audits (external evidence, labeled here by PR [#42](https://github.com/zen-jedi/skills/pull/42) and [#43](https://github.com/zen-jedi/skills/pull/43); the existing H results are labeled by their actually measured revisions — live arm at `b689ec0`, deterministic replay of the three saved packets on candidate `749dbec`, merge `70b9c1f`).

This document separates **selected contract** (what an owner decision has chosen to build) from **delivered status** (what a green run has observed). Nothing below is marked delivered by this draft. There is no Phase 14 and no speculative roadmap here.

## One exact state set (owner-aligned, Round 2)

Every conformance cell — one (host, backend, profile) combination — carries exactly one state from `live | hermetic | unavailable`, with no synonyms anywhere in the repository's reporting:

- `live` — a real end-to-end run observed at a pinned revision.
- `hermetic` — a deterministic replay of pinned fixtures observed at a pinned revision.
- `unavailable` — the run could not be made (blocked model gate, missing credentials, isolation unavailable); the reason is mandatory and the row carries zero actual attempts (no invented seeded counts). The cell counts as unmeasured: `null` verdict, never `false`, never a success, and never inferred from another cell. The row stays visible.

## Exit (selected contract)

Phase 12 delivers **distribution and capability-scoped conformance for each explicit host + backend + profile combination**. Phase 13 delivers **F11's independent qualification**: preregistration of repeated runs over held-out benign fixtures **before** any run is recorded, and adjudication with an explicit numerator, denominator, variation and failure list per cell, preventing inference from missing runs and reuse of a corpus-level or model-level result. Preregistration and adjudication belong to F11 alone; no other vector owns them.

At exit of Phase 12 (delivered status only when observed): every `SUPPORT.md` host-matrix cell carries one state from the exact set above; every profile is independently versioned and pinned; a repository without `.lcb-policy.json` behaves exactly as in Phase 11 (backward-compatible defaults), while an enrolled deployment may require a committed policy (F8, honoring owner decision D1's default-compatibility deferral).

At exit of Phase 13: each preregistered cell reports `attempts`, `valid_runs`, `failures[]` and `variation`; an unmet preregistered attempt count is `insufficient_attempts` (never silently rescaled); reusing another corpus's or model's number is refused.

## Shared contracts

| Invocation | Success | Refusals and evidence |
|---|---|---|
| `conformance record --observation FILE --output FILE` (new `scripts/lib/conformance.py`, schema `schemas/conformance_record.schema.json`; subcommand registration follows the `register_subparsers` pattern every module in `scripts/lcb.py`'s loop uses) | Exit `0` writing one row to the explicit `--output` path with a factual identity bound to actual supplied files: Git SHA and tree hash (`scripts/lib/git_ops.py::compute_tree_hash`), observed host/model/backend/profile pins and version strings, run mode (the exact state set), resource limits, and SHA-256 digests of every artifact and attempt-output file computed from the files as supplied. Recording the same identity to the same path is idempotent; a row never lands inside the installed source tree (`scripts/`, `skills/`, `adapters/`, `schemas/`, `profiles/`). Raw observation fields stay separate from owner labels (`confirmed[]` vs `claimed[]`). | Exit `2` `invalid_conformance_args` for a name not in the shipped host/backend/profile inventories (no speculative combinations), for a bad output path (`invalid_output_path`) or a non-strict-JSON observation (`invalid_observation`). Exit `3` `identity_mismatch` without a commit to bind; `immutable_evidence` (3) when the output path already holds different bytes — lcb never overwrites existing immutable evidence by default. A cell whose run could not be made records `state: "unavailable"` with a mandatory reason. |
| `conformance show --input FILE...` | Exit `0` with the per-cell state from the exact set above (each row schema-checked through `scripts/lib/schema_check` and the existing error conventions). | Read-only; exit `2` `invalid_conformance_row` for a malformed row. |
| `conformance preregister --cells FILE --output FILE` (schema `schemas/adjudication.schema.json`) | Exit `0` writing the preregistration to the explicit `--output` path: per cell, the pinned run mode (`live` or `hermetic` — binding on ingestion, never relabeled), held-out benign corpus file paths with SHA-256 digests computed from the actual files, model/host/backend/profile identity and pins, limits, expected distinct attempt count, and prespecified metrics with thresholds, all bound into a `registration_digest` that is a pure function of that content (cell order and date independent; sorted cells, sorted corpus pairs). The digest is binding: published preregistration + receipt digest establishes what was measured, local self-reported time alone cannot establish priority. | Exit `2` `invalid_preregistration` for a cell without corpus digests, attempt count, metrics or thresholds, for a corpus file not in the repository, for a duplicate cell, or for a non-finite/boolean threshold. Exit `2` `unsupported_metric` for a metric name outside the adjudicator's supported set (`recall`, `precision`, `control_quality`) — a metric the CLI cannot compute is refused at preregistration, not silently scored as unmeasured after a run. Exit `3` `identity_mismatch` without a commit. |
| `conformance adjudicate --preregistration FILE --records FILE... [--output FILE]` | Exit `0` with per-cell `numerator`, `denominator` (invalid workflow rows count in the denominator and never shrink it), `variation` (per-attempt recall and its spread), `controls_total`/`controls_ok` (observed controls scored separately as `control_quality`, never merged into the defect score), `failures[]`, and an exact tri-state `gate_verdict`: `true` only for a measured pass, `false` for a measured below-threshold failure, `null` for an unmeasured cell (missing, unavailable or unqualified). Every invocation prints exactly one machine-readable JSON result. Checks the registration digest against the preregistered content, the exact record identity per cell, unique attempt numbers and unique attempt-output digests (a reused output across cells or attempts is refused), rejects booleans for counts, nonfinite scores, overclaimed hits, duplicate or missing rows, and zero denominators. | Exit `2` for malformed or schema-failing rows (`invalid_conformance_row`, `invalid_counts`, `zero_denominator`, `overclaimed_hits`) and a tampered preregistration (`preregistration_digest_mismatch` is 3). Exit `3` `insufficient_attempts` (a per-cell failure with counted attempts, `attempt_gaps` and partial counts; the report still contains every cell's own outcome — a good cell keeps its `true` verdict even when another cell is missing or unavailable), `cross_cell_reuse`, or `identity_drift`. Exit `4` `threshold_not_met` when a preregistered gate fails on a measured cell (the report itself is still written and printed once, with the failing cell at `false`). Missing or unavailable cells never turn into success and never contaminate another cell's verdict: they carry their failure reason, a `null` verdict and zero actual attempts. A recall-only cell with no confirmed claims does not fail on an unrequested, undefined precision. |
| `review start --ref R [--budget N]` with polyglot scope (F2, owner-selected) | Opt-in only: direct static in-project call edges for Go, Rust, Java and SQL when the analyzer is enabled; today's `imports_only` (`scripts/lib/review.py:258`) and `no_source_analyzer` (`scripts/lib/review.py:394`) diagnostics remain the default for unselected languages, and every not-yet-analyzed area stays visible with an explicit incomplete diagnostic — never silently omitted. Deterministic coverage and sharding for 500–5,000-file repositories: shard assignment is a pure function of the file path set and shard count, so two runs on one SHA produce identical shards. | Existing `invalid_review_budget` (negative `--budget`) is unchanged. An analyzer that cannot run records its reason in the area row; no partial result is upgraded to complete. Default (opt-out) behavior is byte-identical to Phase 11. |
| `project init/check/accept --spec` with `profile: python-library-v1` or a browser-app profile (F12) | Green or accepted only under that profile's own pinned observer and driver, on the `V-profile-pattern` mechanism (`profiles/http-sqlite-v1/`, `profiles/queue-worker-v1/`, `scripts/lib/project_cli.py::checker_paths`, `schemas/project_spec.schema.json`). `python-library-v1` gets its own library-observer interface; a browser-app profile gets an independently versioned browser interface. Execution of observed behavior happens only inside the isolated pinned profile (the Phase 9 `cli-json-v1` bubblewrap isolation and the Phase 11 pin/refusal contracts), never on the host. | Existing exit `5` `observer_pin_mismatch` / `missing_checker:<basename>` before `init` creates a target or `accept` compares files; the `cli-json-v1` pin set stays byte-identical. Each profile unit ships only with real evidence of its observer running; a profile without observed evidence stays a proposal here and is not delivered. |
| Committed `.lcb-policy.json` with an enrollment marker (F8) | Without the marker, or without any policy, behavior is byte-identical to Phase 11 (D1's default compatibility). | With the marker, operational commands refuse a missing committed policy with exit `3` `enrollment_requires_policy`. The marker itself is subject to the existing `scripts/lib/policy.py::protected_write_reason` rules for `.lcb-policy.json`. |
| `triage` under an active scope with null `verification_cmd` (F9) | Superseded: the F9 scope-widening contract is no longer specified by this draft. See `docs/specs/phase-11.md` and, when frozen, `docs/specs/phase-12.md`; no CLI promise here covers it. | Not specified in this draft. |
| `prove-test` and the typed evidence path (F10) | Superseded: the F10 typed-evidence contract is no longer specified by this draft. See `docs/specs/phase-11.md` and, when frozen, `docs/specs/phase-12.md`; no CLI promise here covers it. | Not specified in this draft. |

### Usage examples (delivered surface, `scripts/lib/conformance.py`)

```
# 1. Preregister before any run: bind cells, held-out corpus bytes, attempts, thresholds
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

`cells.json` names the cell, the pinned run mode (`live` or `hermetic`, binding on ingestion),
host/model/backend/profile pins, limits, expected distinct attempt count, held-out corpus paths
(lcb hashes the actual bytes) and the prespecified metric thresholds from the supported set.
`observation.json` names the cell, state (`live`/`hermetic`; `unavailable` needs a reason, carries
zero attempts and is never qualified), limits and per-attempt raw counts plus owner labels
(`claimed[]` vs `confirmed[]`) and optionally observed controls (`controls_total`/`controls_ok`,
scored separately and never merged into the defect score), with the attempt output artifacts and
other artifacts digested from the actual files. Every output path is explicit and never inside the installed source tree; existing evidence
files are never overwritten (`immutable_evidence`).

### Scoped acceptance gates (F11)

The roadmap's proposed thresholds (R3) become **measurable, scoped gates recorded in the preregistration before any run**, not global claims. Per cell, with corpus digests, model identity and attempt count fixed first:

- **Recall gate:** numerator = confirmed true findings; denominator = all seeded rows, including invalid workflow rows.
- **Precision gate:** numerator = human-confirmed real findings; denominator = all confirmed claims.
- **Repeat gate:** every preregistered attempt exists and is counted; a missing run is `insufficient_attempts` and stays in the cell's failure list.
- **Control gate:** working controls are reported separately (`control_quality`) and never merge into the defect score.

Small samples carry bounded conclusions: a cell with fewer attempts than preregistered reports no gate verdict, only the partial counts and the failure reason. No gate extrapolates across hosts, models, corpora or revisions; the roadmap document itself remains a proposal (R1–R4 are not adopted by this phase — adopting or declining each one is an explicit owner decision recorded in the preregistration).

## Host identity and curated inventory (as built)

`scripts/lib/conformance.py` keeps a curated host inventory (the SUPPORT.md host matrix, plus
`freehand` as a genuine runner identity for evidence). Membership is qualification-neutral: recording
a conformance cell for a host — including `freehand` — is an evidence statement only and never claims
interactive policy support for that host; that claim belongs to `pack.py`'s separate verification
surface (`_UNVERIFIED_TARGETS`), which this draft does not change.

## Unit contracts and dependency order (F1–F12)

Selected contracts are separated from delivered status. Each unit ends in a finite decision or outcome.

| Order | Unit | Vector | Finite decision/outcome |
|---|---|---|---|
| 1 | `P12.U1` conformance recorder, identity and the exact state set | F11 | One command, one row type, the `live \| hermetic \| unavailable` set; nothing else. |
| 2 | `P12.U2` host matrix states | F3 | Per host — `gemini`, `zcode`, `codex`, the OpenCode 2.x plugin, each considered separately with its own evidence — a cell moves out of `unavailable` only on an observed run for that host. One host's missing credentials or blocked model gate (the `agy` live legs) is recorded as that host's reason only and never generalized to the others. `scripts/lib/pack.py:84` `_UNVERIFIED_TARGETS` and `SUPPORT.md:85` stay the default until each host's own run is recorded. |
| 3 | `P12.U3` profile versioning | F12 (pattern delivered as `V-profile-pattern`) | Each new profile is independently versioned and pinned; no shared pin movement. |
| 4 | `P12.U4` `python-library-v1` observer | F12 | Library-observer interface plus pinned observer/driver; delivered only with observed evidence of the observer running in isolation. |
| 5 | `P12.U5` browser-app profile | F12 | An independently versioned browser interface on the same pin/isolation contracts; same evidence rule as U4. |
| 6 | `P12.U6` sandbox backend broker | F1 | Linux `bwrap` stays the only tested backend (`scripts/lib/findings.py::_bwrap_command`, `scripts/lib/host_verify.py`); the broker records `isolation_tested` honestly per backend; no bypass testing and no macOS/container delivery claim. |
| 7 | `P12.U7` guarded-shell hardening | F4 | Each named bypass or chained `.lcb` read in `docs/FOLLOWUPS.md:216`, `:217`, `:220` gets one closed item or one explicitly accepted limit line in `scripts/lib/shell_guard.py`'s decision path; no blanket hardening. |
| 8 | `P12.U8` host project binding | F7 | The CU-15 non-Claude hook repository-context fix for an external cwd (`scripts/lib/guard.py:1447`, `scripts/lib/guard.py:1570`, `adapters/opencode/index.mjs`, `adapters/zcode/hooks/hooks.json`): one finite fix, or an accepted-limit line. |
| 9 | `P12.U9` enrolled policy | F8 | Default compatibility preserved; only an enrolled deployment may require a committed policy (D1 deferral honored). |
| 10 | `P12.U10` fixed effective verification command | F9 | The #44 contract in the shared table above: signed owner approval or a command proven to run the locked tests. |
| 11 | `P12.U11` typed evidence | F10 | The #44 contract in the shared table above: typed classification fails closed; accepted residues are named. |
| 12 | `P12.U12` YAML-subset conformance table | F5 | A differential table pinning `scripts/lib/pack.py::_unquote_yaml_scalar` and `scripts/lib/pack_validate.py` against PyYAML on the shipped vocabulary (`docs/FOLLOWUPS.md:232`); no subset growth without a row. |
| 13 | `P12.U13` polyglot scope and sharding | F2 (owner-selected) | The opt-in `review start` contract in the shared table: static in-project calls for Go/Rust/Java/SQL, explicit incomplete diagnostics, deterministic 500–5,000-file shards; defaults unchanged. |
| 14 | `P13.U1` preregistration | F11 | One schema, one command; runs cannot precede it. |
| 15 | `P13.U2` adjudication | F11 | Numerator/denominator/variation/failures per cell and the four refusal codes in the shared table. |
| 16 | `P13.U3` scoped gates | F11 (consuming R1–R4 as proposals) | Each roadmap threshold becomes a preregistered, scoped, small-sample gate or is explicitly not adopted by owner decision. |

### Operational prerequisites and owner decisions honored

- **F6 (operational isolation):** product-side capability checks (recording `isolation_tested`, the state set, receipts) are Phase 12/13 units; **external machine provisioning** — a separate OS account, 3-zone CI, in-process pytest isolation — is the operator's prerequisite and is never reported as repository-delivered.
- **Old owner rejections stay rejected:** the regulated-agent/SHACL/SPARQL stack (X1/R5), a mandatory policy for every repository (D1 deferral, refined by F8's opt-in enrollment), roadmap thresholds as global claims, and any Phase 14.
- The historical H measurement is evidence at its measured revisions only (PRs [#42](https://github.com/zen-jedi/skills/pull/42), [#43](https://github.com/zen-jedi/skills/pull/43)); Phase 13 re-measures under preregistration rather than reusing its numbers.

## Anchors (repository files and symbols at `5a6c288`)

- Host matrix and unverified targets: `SUPPORT.md:85`, `scripts/lib/pack.py:84`.
- Profile pattern and pins: `profiles/cli-json-v1/`, `profiles/http-sqlite-v1/`, `profiles/queue-worker-v1/`, `scripts/lib/project_cli.py::checker_paths`, `tests/acceptance/phase11/test_u7_http_and_queue_profiles.py`.
- Review mapping, diagnostics and packet identity: `scripts/lib/review.py::snapshot_map`, `scripts/lib/review.py:258`, `scripts/lib/review.py:394`, `scripts/lib/review_packet.py::packet_id`, `scripts/lib/review_packet.py::blind`.
- Replay and sampler: `scripts/lib/findings.py::_report`, `scripts/lib/findings.py::_isolated`, `scripts/lib/findings.py::_bwrap_command`, `scripts/lib/example_probe.py`, `scripts/lib/boundary_probe.py`.
- Scope lock and oracle rules: `scripts/lib/triage.py` (`_loosened_fields`), `scripts/lib/scope_rules.py::locked_files`, `scripts/lib/scope_rules.py::oracle_problem`, `scripts/lib/approval.py::verify_approval`.
- Typed evidence: `scripts/lib/prove_test.py`.
- Policy and enrollment: `scripts/lib/policy.py::read_policy_at`, `scripts/lib/policy.py::protected_write_reason`.
- Owner decisions D1–D4 and the F9/F10 lines: `docs/FOLLOWUPS.md:240`, `docs/FOLLOWUPS.md:283`, `docs/FOLLOWUPS.md:288`.
- Roadmap (proposal only): `docs/autonomy-roadmap.ru.md`.

Unit notes, prototype diffs and acceptance files land under `docs/drafts/phase12/` and `docs/drafts/phase13/` as units are drafted. Freezing moves to `docs/specs/phase-12.md` and `docs/specs/phase-13.md` only after owner acceptance and green CI, in a separate PR.
