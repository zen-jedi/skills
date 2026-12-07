# P9.U6 — Replay release behavior against the approved base

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** U3 and U4 for the command. U5 is also needed for the end-to-end acceptance file.

**May touch.** `scripts/lib/release.py`. The existing `release_receipt.schema.json` format accommodates this route.

## Contract

Add `project accept --spec FILE [--ref REF] [--receipt RECEIPT]`. Read and verify the spec against the current installation authority. Resolve the requested commit, require descent from the private project base, regenerate the expected contract, policy and public-test blobs and compare their Git modes and object IDs in both base and candidate. Check every protected input before executing the subject. The reviewed owner contract and signing tag object are part of the project identity.

Run the installed observer against the pinned artifact. Emit a schema-1.0 release receipt with route `project`, artifact commit and tree, base, spec ID, approval record, checker hashes, replay command, per-claim requirement and observation digests, outcomes and problems. Recheck the ref at publication. Exit 0 `accepted` only for complete green observations and an exact replay when a previous receipt was provided. Otherwise return a refusal or exit 3 `partial` with the affected paths, claims or inputs. The per-claim digests cover the entire approved claim and its observed check row respectively. Use SHA-256 of UTF-8 JSON with sorted object keys, compact separators, literal Unicode and finite numbers, as in `scripts/lib/release.py:20`. Individual checker files use their byte digests. The deterministic profile takes no seed. A differently signed spec, moved tag or changed checker cannot silently replace what the earlier receipt covered.

Acceptance takes both domains through independent initialization, slicing, a still-RED intermediate commit, two manual integrations, acceptance and receipt replay. A dirty working file cannot change replay of the committed artifact. A committed behavior change changes results, and changes to a locked test, policy or contract prevent acceptance even when the CLI works. An unrelated root commit, a missing installed observer, and a changed checker digest on replay are separate controls.

## Evidence and acceptance

`scripts/lib/release.py:48` compares prior receipts, `scripts/lib/release.py:70` pins artifact and checker and `scripts/lib/release.py:87` checks the ref again. Required fields and per-result digests are in `schemas/release_receipt.schema.json:6` and `schemas/release_receipt.schema.json:19`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u6_cli_release.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 9 failed, 0 passed, 0 skipped |
| With dependencies and `p9u6-prototype.diff` | 9 passed, 0 skipped |
| Prototype size | 59 added and 1 removed lines |

The prototype is a reference for this unit. Apply only the dependencies listed above before running this acceptance file.
