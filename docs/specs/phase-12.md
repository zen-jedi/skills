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

### P12.U3 — F2 shard graph and bounded total read budget

**Contract.** `review start --ref <rev>` partitions the **actual git inventory**
(`git ls-tree -r`) of the resolved snapshot exactly: the plan's shard membership, shard
ids, digests and union are byte-stable, and for a selected shard the reported
`selected + shard_excluded + omitted` boundary set equals the full tracked set, disjoint,
with no gaps or duplicates (independently checkable). A numeric `--shard K` selector and
the full shard id select byte-identical payloads. Invalid selectors (`--shard` beyond the
last shard, a malformed id, `--shard` without `--shard-size`, `--shard-size 0`) exit `2`
with the typed codes `invalid_shard` / `invalid_shard_size`, never a silent full scan.

Shard selection is explicit opt-in: it exists only when `--shard`/`--shard-size` are
passed, and the unselected default (`review start --ref <rev>`, with or without
`--budget`) is unchanged — it still reads the whole snapshot's analysable blobs and makes
no read-count claim. When a shard **is** selected, total blob reads across every
analysable language are bounded to that shard's paths — observed through real `git`'s
`GIT_TRACE` of `git cat-file blob`, a separate object-body trace, not lcb's own
self-reported `blob_reads` counter — and an omitted boundary (no source analyzer, e.g.
`README.md`) has its blob never read. `--budget` within the selected shard additionally
caps inspection to the first `budget` path-sorted analysable files of that shard
(`budget_selected`), with the rest disclosed as `budget_exhausted` deferrals, disjointly
from `shard_excluded`; the payload's own `blob_reads` count is a self-report and is kept
separate from that external trace evidence.

**May touch.** `scripts/lib/review.py`, `scripts/lib/polyglot_graph.py`, unit tests
`tests/unit/test_review_shards.py` and `tests/unit/test_review_polyglot.py`, the
acceptance file, this spec.

**Acceptance.** `tests/acceptance/phase12/test_u3_shard_graph_budget.py` (behavioral: the
public CLI as a subprocess on benign synthetic repos spanning Python, TS/JS, storage and
manifest files; GIT_TRACE as the external read observer; no network; no new
dependencies).

**Evidence.** The selected-shard total read bound and the exact-partition property were
additionally measured on a frozen 500/5001-file oracle repository with an independent
exact-partition checker, an external read counter over git's own object-body opens, and
recorded traces, all outside this repository's source of truth; `REPRODUCE.md` next to
that report documents the host-independent steps (a pinned clone, the frozen oracle repo
and the counter script) to repeat the measurement with git and Python only.
### P12.U7 — F12 versioned profile specs: 2.0 frozen, 2.1 additive

**Contract.** The project-spec schema is versioned. `2.0`
(`schemas/project_spec.schema.json`) stays byte-frozen: its `version` const and its
profile enum (`cli-json-v1`, `http-sqlite-v1`, `queue-worker-v1`) never change, and an
existing 2.0 owner's approvals and pin files keep working unchanged. `2.1`
(`schemas/project_spec-v2.1.schema.json`) is additive: it pins `version` to `2.1`,
names every 2.0 profile plus `python-library-v1` (callable rules: `call <name>` with
JSON args and expected return) and `browser-static-v1` (static DOM observation rules),
drops no 2.0-required key, and changes no other 2.0 property rule. Each 2.1 profile is
real on disk (shipped `observer.py` and `driver.py`). A 2.0 spec naming a 2.1-only
profile and any unknown version are exit `2` `invalid_project_spec` — fail closed, no
silent 2.0 fallback; a 2.1 pin file that pins the 2.0 schema bytes under the 2.1 name is
an infrastructure error, never a fallback read. Positive and negative acceptance for
both profiles runs through the existing owner workflow file
`tests/acceptance/phase12/test_u7_spec_versions.py`
(packed install, ssh-signed approval tag, bwrap-gated runs, 2.0-regression control) —
this unit does not duplicate it.

**Integration status.** Integrated in this repository: both schema versions ship and both
2.1 profiles are real on disk. The end-to-end owner workflow (positive 2.1 library green
through `check`/`init`/`accept`, wrong-schema-pin refusal, 2.0-owner regression, one
authority serving both versions) is covered by
`tests/acceptance/phase12/test_u7_spec_versions.py`; this unit adds the versioning
contract only.

**May touch.** This unit adds the acceptance file and this spec section only.

**Acceptance.** `tests/acceptance/phase12/test_u7_spec_version_contracts.py`
(behavioral: public `project spec-check` as a subprocess on benign synthetic spec files
plus direct checks of the shipped schemas and profile directories; bwrap not required;
no new dependencies).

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

**Acceptance.** `tests/acceptance/phase12/test_u4_oci_isolation_backend.py`
(behavioral: public CLI subprocess on benign synthetic repos; bwrap-gated controls skip
honestly where user namespaces are unavailable; no daemon, no privileged setups, no
exploit testing, no new dependencies). The shared benign fixtures (synthetic repo/
contract/reviewer, packed `_Owner` installation) live in
`tests/acceptance/phase12/u48_isolation_helpers.py`, split out when the former combined
file was split per unit.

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

