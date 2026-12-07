# P9.U2 — Validate the agent draft and verify the owner's approval

Round 4 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** Independent. U3 and U5 consume this protocol.

**May touch.** `schemas/project_spec.schema.json`, `scripts/lib/project_spec.py`, project command registration in `scripts/lib/project.py`, `scripts/lib/approval.py` for opt-in exact-line and fingerprint verification, and the expected schema filenames in `tests/unit/test_git_ops.py:358`. Add the new schema to that exact-set assertion. The repository-wide schema registry indexes documents by `$id` at `tests/unit/test_triage.py:20`. Assign `https://lcb.local/schemas/project_spec.schema.json` to the new schema.

## Contract

Add read-only `project spec-check --spec FILE [--require-approval]`. Apply the v2 grammar and cross-row rules in the phase specification. On a valid document return exit 0, `profile`, `approval_request` and `approval`. In request mode the last field is null, even when a matching tag already exists. With `--require-approval` it contains `tag`, `id`, `signer_fingerprint` (OpenSSH `SHA256:<base64-without-padding>` format), `tag_object` and `authority_commit`. Legacy callers retain their existing approval record. Invalid agent input exits 2 `invalid_project_spec` without a signing request. Run the structural checks before checking a signature.

The request ID is lowercase SHA-256 over the ASCII domain separator `lcb-project-spec-v2`, one zero byte and the exact UTF-8 input bytes, including whitespace. The spec names its prospective tag. The first line of the signed annotated tag message must be `lcb-approve <id>`. Use the existing SSH tag verifier with the approvers in the committed policy of the owner's fixed installation repository. An absent authority, missing tag, wrong key, modified document or revoked signer cannot authorize an operation. Check symbolic ref chains through regular filesystem components before resolving the authority revision and tag. Valid packed refs and a detached authority HEAD remain eligible. A dirty policy file cannot change the authorized keys. The returned object ID identifies the signature checked on this call.

Acceptance exercises real temporary Ed25519 keys, signed annotated tags, tag removal and committed key withdrawal. The structurally valid positive-only multiplication example still needs an owner decision. A machine can check the quotation and cases while an owner judges whether the cases cover the quotation.

## Evidence and acceptance

`scripts/lib/approval.py:192`, `scripts/lib/approval.py:201` and `scripts/lib/approval.py:235` check the message and SSH signature. `scripts/lib/policy.py:56` reads a policy from a commit. `scripts/lib/git_ops.py:1027` bounds argument-file reads. The installed schema vocabulary and strict decoder are at `scripts/lib/schema_check.py:13` and `scripts/lib/schema_check.py:272`.

Reviews 1–3 and 11. Two independent owners, isolated ssh-agent, configured signing keys, Git storage layout, a dirty policy and grammar boundary pairs exercise A–C through spec-check. The new cases verify the exact signed line with a leading or trailing space, the authority HEAD commit, refusal of linked branch and tag components, and a dangling agent socket. Valid packed and detached refs and a structural request from a linked-worktree installation have positive controls. The permission cases exercise a read-only authority with both writable and read-only installations.

Acceptance file: `docs/drafts/acceptance/phase9/test_u2_project_spec.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 86 failed, 0 passed, 0 skipped |
| With dependencies and `p9u2-prototype.diff` | 86 passed, 0 skipped |
| Prototype size | 445 added and 4 removed lines |
