# P9.U6 — Replay release behavior against the approved base

Round 4 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** U3 and U4 for the command. U5 is also needed for the end-to-end acceptance file.

**May touch.** `scripts/lib/release.py`. U2 supplies signature identity, U3 supplies verified checker digests and U4 supplies the stable contract generator. The existing `release_receipt.schema.json` format accommodates this route.

## Contract

Add `project accept --spec FILE [--ref REF] [--receipt RECEIPT]`. Read and verify the spec against the current installation authority. Resolve the requested commit, require descent from the private project base, regenerate the expected contract, policy and public-test blobs and compare their Git modes and object IDs in both base and candidate. Check every protected input before executing the subject. The private base must be an initial root commit. Compare the stable approval identity in the regenerated contract. Return the verified tag object and authority commit separately in `approval_evidence`.

Run the installed observer against the pinned artifact. Emit a schema-1.0 release receipt with route `project`, artifact commit and tree, base, spec ID, approval record, checker hashes, replay command, per-claim requirement and observation digests, outcomes and problems. Recheck the requested ref and private base at publication, after the final sample returns. Report `ref_moved` and `project_base_moved` for changes to the respective ref. Exit 0 `accepted` only for complete green observations and an exact replay when a previous receipt was provided. A completed mismatch returns 3 `partial` with the affected paths, claims or inputs. An observer infrastructure failure returns 5 with a schema-valid `partial` receipt, the observation failure reason and `incomplete_oracle` when claim results are missing. The per-claim digests cover the entire approved claim and its observed check row respectively. Use SHA-256 of UTF-8 JSON with sorted object keys, compact separators, literal Unicode and finite numbers, as in `scripts/lib/release.py:20`. Individual checker files use their byte digests. The deterministic profile takes no seed. Compare the signer fingerprint with the earlier receipt. A new tag object from the same key over the same bytes is evidence only.

Acceptance takes both domains through independent initialization, slicing, a still-RED intermediate commit, two manual integrations, acceptance and receipt replay. A dirty working file cannot change replay of the committed artifact. A committed behavior change changes results, and changes to a locked test, policy or contract prevent acceptance even when the CLI works. An unrelated root commit, a missing installed observer, and a changed checker digest on replay are separate controls.

## Evidence and acceptance

`scripts/lib/release.py:48` compares prior receipts, `scripts/lib/release.py:70` pins artifact and checker and `scripts/lib/release.py:87` checks the ref again. Required fields and per-result digests are in `schemas/release_receipt.schema.json:6` and `schemas/release_receipt.schema.json:19`.

Reviews 1, 2, 4–6, 8 and 15. An independent digest calculation, changed file modes, a moved ref during observation, pin mismatch on first acceptance, and two real signer identities exercise the receipt boundary. At the final sample, independent publishers move HEAD or the private base in separate runs. An observer exception produces a schema-validated partial receipt. Acceptance also checks the exact 1 MiB receipt boundary, invalid seed, explicit problem codes and both writability fields.

Acceptance file: `docs/drafts/acceptance/phase9/test_u6_cli_release.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 22 failed, 0 passed, 0 skipped |
| With dependencies and `p9u6-prototype.diff` | 22 passed, 0 skipped |
| Prototype size | 72 added and 1 removed lines |
