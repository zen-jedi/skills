# Phase 12 — capability-scoped distribution conformance (initial scope: F5 frontmatter table, F11 conformance `record`/`show`)

Status: **frozen** for the initial scope below. Source: `docs/drafts/phase-12-13.md`
(Round 1 draft, not frozen) and the F5 delivery at `8fc5362`
(`docs/frontmatter-yaml-subset.md`). The draft's remaining Phase 12 units
(`P12.U2`–`P12.U13`: host-matrix states, per-profile versioning, the
`python-library-v1` and browser-app profiles, the sandbox backend broker,
guarded-shell hardening, host project binding, enrolled policy, the fixed
effective verification command, typed evidence, polyglot scope and sharding)
stay **explicitly pending** in the draft; this phase freezes only what its name
says. There is no Phase 14 and no roadmap adoption here.

## Exit

Phase 12's first release delivers exactly two things:

1. **F5 — the skill-frontmatter YAML-subset conformance table** (already on
   `main` at `8fc5362`): `docs/frontmatter-yaml-subset.md` pins the shared
   stdlib scalar reader (`scripts/lib/pack_validate.py`) against PyYAML 6.0.3
   (test-time oracle only) on the shipped vocabulary, with concrete **500/501
   decoded-character boundaries** for every supported form and **quoted
   literals** (single-quoted with `''`, double-quoted with the escape
   vocabulary) decoded and counted by the `compatibility` length limit.
2. **F11 (initial) — the `conformance record` and `conformance show`
   commands**: one factual, immutable, per-cell row and a read-only view, with
   the single agreed state enum.

Everything else the draft names stays pending and is not claimed as delivered
(see "Explicitly not delivered" below).

## Shared contracts

### The one exact state set

Every conformance cell — one `(host, backend, profile)` combination — carries
exactly one state from `live | hermetic | unavailable`:

- `live` — a real end-to-end run observed at a pinned revision;
- `hermetic` — a deterministic replay of pinned fixtures observed at a pinned
  revision;
- `unavailable` — unmeasured. A row in this state **requires a non-empty
  `reason`**, carries **zero attempts** and implies **no counts**; refusing
  the reason, or supplying attempts alongside it, is exit `2`
  `invalid_conformance_args`. The state is never removed and never inferred
  from another cell.

`live` and `hermetic` are the *measured* states. `show` reports
`"states": ["live", "hermetic", "unavailable"]` so the enum is observable, not
prose. No synonym (`not_run`, `unverified`, `probed`, …) appears in
conformance output.

### Identity and evidence rules (F11 initial)

