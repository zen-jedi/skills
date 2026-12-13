# Phase 12/13 — capability-scoped distribution conformance and independent repeated qualification

Status: **planning draft for the vectors not yet frozen**. The first-release
conformance contracts — the `live | hermetic | unavailable` state set,
`conformance record`/`show` (P12.U1 frontmatter table and P12.U2) and
`conformance preregister`/`adjudicate` (P13.U1) — are **frozen** in
`docs/specs/phase-12.md` and `docs/specs/phase-13.md`, which are the sole
normative source for those commands; this draft no longer restates their
semantics. Since that first freeze, the specs have additionally frozen and
delivered six further units (see the authoritative F1–F12 crosswalk at the end
of `docs/specs/phase-12.md`). What remains here is
planning-only dependency, provenance and original-draft numbering for the
vectors not yet frozen. There is no Phase 14 and no speculative roadmap
here; the roadmap document (R1–R4) remains a proposal.

## Provenance

Based on `5a6c288d6493f35f77e33fa92cec05d0f8278e3b` (`spec-frozen`, phases
0–11 merged), `docs/specs/phase-9.md` (its Phase 12/13 deferral rows),
`docs/specs/phase-10.md`, `docs/specs/phase-11.md`, the proposal-only
`docs/autonomy-roadmap.ru.md`, and the authoritative future-vector IDs in the
delivery ledger of the 12 December 2026 audits (external evidence, labeled by
PR [#42](https://github.com/zen-jedi/skills/pull/42) and
[#43](https://github.com/zen-jedi/skills/pull/43); the existing H results are
labeled by their actually measured revisions — live arm at `b689ec0`,
deterministic replay of the three saved packets on candidate `749dbec`,
merge `70b9c1f`).

## Exit (remaining vectors, planning only)

This draft separates **selected contract** (what an owner decision has chosen
to build) from **delivered status** (what a green run has observed). Nothing
below is marked delivered by this draft.

## Shared contracts (planning only, not yet frozen)

| Invocation | Success | Refusals and evidence |
|---|---|---|
| `review start --ref R [--budget N]` with polyglot scope (F2, owner-selected) | Opt-in only: direct static in-project call edges for Go, Rust, Java and SQL when the analyzer is enabled; today's `imports_only` (`scripts/lib/review.py:258`) and `no_source_analyzer` (`scripts/lib/review.py:394`) diagnostics remain the default for unselected languages, and every not-yet-analyzed area stays visible with an explicit incomplete diagnostic — never silently omitted. Deterministic coverage and sharding for 500–5,000-file repositories: shard assignment is a pure function of the file path set and shard count, so two runs on one SHA produce identical shards. | Existing `invalid_review_budget` (negative `--budget`) is unchanged. An analyzer that cannot run records its reason in the area row; no partial result is upgraded to complete. Default (opt-out) behavior is byte-identical to Phase 11. |
| `project init/check/accept --spec` with `profile: python-library-v1` or a browser-app profile (F12) | Green or accepted only under that profile's own pinned observer and driver, on the `V-profile-pattern` mechanism (`profiles/http-sqlite-v1/`, `profiles/queue-worker-v1/`, `scripts/lib/project_cli.py::checker_paths`, `schemas/project_spec.schema.json`). `python-library-v1` gets its own library-observer interface; a browser-app profile gets an independently versioned browser interface. Execution of observed behavior happens only inside the isolated pinned profile (the Phase 9 `cli-json-v1` bubblewrap isolation and the Phase 11 pin/refusal contracts), never on the host. | Existing exit `5` `observer_pin_mismatch` / `missing_checker:<basename>` before `init` creates a target or `accept` compares files; the `cli-json-v1` pin set stays byte-identical. Each profile unit ships only with real evidence of its observer running; a profile without observed evidence stays a proposal here and is not delivered. |
| Committed `.lcb-policy.json` with an enrollment marker (F8) | Without the marker, or without any policy, behavior is byte-identical to Phase 11 (D1's default compatibility). | With the marker, operational commands refuse a missing committed policy with exit `3` `enrollment_requires_policy`. The marker itself is subject to the existing `scripts/lib/policy.py::protected_write_reason` rules for `.lcb-policy.json`. |

**F9 (fixed effective verification command).** Delivered on `bfe5529` (merged
as #44, ancestor of this scope): the effective `verification_cmd` is fixed at
scope creation; a writing re-triage of the active scope that would change it
in any direction, including from null to a command, gets
`scope_widening_blocked`. This draft no longer specifies an F9 contract —
see `docs/specs/phase-0.md` P0.U9 and `docs/specs/phase-11.md` section 3.

**F10 (typed evidence).** Delivered on #44 (`9541ad3`): typed classification
fails closed on unreadable exception metadata; accepted residues are named in
`docs/FOLLOWUPS.md`. This draft no longer specifies an F10 contract — see
`docs/specs/phase-11.md` P11.U3.

## Unit contracts and dependency order (remaining vectors)

Selected contracts are separated from delivered status. Each unit ends in a
finite decision or outcome.

| Order | Unit | Vector | Finite decision/outcome |
|---|---|---|---|
| 3 | `P12.U3` profile versioning | F12 (pattern delivered as `V-profile-pattern`) | Each new profile is independently versioned and pinned; no shared pin movement. |
| 4 | `P12.U4` `python-library-v1` observer | F12 | Library-observer interface plus pinned observer/driver; delivered only with observed evidence of the observer running in isolation. |
| 5 | `P12.U5` browser-app profile | F12 | An independently versioned browser interface on the same pin/isolation contracts; same evidence rule as U4. |
| 6 | `P12.U6` sandbox backend broker | F1 | Linux `bwrap` stays the only tested backend (`scripts/lib/findings.py::_bwrap_command`, `scripts/lib/host_verify.py`); the broker records `isolation_tested` honestly per backend; no bypass testing and no macOS/container delivery claim. |
| 7 | `P12.U7` guarded-shell hardening | F4 | Each named bypass or chained `.lcb` read recorded in the `docs/FOLLOWUPS.md` audit lines gets one closed item or one explicitly accepted limit line in `scripts/lib/shell_guard.py`'s decision path; no blanket hardening. See the bounded delivered outcomes and remaining OS trust boundary in the frozen P12.U5 crosswalk. |
| 8 | `P12.U8` host project binding | F7 | The CU-15 non-Claude hook repository-context fix for an external cwd (`scripts/lib/guard.py:1447`, `scripts/lib/guard.py:1570`, `adapters/opencode/index.mjs`, `adapters/zcode/hooks/hooks.json`): one finite fix, or an accepted-limit line. |
| 9 | `P12.U9` enrolled policy | F8 | Default compatibility preserved; only an enrolled deployment may require a committed policy (D1 deferral honored). |
| 13 | `P12.U13` polyglot scope and sharding | F2 (owner-selected) | The opt-in `review start` contract in the shared table: static in-project calls for Go/Rust/Java/SQL, explicit incomplete diagnostics, deterministic 500–5,000-file shards; defaults unchanged. |
| 16 | `P13.U3` scoped gates | F11 (consuming R1–R4 as proposals) | Each roadmap threshold becomes a preregistered, scoped, small-sample gate or is explicitly not adopted by owner decision. |

Units `P12.U1`, `P12.U2` and `P13.U1`/`P13.U2` are frozen in
`docs/specs/phase-12.md` and `docs/specs/phase-13.md` and are tracked there;
`P12.U10` (F9) and `P12.U11` (F10) are delivered via #44 and closed.
`P12.U12` (F5 YAML-subset table) is delivered at `8fc5362` and frozen as
`P12.U1`.

**Renumbering provenance (read this before mapping draft numbers to code).**
The unit numbers in the table above are this draft's original Round 1 ordering,
kept unchanged for history; the frozen specs use their own release numbering,
and the single authoritative mapping is the F1–F12 crosswalk at the end of
`docs/specs/phase-12.md`. Mapping of the original rows: original `P12.U3`,
`P12.U4` and `P12.U5` (F12 profile versioning, `python-library-v1` observer,
browser-app profile) are frozen spec **P12.U7**; original `P12.U6` (F1 sandbox
backend broker) is frozen spec **P12.U4** (delivered as the rootless-OCI
backend); original `P12.U7` (F4), `P12.U8` (F7) and `P12.U9` (F8) are bounded
by frozen spec **P12.U5**; original `P12.U13` (F2 polyglot/sharding) is frozen
spec **P12.U3**. The original table has no F3 or F6 row: frozen spec
**P12.U6** (F3 host evidence) and **P12.U8** (F6 deployment qualification) are
separate frozen units with no original-draft counterpart. Of the original
`P12.U7` (F4) row, the hook-policy option spellings, the destination-target
spellings and the locked-test write spellings are closed as bounded
argv-level decisions in `scripts/lib/shell_guard.py` (see the
crosswalk's F4 row). Nothing here claims any not-yet-authorized PR merge.

### Operational prerequisites and owner decisions honored

- **F6 (operational isolation):** product-side capability checks (recording `isolation_tested`, the state set, receipts) are Phase 12/13 units, and the disposable three-identity topology is measured live by the repository's own 3-zone CI step (run 49025206869, green; see the crosswalk). **External machine provisioning** — a separate OS account for a *persistent* deployment, 3-zone CI outside this repository, in-process pytest isolation — is the operator's prerequisite and is never reported as repository-delivered. The developer workstation is single-account and deployment-specific, so its local measurement is honestly `unisolated`/`incomplete`.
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
- Owner decisions D1–D4 and the F9/F10 lines, by description (line numbers in
  `docs/FOLLOWUPS.md` drift; find them by text): the dated "owner decisions
  (Phase 11 architecture)" entry (four numbered decisions — active-scope lock
  invariants, the pre-Phase-11 `spec-frozen` bundle `P11.U0`, the 4-to-7
  canonical skills expansion, and first-class adapter verification with
  `unverified` marking); the F9 entry (effective `verification_cmd` fixed at
  scope creation, null→set included in `scope_widening_blocked`, resolved
  2026-12-12, normative text `docs/specs/phase-0.md` P0.U9 and
  `docs/specs/phase-11.md` section 3); and the F10/P11.U3 entry (a failed base
  call with no readable exception metadata fails closed as `base_test_error`,
  resolved 2026-12-12, normative text `docs/specs/phase-11.md` P11.U3).

Unit notes, prototype diffs and acceptance files for the remaining vectors land under `docs/drafts/phase12/` and `docs/drafts/phase13/` as units are drafted. Freezing moves to `docs/specs/` only after owner acceptance and green CI, in a separate PR.
