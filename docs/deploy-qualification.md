# Operator deployment qualification (F6) — read-only, honest by construction

Status: **delivered capability, not a deployment claim**. This document and the
`deploy-qualify` subcommand implement the F6 vector of the Phase 12/13 draft
(`docs/drafts/phase-12-13.md`): *external machine provisioning — a separate OS account,
3-zone CI, in-process pytest isolation — is the operator's prerequisite and is never
reported as repository-delivered.* No enterprise, multi-account or production rollout has
taken place; the single measured installation is the developer's same-account checkout.

## What it does

`python3 scripts/lcb.py [--repo PATH] deploy-qualify [--repo PATH] [--pretty]` (both the
global `--repo` before the subcommand and the standard subcommand form after it are
honored identically) is an **operator-invoked, read-only** probe. It:

- stats (never writes) a bounded, declared set of installed roots of three zones —
  **controller install** (`scripts/`, `profiles/`, `schemas/`), **approval authority**
  (`project-approvals/` with its `observer-pins.json`, `.lcb-policy.json` and `.git`), and
  **workspace** (the target repository root only — never a recursive walk, so no
  unbounded duplication, symlink recursion or name collisions; the exact inspected set is
  reported per zone and symlinked duplicates are recorded under `deduplicated`);
- reads the **committed** authority pin file (`observer-pins.json` at the authority's
  HEAD) through the existing trusted P9 APIs (`project_spec._authority_head`, read-only
  `git cat-file` via `run_git`) and compares it against the SHA-256 digests of the actual
  installed checkout (`project_cli.checker_digests()` — exactly the P9/P10 pinned
  checker files). Installation bytes are never mistaken for the committed pins;
- reports kernel-observed `st_mode`/`st_uid`/`st_gid` and effective-account writability
  (`os.access(..., W_OK, effective_ids=True)`, the same semantics as Phase 9's
  `access_report`), bounded to the declared roots only;
- emits **no secrets** (no key material, no approver rows, no policy contents).

It changes nothing: no accounts, ownership, modes, services, or infrastructure are
created or modified.

## The three-zone scope and its exact state sets

Zones are **role-specific**. The controller install and the approval authority are the
zones an executor must not be able to write; each gets exactly one state from
`verified | same_account | chmod_only | cannot_inspect`:

