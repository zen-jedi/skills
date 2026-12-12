# Operator deployment qualification (F6) — read-only, honest by construction

Status: **delivered capability, not a deployment claim**. This document and the
`deploy-qualify` subcommand implement the F6 vector of the Phase 12/13 draft
(`docs/drafts/phase-12-13.md`): *external machine provisioning — a separate OS account,
3-zone CI, in-process pytest isolation — is the operator's prerequisite and is never
reported as repository-delivered.* No enterprise, multi-account or production rollout has
taken place; the single measured installation is the developer's same-account checkout.

## What it does

`python3 scripts/lcb.py deploy-qualify [--repo PATH] [--pretty]` is an
**operator-invoked, read-only** probe. It:

- stats (never writes) the installed roots of three zones — **controller install**
  (`scripts/`, `profiles/`, `schemas/`), **approval authority**
  (`project-approvals/` with its `observer-pins.json`, `.lcb-policy.json` and `.git`),
  and **workspace** (the target repository);
- computes SHA-256 digests of the installed trusted-verifier pin set
  (`project_cli.checker_paths()` — exactly the P9/P10 pinned checker files);
- reports kernel-observed `st_mode`/`st_uid`/`st_gid` and effective-account writability
  (`os.access(..., W_OK, effective_ids=True)`, the same semantics as Phase 9's
  `access_report`);
- emits **no secrets** (no key material, no approver rows, no policy contents).

It changes nothing: no accounts, ownership, modes, services, or infrastructure are
created or modified.

## The three-zone scope and its exact state sets

Each zone gets exactly one state from `verified | same_account | cannot_inspect`:

| State | Meaning | Evidence |
|---|---|---|
| `verified` | Zone root exists and is **not** writable by the effective account | kernel `stat` + `os.access` |
| `same_account` | Zone root exists and **is** writable by the effective account (Phase 9's `authority_writable`/`installation_writable`, now per zone) | kernel `stat` + `os.access` |
| `cannot_inspect` | Zone root is missing or its metadata is unreadable | absence of stat observation |

The overall verdict comes from `qualified | unisolated | incomplete`. A `qualified`
verdict requires every zone `verified` **and** all trusted-checker digests present.

### What is deliberately NOT evidence

- **A self-declared UID is never evidence.** Identity is only the kernel-observed
  `st_uid` of installed roots; no file-declared account name or UID string is read.
- **Path distinctness is never isolation.** Two zones living under different path
  strings prove nothing; the receipt records
  `path_distinctness_used_as_isolation_evidence: false` for every zone.
- **Another account's contents cannot be inspected from here.** When a zone's observed
  `st_uid` differs from the running process's euid, the receipt records
  `distinct_uid_observed: true` together with
  `other_account_contents_uninspectable: true` — an honest unknown about what that
  account is and where its CI jobs and storage live, never a pass.
- **Absence is an observation, not a failure to hide.** Optional roots inside a zone
  (a not-yet-committed `.lcb-policy.json`, an authority without a git directory) are
  listed under `missing_optional`; only a missing zone root makes the zone
  `cannot_inspect`.

## Measured result on the current installation (no fake green)

Run at `5a6c288` on the developer's single-account host:

```
$ python3 scripts/lcb.py deploy-qualify
{"states": {"controller_install": "same_account",
            "approval_authority": "cannot_inspect",
            "workspace": "same_account"},
 "verdict": "incomplete", ...}
```

- `controller_install: same_account` — the installation tree is owned (uid 1000) and
  writable by the same account that runs agents.
- `approval_authority: cannot_inspect` — no `project-approvals/` directory is
  provisioned in this checkout, so nothing about the approval authority can be
  observed.
- `workspace: same_account` — the target repository is same-account writable.
- All 14 trusted-checker digests computed with no problems, but
  `observer_pins_present: false` (no authority git dir).

**This deployment is not isolated and is not claimed to be.** The verdict is
`incomplete`, not `qualified`.

## Operational prerequisites for a real private deployment

These are **owner/operator actions outside this repository**; lcb will never perform
them and never reports them as delivered:

1. **Separate OS account for the installation and authority.** Create a dedicated
   account (e.g. `lcb-owner`); move or re-clone the lcb installation and its
   `project-approvals` authority under it; grant the developer account read-only access
   (mode `0o5xx` directories, `0o4xx` files, no group/other write).
2. **Independent CI jobs and accounts with separate storage.** Run CI checks as
   separate jobs under separate runner credentials, each with its own storage
   (workspace, caches, artifacts) — not merely separate path strings. The approval
   authority's git directory must live on storage the agent account cannot write.
3. **Dedicated approval keys** (already enforced by `project_spec.dedicated_keys`):
   the approver key must not be in the agent's inherited SSH agent or the workspace's
   `user.signingkey`.
4. **Re-run this qualification as the agent account** after provisioning; a `qualified`
   verdict from the agent's own account is the acceptance signal. Record the receipt
   (it is deterministic given the same files and ownership).

## Evidence needed from CI / the integrating checkout

- Full test suite and `ruff`/`validate --strict` green on the integrating checkout
  (this unit ran only its own file, lint, and CLI smoke in the author sandbox).
- A `deploy-qualify` receipt from the integrating environment showing the three zone
  states and verdict, attached to the deployment record.
- If a real multi-account deployment is ever provisioned, a receipt from the agent
  account showing `distinct_uid_observed: true` for the authority zone, plus
  operator-side evidence (outside the repository) of the separate CI jobs and storage.

## Recipe: independent CI jobs/accounts with separate storage

```sh
# Operator, once, on the private host (not performed here):
sudo useradd -m lcb-owner
sudo install -o lcb-owner -g lcb-owner -m 0755 -d /opt/lcb-install
sudo -u lcb-owner git clone <lcb-remote> /opt/lcb-install
sudo -u lcb-owner git init /opt/lcb-install/project-approvals   # authority storage
# agent account verifies read-only isolation from its own account:
/opt/lcb-install/scripts/lcb.py --repo "$WORKSPACE" deploy-qualify
```

A `qualified` verdict requires `os.access` to report no write path into the installation
or authority from the agent account — the kernel, not a declaration, is the oracle.
