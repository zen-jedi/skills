# Phase 12/13 — capability-scoped distribution conformance and independent repeated qualification

Status: **draft for owner review (Round 1), not frozen**. Based on `5a6c288d6493f35f77e33fa92cec05d0f8278e3b` (`spec-frozen`, phases 0–11 merged), `docs/specs/phase-9.md` (its Phase 12/13 deferral rows), `docs/specs/phase-10.md`, `docs/specs/phase-11.md`, the proposal-only `docs/autonomy-roadmap.ru.md` (R1–R4 name themselves proposals; none is an accepted threshold), and the authoritative future-vector IDs in the delivery ledger of the 12 December 2026 audits (external evidence, labeled here by PR [#42](https://github.com/zen-jedi/skills/pull/42) and [#43](https://github.com/zen-jedi/skills/pull/43); the existing H results are labeled by their actually measured revisions — live arm at `b689ec0`, deterministic replay of the three saved packets on candidate `749dbec`, merge `70b9c1f`).

This document separates **selected contract** (what an owner decision has chosen to build) from **delivered status** (what a green run has observed). Nothing below is marked delivered by this draft. There is no Phase 14 and no speculative roadmap here.

## One exact state set

Every conformance cell — one (host, backend, profile) combination — carries exactly one state from `live | hermetic | not_run`, with no synonyms anywhere in the repository's reporting:

- `live` — a real end-to-end run observed at a pinned revision.
- `hermetic` — a deterministic replay of pinned fixtures observed at a pinned revision.
- `not_run` — no observed run; the row carries the blocking reason and stays visible. It is never removed and never inferred from another cell.

## Exit (selected contract)

Phase 12 delivers **distribution and capability-scoped conformance for each explicit host + backend + profile combination**. Phase 13 delivers **F11's independent qualification**: preregistration of repeated runs over held-out benign fixtures **before** any run is recorded, and adjudication with an explicit numerator, denominator, variation and failure list per cell, preventing inference from missing runs and reuse of a corpus-level or model-level result. Preregistration and adjudication belong to F11 alone; no other vector owns them.

At exit of Phase 12 (delivered status only when observed): every `SUPPORT.md` host-matrix cell carries one state from the exact set above; every profile is independently versioned and pinned; a repository without `.lcb-policy.json` behaves exactly as in Phase 11 (backward-compatible defaults), while an enrolled deployment may require a committed policy (F8, honoring owner decision D1's default-compatibility deferral).

At exit of Phase 13: each preregistered cell reports `attempts`, `valid_runs`, `failures[]` and `variation`; an unmet preregistered attempt count is `insufficient_attempts` (never silently rescaled); reusing another corpus's or model's number is refused.

## Shared contracts

| Invocation | Success | Refusals and evidence |
|---|---|---|
| `conformance record --host H --backend B --profile P --mode live\|hermetic` (new `scripts/lib/conformance.py`; subcommand registration follows the `register_subparsers` pattern every module in `scripts/lcb.py`'s loop uses) | Exit `0` writing one row to `tests/scenarios/results/conformance/<host>-<backend>-<profile>.json` with an immutable identity: Git SHA and tree hash (`scripts/lib/git_ops.py::compute_tree_hash`), observed host and model version strings, sandbox/backend name and whether isolation actually ran (`isolation_tested`), resource limits, run receipt digest and artifact digests. Re-recording the same identity is idempotent. | Exit `2` `invalid_conformance_args` for a name not in the shipped host/backend/profile inventories (no speculative combinations). Exit `3` `identity_mismatch` when a row's identity fields differ from the observed run. A backend that could not be isolated records `isolation_tested: false`; the cell stays `not_run` with its reason. |
| `conformance show` | Exit `0` with the per-cell state from the exact set above. | Read-only; none. |
| `preregister --cells FILE` (new `scripts/lib/adjudicate.py`, schema `schemas/adjudication.schema.json`) | Exit `0` writing `tests/scenarios/results/adjudication/preregistration.json`: per cell, corpus digests (reusing `scripts/lib/review_packet.py::packet_id` and the snapshot blob digests `scripts/lib/findings.py::_snapshot_blobs` computes), model identity, fixed attempt count, preregistered thresholds and the declared conclusion bound. | Exit `2` `invalid_preregistration` for a cell without corpus digests or attempt count. Exit `3` `preregistered_after_runs` when a run for that cell predates the preregistration. |
| `adjudicate --preregistration FILE` | Exit `0` with per-cell `numerator`, `denominator` (invalid workflow rows count in the denominator and never shrink it), `variation` and `failures[]`. Exit `4` `threshold_not_met` when a scoped gate fails. | Exit `3` `insufficient_attempts`, `cross_cell_reuse`, `missing_run_inference` (a verdict attempted from an absent run), or `identity_drift` (a run whose model or corpus identity differs from the preregistered one). |
| `review start --ref R [--budget N]` with polyglot scope (F2, owner-selected) | Opt-in only: direct static in-project call edges for Go, Rust, Java and SQL when the analyzer is enabled; today's `imports_only` (`scripts/lib/review.py:258`) and `no_source_analyzer` (`scripts/lib/review.py:394`) diagnostics remain the default for unselected languages, and every not-yet-analyzed area stays visible with an explicit incomplete diagnostic — never silently omitted. Deterministic coverage and sharding for 500–5,000-file repositories: shard assignment is a pure function of the file path set and shard count, so two runs on one SHA produce identical shards. | Existing `invalid_review_budget` (negative `--budget`) is unchanged. An analyzer that cannot run records its reason in the area row; no partial result is upgraded to complete. Default (opt-out) behavior is byte-identical to Phase 11. |
| `project init/check/accept --spec` with `profile: python-library-v1` or a browser-app profile (F12) | Green or accepted only under that profile's own pinned observer and driver, on the `V-profile-pattern` mechanism (`profiles/http-sqlite-v1/`, `profiles/queue-worker-v1/`, `scripts/lib/project_cli.py::checker_paths`, `schemas/project_spec.schema.json`). `python-library-v1` gets its own library-observer interface; a browser-app profile gets an independently versioned browser interface. Execution of observed behavior happens only inside the isolated pinned profile (the Phase 9 `cli-json-v1` bubblewrap isolation and the Phase 11 pin/refusal contracts), never on the host. | Existing exit `5` `observer_pin_mismatch` / `missing_checker:<basename>` before `init` creates a target or `accept` compares files; the `cli-json-v1` pin set stays byte-identical. Each profile unit ships only with real evidence of its observer running; a profile without observed evidence stays a proposal here and is not delivered. |
| Committed `.lcb-policy.json` with an enrollment marker (F8) | Without the marker, or without any policy, behavior is byte-identical to Phase 11 (D1's default compatibility). | With the marker, operational commands refuse a missing committed policy with exit `3` `enrollment_requires_policy`. The marker itself is subject to the existing `scripts/lib/policy.py::protected_write_reason` rules for `.lcb-policy.json`. |
| `triage` under an active scope with null `verification_cmd` (F9) | A null→set change to the effective verification command is accepted only through one of the two owner-chosen #44 contracts: a signed owner approval (the existing `scripts/lib/approval.py::verify_approval` tag route) or a command proven to execute the locked tests (the `scripts/lib/scope_rules.py::locked_files` coverage rule). | Null→set outside both contracts exits `3` `scope_widening_blocked` with the two accepted routes named, so D1's tests-executed and locked-file coverage rules cannot be skipped by `--verification-cmd true`. |
| `prove-test` and the typed evidence path (F10) | Failure classification is typed from the exception object (pytest via the probe, unittest via the `addError` result), extending the TD-31/#41 rule; a failure report without usable typed evidence fails closed as a test error. | Each residue class the owner accepts instead is named explicitly in `docs/FOLLOWUPS.md`; no unclassified failure can yield `PROVEN`. |

### Scoped acceptance gates (F11)

The roadmap's proposed thresholds (R3) become **measurable, scoped gates recorded in the preregistration before any run**, not global claims. Per cell, with corpus digests, model identity and attempt count fixed first:

- **Recall gate:** numerator = confirmed true findings; denominator = all seeded rows, including invalid workflow rows.
- **Precision gate:** numerator = human-confirmed real findings; denominator = all confirmed claims.
- **Repeat gate:** every preregistered attempt exists and is counted; a missing run is `insufficient_attempts` and stays in the cell's failure list.
- **Control gate:** working controls are reported separately and never merge into the defect score.

Small samples carry bounded conclusions: a cell with fewer attempts than preregistered reports no gate verdict, only the partial counts and the failure reason. No gate extrapolates across hosts, models, corpora or revisions; the roadmap document itself remains a proposal (R1–R4 are not adopted by this phase — adopting or declining each one is an explicit owner decision recorded in the preregistration).

## Unit contracts and dependency order (F1–F12)

Selected contracts are separated from delivered status. Each unit ends in a finite decision or outcome.

| Order | Unit | Vector | Finite decision/outcome |
|---|---|---|---|
| 1 | `P12.U1` conformance recorder, identity and the exact state set | F11 | One command, one row type, the `live \| hermetic \| not_run` set; nothing else. |
| 2 | `P12.U2` host matrix states | F3 | Per host — `gemini`, `zcode`, `codex`, the OpenCode 2.x plugin, each considered separately with its own evidence — a cell moves out of `not_run` only on an observed run for that host. One host's missing credentials or blocked model gate (the `agy` live legs) is recorded as that host's reason only and never generalized to the others. `scripts/lib/pack.py:84` `_UNVERIFIED_TARGETS` and `SUPPORT.md:85` stay the default until each host's own run is recorded. |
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
