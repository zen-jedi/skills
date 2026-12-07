# P9.U2 — Validate the agent draft and verify the owner's approval

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** Independent. U3 and U5 consume this protocol.

**May touch.** `schemas/project_spec.schema.json`, `scripts/lib/project_spec.py`, project command registration in `scripts/lib/project.py`, and the expected schema filenames in `tests/unit/test_git_ops.py:358`. Add the new schema to that exact-set assertion. The repository-wide schema registry indexes documents by `$id` at `tests/unit/test_triage.py:20`. Assign `https://lcb.local/schemas/project_spec.schema.json` to the new schema.

## Contract

Add read-only `project spec-check --spec FILE [--require-approval]`. Apply the v2 grammar and cross-row rules in the phase specification. On a valid document return exit 0, `profile`, `approval_request` and `approval`. In request mode the last field is null, even when a matching tag already exists. With `--require-approval` it contains the verified tag name, request ID and tag object ID. Invalid agent input exits 2 `invalid_project_spec` without a signing request. Run the structural checks before checking a signature.

The request ID is lowercase SHA-256 over the ASCII domain separator `lcb-project-spec-v2`, one zero byte and the exact UTF-8 input bytes, including whitespace. The spec names its prospective tag. The first line of the signed annotated tag message must be `lcb-approve <id>`. Use the existing SSH tag verifier with the approvers in the committed policy of the owner's fixed installation repository. An absent authority, missing tag, wrong key, modified document or revoked signer cannot authorize an operation. A dirty policy file cannot change the authorized keys. The returned object ID identifies the signature checked on this call.

Acceptance exercises real temporary Ed25519 keys, signed annotated tags, tag removal and committed key withdrawal. The structurally valid positive-only multiplication example still needs an owner decision. A machine can check the quotation and cases while an owner judges whether the cases cover the quotation.

## Evidence and acceptance

`scripts/lib/approval.py:192`, `scripts/lib/approval.py:201` and `scripts/lib/approval.py:235` check the message and SSH signature. `scripts/lib/policy.py:56` reads a policy from a commit. `scripts/lib/git_ops.py:1027` bounds argument-file reads. The installed schema vocabulary and strict decoder are at `scripts/lib/schema_check.py:13` and `scripts/lib/schema_check.py:272`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u2_project_spec.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 21 failed, 0 passed, 0 skipped |
| With dependencies and `p9u2-prototype.diff` | 21 passed, 0 skipped |
| Prototype size | 314 added and 0 removed lines |

The prototype is a reference for this unit. Apply only the dependencies listed above before running this acceptance file.