| Invocation | Success | Refusals and evidence |
|---|---|---|
| `conformance record --observation FILE [--preregistration FILE] --output FILE` | Exit `0` writing one row to the **explicitly named** `--output` path. The row's `identity` binds the **actual Git commit** (`git rev-parse HEAD`) and the **actual Git tree object** (`git rev-parse HEAD^{tree}` — never a working-state hash), the cell's `host`/`backend`/`profile`, the observed `host_version`, `backend_version`, `profile_version`, `model`, `model_version`, the resource `limits`, and the **explicit measurement mode** (`identity.mode` equals the row's `state`). `artifact_digests` are sha256 of the actually supplied files; attempt `output_digest` values are sha256 of the named output files. Re-recording byte-identical content is idempotent. | Exit `2` `invalid_conformance_args` for a `host`/`backend`/`profile` not in the shipped inventories, a malformed observation, an `unavailable` row without a reason, or a non-integer/negative count. Exit `2` `invalid_output_path` when `--output` resolves inside `scripts/`, `skills/`, `adapters/`, `schemas/` or `profiles/`. Exit `2` `invalid_counts` / `overclaimed_hits` for dishonest counts (booleans, `hits + invalid_rows > seeded`, confirmed ids outside claimed ids, repeated attempt numbers or repeated output digests). Exit `3` `immutable_evidence` when the output path already holds **different** bytes — evidence is never overwritten, the existing file keeps its bytes. Exit `3` `identity_mismatch` when `--preregistration` is given and the row is not recorded at the preregistered commit/tree, the cell is not covered, the corpus bytes changed, or the state is not measured. |
| `conformance show --input FILE...` | Exit `0` with `cells: [{cell, state, qualified, reason?}]` and the `states` enum. Read-only: the input files keep their bytes. | Exit `2` `invalid_conformance_args` for a missing file; exit `2` `invalid_conformance_row` for a file that is not one strict, schema-valid row. |

With `--preregistration`, `record` additionally writes `registration_digest`
and `corpus_digests` into the row and sets `qualified: true`; without it the
row is an unbound observation (`qualified: false`) that `show` can display but
nothing can qualify with (that binding is Phase 13's contract, frozen in
`docs/specs/phase-13.md`). The preregistration names one explicit measurement
mode (`live` or `hermetic`) per cell; a row whose measured state is the
**other** mode is exit `3` `identity_mismatch`, while an `unavailable` row
(reason, zero attempts) records as the unmeasured bound state.

Registration and rows are written atomically and portably (same bytes on any
host; no absolute paths inside the payload). Every subprocess the acceptance
files start runs with a disposable `HOME`, `GIT_CONFIG_NOSYSTEM=1` and no
ambient `GIT_*`/`CLAUDE_*`/`LCB_*` variables.

## Units

### P12.U1 — F5 frontmatter conformance table (delivered at `8fc5362`)

**Contract.** `docs/frontmatter-yaml-subset.md` names every supported form
with a boundary checked against PyYAML 6.0.3, and the keep-out list of
unsupported shapes. The `compatibility` 500-character limit counts the
**decoded** value for quoted and block forms; plain values stay raw text
(`007`, `true`, `42` are text, not typed). A malformed supported encoding
(`\q`, a truncated `\u04`, `\'`) is exit `3` `invalid_frontmatter` from both
`validate` and `pack`; a 501-character decoded value is exit `3`
`invalid_compatibility` from both.

**May touch.** Nothing further; the unit is closed at `8fc5362`.

**Acceptance.** `tests/acceptance/phase12/test_u1_frontmatter_boundaries.py`
(behavioral: the normal CLI as a subprocess on benign synthetic plugin repos;
no network; no PyYAML at runtime — the oracle is offline evidence recorded in
the table). These controls are run in this repository and are green.

### P12.U2 — F11 conformance `record`/`show` (first release)

**Contract.** The shared contracts table above, implemented as the
`conformance` subcommand family registered through the existing
`register_subparsers` loop (`scripts/lcb.py` stays byte-identical in its
registration loop; the module is a flat sibling under `scripts/lib/`), with
`schemas/conformance_record.schema.json` and
`schemas/adjudication.schema.json` (the latter's reading side is frozen with
Phase 13). `preregister` and `adjudicate` themselves are Phase 13 and are not
delivered by this unit.

**May touch.** New `scripts/lib/conformance.py`, the two schemas, `README.md`
and `SUPPORT.md` rows for the new subcommand, new unit tests, this spec.

**Acceptance.** `tests/acceptance/phase12/test_u2_conformance_record_show.py`
(behavioral, CLI as subprocess, benign synthetic corpus files; the F11 checks
run on the integration worker once the production CLI lands).

### P12.U4 — F1 explicit rootless-OCI isolation backend (first release)

**Contract.** The isolation backend is selected only by the owner's environment, never by
a plan, agent or project manifest: `LCB_ISOLATION_BACKEND` unset/empty/`bwrap` (the
default everywhere) or `podman`. A `podman` selection additionally requires
`LCB_ISOLATION_IMAGE`, a strictly local, digest-pinned image reference
(`name@sha256:<64 hex>`): mutable tags and malformed digests are typed refusals, no pull
ever happens (`--pull=never`), and a missing image or binary is a typed refusal — never a
silent fallback. `LCB_ISOLATION_TOOL` names the absolute interpreter path inside the
image (never resolved on the host). The OCI invocation shape puts every run option
(network-less, read-only root, no capabilities, workdir, mounts, enforced timeout)
strictly before IMAGE and the subject's operands after it — no bwrap `--` separator, no
second interpreter, no argv remapping beyond dropping the subject's first token.
Unsupported roles (host verification, profile observers) refuse an explicit `podman`
selection with the existing typed `isolation_unavailable`; nothing runs unisolated. The
frozen bwrap contracts are unchanged and remain the default
(`docs/operations/isolation-backend.md`).

**Measured support boundary.** The deterministic contract is
`tests/unit/test_isolation_backend.py` (a strict CLI contract double stands in for
`podman`, so no daemon is needed). The live rootless-podman positive/negative control is
`tests/oci_isolation_live_check.py`, run only by the CI qualification step that first
preloads the digest-pinned fixture image (`scripts/ci/oci_isolation_fixture.py` with the
committed `scripts/ci/oci_isolation_fixture_pin.json`); no host-matrix cell moves out of
its current state by this unit.

**May touch.** `scripts/lib/isolation.py`, `docs/operations/isolation-backend.md`, the
CI qualification step, unit tests, this spec.

**Acceptance.** `tests/acceptance/phase12/test_u4_u8_isolation_and_deployment.py`
(behavioral: public CLI subprocess on benign synthetic repos; bwrap-gated controls skip
honestly where user namespaces are unavailable; no daemon, no privileged setups, no
exploit testing, no new dependencies).

### P12.U8 — F6 deployment qualification on real observable identity (first release)

**Contract.** `deploy-qualify` reports, for a bounded and declared root set
(controller install, approval authority, workspace), only real observable identity:
kernel stat uid/mode and `os.access(..., effective_ids=True)` — never path distinctness,
self-declared UIDs, or non-writability alone as isolation evidence. Authority is the
**committed** pin file at the authority's HEAD (`observer-pins*.json` read through the
trusted P9 APIs), never uncommitted working-tree bytes and never installation bytes: a
matching pin set under a same-account topology is honestly `unisolated`; a wrong
committed digest is `observer_pin_mismatch` with verdict `incomplete`; a dirty working
tree over correct committed pins changes nothing; a missing authority, an unborn HEAD or
unreadable storage is `absent`/`cannot_inspect`, never `matching`. `qualified` requires
matching pins **and** protected zones owned by genuinely distinct effective identities —
a chmod-only shield (same owner, write bits removed) is `chmod_only` and never
qualifies. Same-account vs distinct zones stay distinguishable and honestly labeled
(`docs/deploy-qualification.md`).

