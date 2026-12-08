# P10.U5 — Operationalize `goldfish` & Statement Alignment verification

Round 2 draft for owner review. Read the shared contracts and owner decisions (8 December 2026) in `docs/drafts/phase-10.md`. Repository evidence below refers to `aa3f783`.

**Dependencies.** `U1` (owns `README.md` / `SUPPORT.md` schema counts and `scripts/lib/pack.py` dynamic schema validation; `U5` bumps the documented schema count from `12` to `13` after `U1` lands) and `U3` (both `U3` and `U5` touch `scripts/lib/project.py`, ordered strictly `U3 -> U5`). `P10.U7` consumes `scripts/lib/alignment.py`.

**May touch.** `scripts/lib/goldfish.py`, new `scripts/lib/alignment.py`, `scripts/lib/project.py` (subcommand registration, ordered after `U3`), new `schemas/alignment_review.schema.json`, `README.md` and `SUPPORT.md` (`12 -> 13` schema-count sync + `alignment_review`, ordered after `U1`), `tests/unit/test_git_ops.py` (exact schema filename set at `:358`), and `tests/unit/test_false_blocks.py` (`:386` updated for symlink refusal under `L34`). Does **not** touch `scripts/lib/pack.py` (`pack.py:1233` auto-packs `schemas/*.json`) or `scripts/lib/guard.py` (`+0`, `2,433` lines untouched).

## Contract

1. **Scope-free, symlink-safe `goldfish pack` (`L34`, `L36`, `L73`).**
   - Replace `os.replace` in `scripts/lib/goldfish.py` (`_write_bundle`) with `git_ops.write_state_file` so symlinks at `.lcb/` or `.lcb/goldfish_bundle.json` are refused with exit **3** `invalid_path` (never followed and never silently replaced), while removing the stale unbackticked prose hint `"run triage again"` (`L73`).
   - Add `goldfish pack --no-scope` (mutually exclusive with `--ref` and `--spec`) so read-only audits (`lcb-state-audit`, fresh-context reviews without an active edit scope) write a schema-valid `.lcb/goldfish_bundle.json` (`scope: {}`, `base_ref: head_sha or "HEAD"`, working-tree/diff paths, `verify_receipt`, `quirks_log`) without `.lcb/scope.json`. Plain `goldfish pack` without flags retains exit **2** `missing_scope`.
   - Add `goldfish pack --spec FILE [--ref REF]` to emit the deterministic, conversation-free Statement Alignment packet directly on stdout without `.lcb/scope.json` and without writing `.lcb/goldfish_bundle.json`.
2. **Driver-agnostic, opt-in Statement Alignment (`lcb project align-pack` and `lcb project align-verify`, Owner Decision 6).**
   - `lcb project align-pack --spec FILE [--ref REF]` validates the v2 `project_spec.json` structurally (without requiring owner signing) and emits a deterministic, conversation-free JSON packet bound to exact `spec_id` (`lcb-project-spec-v2\0` SHA-256), with canonical `packet_id` (`lcb-alignment-packet-v1\0` SHA-256 over the canonical packet body), `source`, `assumptions`, `decisions`, `waves`, `claims`, optional committed `ref_context` (`commit`, `tree`, sorted `files`), rubric metadata (`epistemic_level: "critic_asserted"`), and non-exhaustive `advisory_prompts` (domain-narrowing and non-vacuity cues for the critic, explicitly documented as advisory hints rather than mechanical semantic completeness).
   - `schemas/alignment_review.schema.json` (`$id: https://lcb.local/schemas/alignment_review.schema.json`) stays strictly within `schema_check.py`'s supported JSON Schema 2020-12 vocabulary (`additionalProperties: false` at root and claim items). It requires `schema_version: "1.0"`, 64-hex `packet_id` and `spec_id`, nonblank `critic_identity` (optional `critic_model`), `epistemic_level: "critic_asserted"`, and per-claim rows (`claim_id`, `verdict` in `aligned | narrowed_domain | vacuous_witness | surrogate_risk | missing_boundary | unaligned`, nonblank `rationale`, `missing_cases`).
   - `lcb project align-verify --spec FILE --review FILE [--ref REF]` (and its reusable library API `alignment.verify_alignment(spec, spec_id, review_path, *, root=None, ref=None)` for `P10.U7`) reads the review through `read_argument_file` (`O_NOFOLLOW`, 256 KiB bound), decodes strict JSON (`schema_check.load_json`, rejecting BOM, duplicate keys, lone surrogates, non-finite numbers, depth `> 64`), validates against `alignment_review.schema.json`, and checks exact `spec_id`, exact `packet_id`, and exact 1-to-1 `claim_id` coverage.
   - **Exit codes and honesty boundary (Owner Decision 6):**
     - Exit **0** only when every claim verdict is `"aligned"`, emitting `status: "critic_asserted"`, `epistemic_level: "critic_asserted"`, `critic_identity_provenance: "asserted"`, `claims_verified`, and canonical `alignment_digest` (`lcb-alignment-review-v1\0` SHA-256). `align-verify` proves form, spec/packet binding and claim coverage, not who authored the JSON; it never claims `"statement_aligned"` or `"human_verified"`.
     - Exit **3** `spec_id_mismatch` when `spec_id` differs (e.g. any 1-byte edit to `project_spec.json`), `packet_id_mismatch` when `packet_id` differs, `incomplete_alignment` when any claim is missing, duplicated or unknown, and `statement_alignment_failed` (naming `failed_claims` with `claim_id`, `verdict`, `rationale`, `missing_cases`) when any claim verdict is not `"aligned"`.
     - Exit **2** `invalid_alignment_review` for malformed, duplicate-key, BOM, extra-key, blank-field, symlinked or schema-invalid review files (including any review attempting `epistemic_level: "statement_aligned"`).