| State | Meaning | Evidence |
|---|---|---|
| `verified` | Zone root exists, is not writable by the effective account, **and** every observed root is owned by a kernel-observed `st_uid` distinct from this process's euid | kernel `stat` + `os.access` |
| `same_account` | Zone root exists and is writable by the effective account (Phase 9's `authority_writable`/`installation_writable`, now per zone) | kernel `stat` + `os.access` |
| `chmod_only` | Zone root exists and is not writable by us, but its observed ownership is not distinct from ours — a `chmod` away | kernel `stat` + `os.access` |
| `cannot_inspect` | Zone root is missing or its metadata is unreadable | absence of stat observation |

The **workspace** is the executor's own working area and *may* legitimately be writable by
the executor; only sharing an account with a protected zone is a problem. Its state comes
from `usable | shared_account | cannot_inspect`.

The committed authority pins are labeled exactly from
`absent | unreadable | mismatch | matching`:

- `absent` — no authority git directory, an unborn HEAD, or no committed pin file at HEAD;
- `unreadable` — authority git storage exists but the trusted APIs refuse to read it
  (linked storage, unsupported ref storage, unsafe config, invalid pin JSON);
- `mismatch` — the committed pins do not match the actual installed checkout digests;
- `matching` — they do.

The overall verdict comes from `qualified | unisolated | incomplete`. A `qualified`
verdict requires both protected zones `verified` (distinct observed ownership, not just
non-writability), the workspace `usable`, the committed pins `matching`, **and the two
protected zones owned by identities distinct from each other** — three independent roles
(operator/install-owner, authority-owner, executor). An overlay where a single account
owns both the controller install and the approval authority is measurably shared
(`protected_zones_share_account: true`) and reads `unisolated`, never `qualified`, even
with matching pins and `verified` zones. Anything not independently measurable — a
missing or unreadable authority, mismatched pins, a chmod-only shield, an unobservable
zone — is `incomplete`.

### What is deliberately NOT evidence

- **A self-declared UID is never evidence.** Identity is only the kernel-observed
  `st_uid` of installed roots; no file-declared account name or UID string is read.
- **Path distinctness is never isolation.** Two zones living under different path
  strings prove nothing; the receipt records
  `path_distinctness_used_as_isolation_evidence: false` for every zone.
- **Writability alone is never isolation.** A zone we cannot write but that is still
  owned by our own uid is `chmod_only` — one `chmod` (or a sudo) away from writable — and
  can never produce a `qualified` verdict.
- **Installation bytes are never the committed pins.** The pin evidence is the committed
  authority file at HEAD, read through the trusted APIs and compared against the actual
  checkout digests; clean installation bytes cannot upgrade a missing or mismatched pin
  file, and an edited working-tree pin file cannot change the committed state.
- **Absence is an observation, not a failure to hide.** Optional roots inside a zone (a
  not-yet-committed `.lcb-policy.json`, an authority without a git directory) are listed
  under `missing_optional`; only a missing zone root makes the zone `cannot_inspect`.

## Measured result on the current installation (no fake green)

Run at `31e5fe2` (the F6 candidate commit; the pre-feature tree did not have this
subcommand) on the developer's single-account host:

```
$ python3 scripts/lcb.py deploy-qualify
{"states": {"controller_install": "same_account",
            "approval_authority": "cannot_inspect",
            "workspace": "shared_account"},
 "observer_pins": {"state": "absent", ...},
 "verdict": "incomplete", ...}
```

- `controller_install: same_account` — the installation tree is owned (uid 1000) and
  writable by the same account that runs agents.
- `approval_authority: cannot_inspect` — no `project-approvals/` directory is
  provisioned in this checkout, so nothing about the approval authority can be
  observed; the committed pins are `absent`.
- `workspace: shared_account` — the workspace belongs to the same account as the
  controller install, so the deployment is not isolated.

**This deployment is not isolated and is not claimed to be.** The verdict is
`incomplete`, not `qualified`.

## Operational prerequisites for a real private deployment

These are **owner/operator actions outside this repository**; lcb will never perform
them and never reports them as delivered:

1. **Three separate OS roles.** A `qualified` verdict requires *three* independent
   identities: one account owning the lcb installation, a *different* account owning the
   `project-approvals` authority, and the executor (agent) account owning only its
   workspace. Create two dedicated accounts (e.g. `lcb-install` and `lcb-authority`); put
   the installation under the install-owner and the authority under the
   authority-owner; grant the executor read-only access to both (mode `0o5xx`
   directories, `0o4xx` files, no group/other write). A single shared owner account for
   the installation *and* the authority — one account owning both protected zones — is
   the identity overlay this qualification refuses: it reads `unisolated`
   (`protected_zones_share_account: true`), never `qualified`, even with matching pins
   and otherwise-`verified` zones.
2. **Independent CI jobs and accounts with separate storage.** Run CI checks as
   separate jobs under separate runner credentials, each with its own storage
   (workspace, caches, artifacts) — not merely separate path strings. The approval
   authority's git directory must live on storage the agent account cannot write.
3. **Dedicated approval keys** (already enforced by `project_spec.dedicated_keys`):
   the approver key must not be in the agent's inherited SSH agent or the workspace's
   `user.signingkey`.
4. **Commit the correct observer pins from the authority account** so that the committed
   pin file at the authority's HEAD matches the installed checkout the agent runs.
5. **Re-run this qualification as the agent account** after provisioning; a `qualified`
   verdict from the agent's own account is the acceptance signal. Record the receipt
   (it is deterministic given the same files and ownership).

## CI evidence: the disposable three-identity qualification step

The repository's normal CI (`.github/workflows/ci.yml`) gains one separate step,
`Qualify F6 deployment identity`, restricted to a single disposable GitHub-hosted Linux
runner cell (Python 3.11) and placed after the cheap prechecks (lint, validate, ground)
and before the ordinary `Test` step. It changes no existing OCI test. The step has two
strictly separate halves:

1. **Fixture provisioning** (`scripts/ci/deploy_identity_fixture.py`, the step only,
   never a test): normal least-privilege POSIX role provisioning strictly inside a fresh
   disposable fixture directory — two throwaway system accounts (no login shell, no
   home) that own only fixture paths (install-owner for the packed installation,
   authority-owner for the approval authority and its committed observer pins), plus
   the runner's own account as the unprivileged executor with its workspace. No existing
   account is modified, nothing is granted outside the fixture, no host configuration
   changes, and the accounts are removed when the job ends.
2. **The subject** (`tests/deploy_identity_live_check.py`, deliberately not named
   `test_*.py` so ordinary collection never runs it): the ordinary public CLI
   (`deploy-qualify`) invoked as the unprivileged executor on the genuine packed
   installation with actually committed pins, under a sanitized environment (`env -i`,
   fixed `PATH`, disposable `HOME` — no runner credentials or capability variables).
   It has no skip path. It asserts externally: three mutually distinct kernel UIDs
   (install-owner, authority-owner, executor), both protected zones `verified`, the
   workspace `usable`, pins `matching`, verdict `qualified`; a known wrong committed
   digest is `incomplete` with the named `observer_pin_mismatch` cause; and a
   same-account topology (one account owning both protected zones, matching pins) is
   `unisolated` and never `qualified`. Sanitized receipts are retained as a short
   (7-day) artifact, `f6-deployment-receipts`.

Support boundary: this step qualifies the *observable identity* contract only — kernel
uid ownership of the declared zone roots and the committed authority pins. A distinct
uid proves a separate identity number, not separate jobs, storage or contents; a real
private deployment still needs the operator prerequisites below. The step runs only on
the disposable hosted runner: on any single-account host the multi-UID measurement is
deferred to the actual hosted run and never claimed locally (the local controls are the
unit tests plus an honest red from the live check's missing-fixture failure).

## Evidence needed from CI / the integrating checkout

- Full test suite and `ruff`/`validate --strict` green on the integrating checkout
  (this unit ran its own file, lint, and CLI smoke in the author sandbox).
- A `deploy-qualify` receipt from the integrating environment showing the three zone
  states, the committed-pin state and verdict, attached to the deployment record.
- If a real multi-account deployment is ever provisioned, a receipt from the agent
  account showing `distinct_uid_observed: true` for both protected zones, plus
  operator-side evidence (outside the repository) of the separate CI jobs and storage.

## Recipe: independent CI jobs/accounts with separate storage

```sh
# Operator, once, on the private host (not performed here):
sudo useradd -m lcb-owner
sudo install -o lcb-owner -g lcb-owner -m 0755 -d /opt/lcb-install
sudo -u lcb-owner git clone <lcb-remote> /opt/lcb-install
sudo -u lcb-owner git init /opt/lcb-install/project-approvals   # authority storage
sudo -u lcb-owner git -C /opt/lcb-install/project-approvals commit -m "pins" observer-pins.json
# agent account verifies read-only isolation from its own account:
/opt/lcb-install/scripts/lcb.py --repo "$WORKSPACE" deploy-qualify
```

A `qualified` verdict requires the kernel — not a declaration — to report both that no
declared root of the installation or authority is writable from the agent account *and*
that those roots are observed to be owned by a uid distinct from the agent's, plus a
committed pin file that matches the checkout. A `chmod`-only shield reads `chmod_only`
and stays `incomplete`.