**Measured support boundary.** Verified live on a single-account host with the real
public CLI and a disposable packed installation: genuine receipts for
committed-matching (`unisolated`), committed-mismatch (`incomplete`),
uncommitted-tamper-ignored and chmod-only shapes (recorded in `docs/FOLLOWUPS.md`, F6
entry). The distinct-UID `qualified` path has **no safe live fixture on a single-account
host** and stays an explicit unmet live requirement: it is exercised deterministically
only by `tests/unit/test_deploy_qualify.py` (patched `_stat_identity`, labeled
simulation), and a runner-side recipe — never a repository workflow — is documented in
the F6 record. No deployment, rollout or qualified production topology is claimed.

**May touch.** `scripts/lib/deploy_qualify.py`, `docs/deploy-qualification.md`, unit
tests, this spec.

**Acceptance.** `tests/acceptance/phase12/test_u4_u8_isolation_and_deployment.py`
(same file as U4; behavioral, benign synthetic repos and a genuine packed installation
only, no privileged setups).

## Explicitly not delivered by the first release

- **Remaining conformance cells.** No host-matrix cell moves out of its
  current state; `scripts/lib/pack.py` `_UNVERIFIED_TARGETS` and `SUPPORT.md`
  stay the default. Recording a row is possible; qualifying every shipped
  cell is not claimed.
- **Chronology is not automatically proven.** A local file's timestamps prove
  nothing. The binding the first release offers is the *published*
  registration digest plus each row's own commit/tree and file digests.
  Proving that a preregistration existed **before** the runs requires an
  **external pre-run publication**: the operator publishes
  `registration_digest` out-of-band (for example a signed git tag or an
  external registry entry) before any run is recorded, and attests that
  publication identity. The repository documents this requirement; it does
  not perform or verify it.
- **Independent executions are not automatically proven.** Two rows with
  distinct attempt numbers and distinct output digests are *consistent with*
  independent executions; proving they were produced by distinct processes on
  distinct occasions requires the operator's external execution identity
  (per-execution host attestation or signed run receipts), documented here as
  an external prerequisite, not delivered.
- **Host portability is not claimed.** A row records the host it observed;
  nothing generalizes it to another host.
- **Model-derived observations are not verified.** `hits`, `claimed` and
  `confirmed` are supplied counts; the CLI checks their arithmetic honesty
  (Phase 13 adjudication), not that a model actually produced them.

These limits are also why `unavailable` exists: an unmeasured cell stays
visible with its reason instead of being silently upgraded.

## Pending

All other Phase 12 vectors (`P12.U2`–`P12.U13` of the draft: host matrix,
profile versioning, new profiles, backend broker, shell hardening, host
project binding, enrolled policy, fixed verification command, typed evidence,
polyglot sharding) and the related tech-debt rows stay pending in
`docs/drafts/phase-12-13.md` until separately frozen. Preregistration and
adjudication are frozen in `docs/specs/phase-13.md`.