## Evidence and acceptance

Pre-phase code references at `aa3f783`: `scripts/lib/goldfish.py:80-190`, `scripts/lib/git_ops.py:918-974`, `scripts/lib/project.py:498-521`, `scripts/lib/pack.py:1233-1237`, `tests/unit/test_git_ops.py:358-375`, `tests/unit/test_triage.py:16-25`, and `tests/unit/test_false_blocks.py:386-410`. Closes `FOLLOWUPS.md` lines `L34, L36, L73` and `docs/specs/phase-9.md:215` (scoped per Owner Decision 6).

Acceptance file: `docs/drafts/acceptance/phase10/test_u5_statement_alignment.py`. Acceptance tests check packet shape, determinism, conversation-freedom, exact `spec_id`/`packet_id` binding, claim coverage, schema strictness, and critic rejection/acceptance flows — without pinning that any specific natural-language heuristic cue fires. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 24 failed, 0 passed, 0 skipped |
| With `U1 + U3 + p10u5-prototype.diff` | 24 passed, 0 skipped (`test_u1_doc_ratchet.py` also passes `13/13`, 0 skipped) |
| Regression (`validate --strict --require-skills --builtin-collisions` on `U1 + U3 + U5`) | ok (`4` skills, `34` scripts, `19` adapters, `0` errors / `0` warnings; `scripts/lib/README.md` `7,086 / 8,700`, `18.55%` headroom; `13` schemas in sync) |
| Prototype size (`p10u5-prototype.diff`) | 448 added and 51 removed lines (`guard.py`: `+0`, 2,433 lines) |

| Mutant (against `aa3f783 + U3 + U5`) | Collected / Failed | Killing assert |
|---|---:|---|
| `U5-M1`: accept `narrowed_domain` alongside `aligned` in `alignment.py` | 24 / **1** | `test_u5_statement_alignment.py:59` (`test_non_aligned_verdicts_fail_statement_alignment[narrowed_domain]`) |
| `U5-M2`: skip `spec_id` check in `alignment.py` | 24 / **1** | `test_u5_statement_alignment.py:320` (`test_fixed_spec_with_aligned_critic_verifies_as_critic_asserted_and_detects_tampering`) |
| `U5-M3`: restore `os.replace` in `goldfish.py:_write_bundle` (`L34`) | 24 / **1** | `test_u5_statement_alignment.py:59` (`test_goldfish_pack_refuses_symlink_at_bundle_and_dir_without_prose_triage_hint`) |
| `U5-M4`: skip 1-to-1 claim coverage check in `alignment.py` | 24 / **3** | `test_u5_statement_alignment.py:59` (`omitted_claim`, `duplicate_claim`, `unknown_claim`) |
