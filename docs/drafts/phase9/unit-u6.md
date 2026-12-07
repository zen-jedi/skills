# P9.U6 — Replay release behavior against the approved base

Round 5 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** U3 and U4 for the command. U5 is also needed for the end-to-end acceptance file.

**May touch.** `scripts/lib/release.py`. U2 supplies signature identity, U3 supplies verified checker digests and U4 supplies the stable contract generator. The existing `release_receipt.schema.json` format accommodates this route.

## Contract

Add `project accept --spec FILE [--ref REF] [--receipt RECEIPT]`. Read and verify the spec against the current installation authority. Resolve the requested commit and verify all observer and `project_seed.py` checker pins (`seed=True`) before importing or calling `project_seed.files()` or executing `observer.py` (Owner Decision 1, 7 December 2026). Require descent from the private project base, which must be an initial root commit. On any pin or missing-checker failure, do not import or call `project_seed.py` and do not run `observer.py`; exit 5 with a schema-valid `partial` receipt, empty `results`, and all found non-generator problems (`observer_pin_mismatch`, `missing_checker:*`, `unrelated_project_base`, `project_base_moved`, `ref_moved`, `incomplete_oracle`, and any prior receipt mismatch). Only after all pins pass, regenerate the expected contract, policy and public-test blobs via `project_seed.files(spec, approval)` and compare their Git modes and object IDs in both base and candidate before executing the subject. Compare the stable approval identity in the regenerated contract. Return the verified tag object and authority commit separately in `approval_evidence`.

Run the installed observer against the pinned artifact. Emit a schema-1.0 release receipt with route `project`, artifact commit and tree, base, spec ID, approval record, checker hashes, replay command (`["project", "accept", "--spec", "<absolute spec path>", "--ref", "<commit>"]`), per-claim requirement and observation digests, outcomes and problems. Recheck the requested ref and private base at publication, after the final sample returns. Report `ref_moved` and `project_base_moved` for changes to the respective ref. Exit 0 `accepted` only for complete green observations and an exact replay when a previous receipt was provided. A completed mismatch returns 3 `partial` with the affected paths, claims or inputs. An observer infrastructure failure (including exceptions or `SystemExit` at load or sampling, or pin/missing-checker failures) returns 5 with a schema-valid `partial` receipt, the observation failure reason and `incomplete_oracle` when claim results are missing. The per-claim digests cover the entire approved claim and its observed check row respectively. Use SHA-256 of UTF-8 JSON with sorted object keys, compact separators, literal Unicode and finite numbers, as in `scripts/lib/release.py:20`. Individual checker files use their byte digests. The deterministic profile takes no seed. Compare the signer fingerprint with the earlier receipt. A new tag object from the same key over the same bytes is evidence only.

Acceptance takes both domains through independent initialization, slicing, a still-RED intermediate commit, two manual integrations, acceptance and receipt replay. A dirty working file cannot change replay of the committed artifact. A committed behavior change changes results, and changes to a locked test, policy or contract prevent acceptance even when the CLI works. An unrelated root commit, a missing installed observer, and a changed checker digest on replay are separate controls.

## Evidence and acceptance

`scripts/lib/release.py:48` compares prior receipts, `scripts/lib/release.py:70` pins artifact and checker and `scripts/lib/release.py:87` checks the ref again. Required fields and per-result digests are in `schemas/release_receipt.schema.json:6` and `schemas/release_receipt.schema.json:19`.

Reviews 1, 2, 4–6, 8 and 15. An independent digest calculation, `checker_files["observer.py"]` byte-digest verification, changed file modes, a moved ref during observation, pin mismatch on first acceptance, and two real signer identities exercise the receipt boundary. At the final sample, independent publishers move HEAD or the private base in separate runs. Pinned observer exceptions and `SystemExit(0)` at load and sampling produce schema-validated partial receipts (with an accepted positive control in the same fixture). Pin-before-generator ordering is exercised with a modified protected input alongside tampered `project_seed.py` (verifying the untrusted generator is neither imported nor executed), missing `observer.py`, and missing `project_seed.py`, each after a clean-pin positive control that reports `protected_input_changed:project/contract.json`. Acceptance also checks the exact 1 MiB receipt boundary, invalid seed, explicit problem codes and both writability fields.

Acceptance file: `docs/drafts/acceptance/phase9/test_u6_cli_release.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 27 failed, 0 passed, 0 skipped |
| With dependencies and `p9u6-prototype.diff` | 27 passed, 0 skipped |
| Prototype size | 83 added and 1 removed lines |