**Acceptance.** `tests/acceptance/phase12/test_u8_deploy_qualification.py`
(behavioral, benign synthetic repos and a genuine packed installation only, no
privileged setups; shares the same benign fixtures as U4 through
`tests/acceptance/phase12/u48_isolation_helpers.py`).

### P12.U5 — F7 trusted operator project root, F8 mandatory committed policy, F4 bounded ordinary guard decisions

**Contract.** F7: the project root a hook invocation guards is the trusted host
invocation's own (`--project-root`, defaulting to the payload `cwd`); a subject payload
or an environment variable under the subject's control can neither select nor move it.
F8: only the trusted invocation can enroll a repository in mandatory committed policy
(`guard --require-policy`): an enrolled repository with no valid committed
`.lcb-policy.json` at `HEAD` is denied at every pretool and blocked at stop; a valid
committed policy passes benign reads; an uncommitted-only policy is refused; a malformed
committed policy is a typed refusal; and without the flag the legacy policy-optional
default is byte-for-byte unchanged (frozen behavior). F4: ordinary guard decisions stay
bounded and exact — in-scope write tools and benign commands allowed, out-of-scope,
locked-test and traversal writes denied — with the shell guard's bounds refusing
unsupported constructs instead of partially evaluating them.

**Integration status.** Delivered here: `scripts/lib/guard.py` carries
`--require-policy`/`--project-root` (and `--no-require-verify`), the shell-guard
bounds live in `scripts/lib/shell_guard.py`, and the focused unit tests are
`tests/unit/test_require_policy_enrollment.py` and
`tests/unit/test_shell_guard_bounds.py`. At the frozen contract base `788ef35`
neither flag nor the bounds surface existed; both are now part of this branch.

**May touch.** This unit adds the acceptance file and this spec section only.

**Acceptance.** `tests/acceptance/phase12/test_u5_trusted_guard_decisions.py`
(behavioral: the public `guard --mode hook-*` CLI as a subprocess on benign synthetic
repos with real hook payloads on stdin; benign ordinary file fixtures only; no policy
evasion attempted; no new dependencies). The shared guard-hook fixtures live in
`tests/acceptance/phase12/u56_host_guard_helpers.py` (real hook-contract subprocess
fixtures, split out when the file was split per unit).

### P12.U6 — F3 host-specific evidence on actually supported callbacks

**Contract.** Host-specific evidence is reported per host and only for callbacks that
host actually supports and that were exercised in a measured run: each measured host
names its host version, the exact callback route used, and the observed positive and
negative behavior; every unmeasured host (Gemini, Codex, ZCode, …) stays an honest
`unavailable`-class row with its per-host limit stated — never a hard-coded untested
outcome presented as verified. Per-host limits that the measurement itself exposed (for
example a stop-hook continuation not observable in CLI run mode) are recorded as
limitations, not smoothed over.

**Integration status.** The shipped evidence is `docs/F3-INTEGRATION.md` in this
repository, backed by two recorded live probes (the same-machine host-ABI
investigation and the F3 OpenCode run whose receipts the doc links): the official
installed OpenCode 2.5.1 binary, plugin load verified in host logs, one allowed
in-scope edit and one blocked out-of-scope edit, the deny coming from the plugin's
`execute.before` hook and not the model; the 2.5.1 stop route uses
`session.hook("experimental.idle")`. The legacy `session.idle` event is not emitted by
2.5.1 and `shell.env` injection does not exist on 2.5.1 — both recorded as limits, not
smoothed over. ZCode 0.18.4 (Desktop 4.2.0) is schema-conformant for packaging but
carries no live hook run (headless mode is blocked by model selection; Desktop needs a
display), and that remains the packaging claim for ZCode. Separately, after this spec section was
drafted, two further measured host runs were recorded and are reflected in the shipped
docs: Gemini CLI 0.47.0 (live-verified `BeforeTool` allow/deny and `AfterAgent` stop
deny/retry with repeated stop on a packed, linked extension in a fresh private HOME)
and Codex CLI 0.176.0-alpha.10 (live-verified `PreToolUse` allow/deny and `Stop`
deny/accept through the explicit `$CODEX_HOME/hooks.json` operator route; the
plugin-bundled hooks are inert on that build). Each is a single local qualification run
recorded with its per-host limits in `SUPPORT.md`; neither changes the opt-in/unverified
packaging status of `pack --target gemini`/`--target codex`, which still record
`verification_status: "unverified"`. Rows for unmeasured hosts/callbacks stay honest
`unavailable`-class rows with the per-host limit stated.

**May touch.** This unit adds the acceptance file and this spec section only.

**Acceptance.** `tests/acceptance/phase12/test_u6_host_evidence_callbacks.py`
(the host-evidence control asserts the shipped evidence names the measured hosts —
OpenCode 2.5.1, Gemini CLI 0.47.0 and Codex CLI 0.176.0-alpha.10 — with their measured
callbacks, keeps the measured Gemini/Codex routes labeled single local qualification
runs with packaging `unverified`, and carries no verified claim for untested hosts
such as ZCode).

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
