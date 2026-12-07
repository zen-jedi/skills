# Phase 9 — approved greenfield CLI projects

Status: **draft for owner and Claude review**, based on `cb63057` (phases 0–8) and the reviews of drafts `33dc9cd` and `fb42518`. Repository references below identify the pre-phase code at `cb63057`. The owner decisions of 7 December 2026 supersede the source-of-requirements wording in the outline. The agent drafts the spec. The owner signs it.

## Exit

From empty standalone directories on Linux, build and accept two different Python CLI projects with the same installed profile. The catalogue must persist across processes, preserve fresh-case separation and list in sorted order. The arithmetic CLI must handle negative numbers and invalid operations. A developer implements each project in two manual waves. Require a positive behavioral RED for every claim at the initial commit, an intermediate commit at which the next wave is still RED, and a green independently replayed receipt for the final commit. The owner also reviews a structurally legal but narrowed multiplication claim and withholds approval. Record that human decision separately from machine verdicts.

At exit the seven acceptance files must pass from the proposed frozen location. The records route retains its behavior apart from the U1 refusal below. The legacy approval and run protocols keep their contracts. The work adds zero lines to `guard.py`, which has 2,433 lines against the phase-1 limit of 2,700 (`tests/acceptance/phase1/test_u1_shell_module.py:100`). U7 may land first. U1 and U2 are independent, U3 and U5 can follow U2 independently, U4 needs U1–U3, and U6's phase-exit test also uses U5.

## Input and approval contract

A project spec is one strict UTF-8 JSON document, at most 65,536 bytes, read once through the safe argument-file reader. Count bytes before decoding. Reject a UTF-8 BOM, duplicate members at any depth, lone surrogate code points, non-finite numbers, integers outside signed 64-bit range, and a 65th simultaneously open array or object. The root is depth one. Reject unknown fields. Exit 2 `invalid_project_spec` for invalid user input. The installed schema defines field types. The controller enforces relationships and maximum counts outside the supported JSON Schema vocabulary.

| Field | Required meaning |
|---|---|
| `version`, `profile` | Exact strings `2.0` and `cli-json-v1`. |
| `source`, `entrypoint`, `approval_tag` | Agent includes the source brief verbatim. Source and quoted passages each contain 1–4,096 characters. The entry point is a flat Python filename. The tag is a prospective owner-chosen name, at most 96 characters, matching the installed ASCII grammar and passing Git’s tag-name check before issuing a request. Reject NUL in source. |
| `assumptions`, `decisions` | Arrays, possibly empty. Each assumption, question and answer is 1–4,096 Unicode characters. An assumption is a nonempty string. A decision is an object with nonblank `question` and `answer`. Whitespace-only questions and answers are invalid. |
| `waves` | 1–12 objects with unique `id`, `depends_on` and `paths`. IDs start with a lowercase ASCII letter followed by up to 31 lowercase letters, digits or underscores. A filename has that alphabet, a stem of up to 48 characters and the suffix `.py`. Require 1–10 distinct paths per wave and include the entry point in at least one wave. All dependencies must be distinct, declared and acyclic. |
| `claims` | 1–24 objects with unique `id`, nonblank `quote`, one `wave`, and arrays `positive` and `counterexample`. Each quote must occur exactly once in the source, including overlapping occurrences. Every wave owns at least one claim. Execution follows claim order. |
| A case and a step | Each case has 1–12 ordered steps. Each step has `argv` (0–16 strings, up to 256 characters each, no NUL), `exit` (a JSON integer token from 0 through 125), `expect` (`empty` or `json`), and `value`. For empty stdout use null. For JSON supply the expected JSON value. A positive case includes a successful invocation. The two cases must have different argv sequences. |

For example, a positive multiplication step is `{"argv":["product","-3","4"],"exit":0,"expect":"json","value":-12}`. Its contrasting case may expect exit 2 and empty stdout for `["unknown","1","2"]`. Each application receives only its own arguments. The controller compares parsed JSON values with sorted object keys, ignoring layout and retaining JSON type distinctions. In particular, Boolean true cannot satisfy integer 1. Integer 1 and decimal 1.0 are distinct in either direction. Empty stdout is exactly zero bytes.

The signed payload covers every original byte, including whitespace and line endings. The installation root is the directory above the resolved `scripts/` directory containing the running controller. An unpacked bundle and a source checkout each count as an installation. Structural tag-name validation is independent of the installation’s enclosing Git repository, including a linked worktree. Only its standalone `project-approvals/` repository supplies trust. The target, working directory and spec cannot select an authority. The owner commits `.lcb-policy.json` with SSH allowed-signers entries in `approvers`. Verification reads policy and checker pins from the same authority commit. Removing the tag or committing a key withdrawal revokes approval for every operational command.

Under one Linux uid, lcb cannot distinguish the owner from an agent with the owner's privileges. This approval prevents mistakes by an honest agent. An agent able to read an unencrypted private key, use an unlocked signer, replace installed code or rewrite the authority can act as the owner. Use a dedicated approval key. Refuse approval if an approver key is listed by `ssh-add -L` on the inherited socket, or matches a visible Git `user.signingkey` in the authority, the target or effective Git configuration. An unset or empty SSH_AUTH_SOCK, or a reachable agent with no identities, permits verification. An inherited socket that cannot be inspected refuses approval. Report effective-user writability as booleans `authority_writable` (authority, Git storage and provisioning files) and `installation_writable` (installation, controller, schema and profile paths). Both fields describe current filesystem permissions. Either value permits execution when the approval and checker checks pass. Return them on successful spec-check and on check, initialized-baseline and release reports. Slice keeps the bare plan shape.

The owner independently reviews the installed checker files and commits `observer-pins.json` in the authority. It is one JSON object mapping basenames to lowercase hex SHA-256 of the exact file bytes. For check, pin `observer.py` in `profiles/cli-json-v1/`, `project_spec.schema.json` in `schemas/` and these `scripts/lib/` modules — `release.py`, `project.py`, `project_cli.py`, `project_spec.py`, `schema_check.py`, `findings.py`, `git_ops.py`, `approval.py`, `policy.py` and `sandbox.py`. Init and accept additionally require `project_seed.py`. U2 alone can issue and verify a request without an installed observer. For every execution, validate all required pins, including on the first acceptance with no prior receipt. Execute the verified observer bytes held in memory. A dirty pin file cannot authorize an update. Verification assumes a trusted running controller. Provision new reviewed digests by commit when upgrading the installation.

1. Run `lcb project spec-check --spec F` to receive the request. The owner independently computes the ID from a private copy of the exact reviewed file. Compare it with the request ID.
2. Sign an annotated SSH tag in the authority with first line exactly `lcb-approve <id>`. A local invocation is `git -C "$authority" -c gpg.format=ssh -c user.signingkey="$key" tag -s -m "$message" "$tag"`. The per-invocation setting permits use of the dedicated key without making it the configured commit signer.
3. Use `project spec-check --spec F --require-approval` to inspect the signature. Each operational command verifies it again. The project identity binds the request ID and the verified SSH key fingerprint. The tag name is already part of the signed bytes. Record the tag object and authority commit as evidence. Re-signing the same bytes with the same key preserves the baseline and receipt comparison. Changing the signer or the bytes changes identity.

## Command results

| Invocation | Successful operation | Refusals and evidence |
|---|---|---|
| `project spec-check --spec F` | Exit 0 with structural signing request. Add `--require-approval` for an authenticated result. | Invalid structure exits 2. An unverifiable approval exits 3 `approval_invalid`. Existing repository-safety checks retain their own codes. |
| `project check --spec F [--ref R]` | Exit 0 `green` for the complete committed snapshot. Default ref is HEAD. | Exit 3 `red` for observed differences, 3 `invalid_artifact` for an unusable artifact, 5 `infrastructure_error` for an unusable observer or environment. |
| `project init --spec F` | Exit **3** `red` with `initialized=true` for a successfully published failing baseline. | No write for missing approval. No base or HEAD publication for incomplete RED, infrastructure or artifact failure. For an existing conflicting target, preserve the owner's contents. |
| `project slice --spec F` | Exit 0 with an ordinary manual-run plan as its entire output. | Structural or signature refusals occur before a plan is emitted. |
| `project accept --spec F [--ref R] [--receipt P]` | Exit 0 `accepted` with a schema-1.0 release receipt. | Exit 3 `partial` on a mismatched base, protected input, re-observation or receipt. Invalid arguments or approval can refuse before a receipt exists. An infrastructure failure returns 5 with a partial receipt. A reviewed checker upgrade is visible in `receipt_comparison`. |

| Condition | Exit and public fields |
|---|---|
| Approval or authority failure | 3 `approval_invalid` for a missing, symlinked or gitfile authority, symlinks at `.git/HEAD`, `.git/refs`, `.git/refs/heads`, `.git/refs/tags`, `.git/packed-refs` or `.git/objects`, or in any component of the ref paths used by HEAD or the declared tag, missing/wrong signature, exposed or reused key. Preserve native `unsafe_git_config`, `unexpected_commondir`, `unsupported_ref_storage` and policy-read errors where applicable. |
| Invalid release arguments | 2 `invalid_release_ref`, `invalid_project_seed` or `invalid_release_receipt`. Read at most 1 MiB of receipt JSON. |
| Check or init cannot use the snapshot | 3 `invalid_artifact` with reason `missing_entrypoint`, `build_failed`, `invalid_snapshot_path`, `unsupported_snapshot_entry` or `unsupported_snapshot_link`. |
| Observation cannot complete | 5 `infrastructure_error` with reason `observer_pin_mismatch`, `missing_checker:<basename>`, `observer_unavailable`, `runner_unavailable`, `isolation_unavailable`, `invalid_observation`, `timeout`, `output_limit` or `abnormal_exit`. A signal, an exit of 126 or greater or inconsistent child status is abnormal. |
| Check versus init envelopes | Check returns `status`, `reason` and empty `checks` for the two preceding failures. Init returns `code` equal to that status and the report in `details`. For `invalid_red_baseline`, `details.claims` names the claims without a failing positive step. |
| Init target or concurrent ref publication | 3 `nested_project` or `project_not_empty` for ineligible targets. Losing the initial compare-and-swap returns 1 `git_error` and preserves the winning ref and unpublished HEAD. |
| Behavior evidence | Each observation contains `exit` and either `expect`/`value` or `invalid_json_sha256`, the SHA-256 of nonempty malformed stdout. |
| Release problems and comparison | `protected_input_changed:<path>`, `unrelated_project_base`, `project_base_moved`, `ref_moved`, `behavior_mismatch`, an observation failure reason, `incomplete_oracle` or `receipt_mismatch`. `receipt_comparison.changed_results` lists differing claim IDs. `changed_inputs` names differing top-level fields, including `artifact`, `inputs`, `checker_files`, `checker_sha256`, `observation` and `verdict` for an earlier partial verdict. |

Each `--spec` input is mutually exclusive with the corresponding legacy `--brief`. The fixed selector for wave `ID` is `python3 -B -m unittest discover -s tests -p test_wave_ID.py`, passed as an argv vector. The source document, schema and arguments cannot supply an executable verifier. The subject application is untrusted. The public tests are for the developer's local verification and the released snapshot is evaluated independently by the installed controller.

## Unit contracts

### P9.U1 — Recheck both project writers under the target lock

**Dependencies.** Independent. **May touch.** `scripts/lib/project.py` and `scripts/lib/build.py`. The existing entry-point guards in `scripts/lcb.py` stay in effect.

Both writers detect an enclosing Git worktree whenever its root is a strict ancestor of the target, including missing, existing empty and existing occupied directories. For legacy `project init --brief` this deliberately changes the existing nested-directory JSON code from `project_not_empty` to `nested_project`. A standalone occupied directory retains `project_not_empty`. A repository whose root equals the target receives the normal eligibility checks, even if physically nested. Refuse with exit 3 `nested_project` and preserve every component of the requested path. Acquire the target directory lock before acting on a repository that appeared after entry-point preflight. If a Git directory now exists, run the existing safe-config, Git-directory identity and files-ref-storage checks against that exact target before bootstrap, existing-run lookup or provider contact. Preserve their own refusal codes. An ordinary standalone directory or eligible unborn repository remains a valid target. An interrupted initialization still uses the project's private base.

Acceptance synchronizes Git initialization at acquisition of the directory lock and checks the public refusal for an invalid config, commondir or reftable. It records coordinator calls and inspects the untouched target. The existing-directory cases compare filenames and contents before and after refusal.

**Existing evidence.** FOLLOWUPS 147 and 168. Entry-point preflight is at `scripts/lcb.py:150`. Bootstrap and the two existing lock sites are at `scripts/lib/project.py:188`, `scripts/lib/project.py:429` and `scripts/lib/build.py:346`.

**Acceptance.** `test_u1_project_preconditions.py`. See `docs/drafts/phase9/unit-u1.md` and `docs/drafts/phase9/p9u1-prototype.diff`.

### P9.U2 — Validate the agent draft and verify the owner's approval

**Dependencies.** Independent. U3 and U5 consume this protocol. **May touch.** `schemas/project_spec.schema.json`, `scripts/lib/project_spec.py`, project command registration in `scripts/lib/project.py`, `scripts/lib/approval.py` for opt-in exact-line and fingerprint verification, and the expected schema filenames in `tests/unit/test_git_ops.py:358`. Add the new schema to that exact-set assertion. The repository-wide schema registry indexes documents by `$id` at `tests/unit/test_triage.py:20`. Assign `https://lcb.local/schemas/project_spec.schema.json` to the new schema.

Add read-only `project spec-check --spec FILE [--require-approval]`. Apply the v2 grammar and cross-row rules in the phase specification. On a valid document return exit 0, `profile`, `approval_request` and `approval`. In request mode the last field is null, even when a matching tag already exists. With `--require-approval` it contains `tag`, `id`, `signer_fingerprint` (OpenSSH `SHA256:<base64-without-padding>` format), `tag_object` and `authority_commit`. Legacy callers retain their existing approval record. Invalid agent input exits 2 `invalid_project_spec` without a signing request. Run the structural checks before checking a signature.

The request ID is lowercase SHA-256 over the ASCII domain separator `lcb-project-spec-v2`, one zero byte and the exact UTF-8 input bytes, including whitespace. The spec names its prospective tag. The first line of the signed annotated tag message must be `lcb-approve <id>`. Use the existing SSH tag verifier with the approvers in the committed policy of the owner's fixed installation repository. An absent authority, missing tag, wrong key, modified document or revoked signer cannot authorize an operation. Check symbolic ref chains through regular filesystem components before resolving the authority revision and tag. Valid packed refs and a detached authority HEAD remain eligible. A dirty policy file cannot change the authorized keys. The returned object ID identifies the signature checked on this call.

Acceptance exercises real temporary Ed25519 keys, signed annotated tags, tag removal and committed key withdrawal. The structurally valid positive-only multiplication example still needs an owner decision. A machine can check the quotation and cases while an owner judges whether the cases cover the quotation.

**Existing evidence.** `scripts/lib/approval.py:192`, `scripts/lib/approval.py:201` and `scripts/lib/approval.py:235` check the message and SSH signature. `scripts/lib/policy.py:56` reads a policy from a commit. `scripts/lib/git_ops.py:1027` bounds argument-file reads. The installed schema vocabulary and strict decoder are at `scripts/lib/schema_check.py:13` and `scripts/lib/schema_check.py:272`.

**Acceptance.** `test_u2_project_spec.py`. See `docs/drafts/phase9/unit-u2.md` and `docs/drafts/phase9/p9u2-prototype.diff`.

### P9.U3 — Observe the behavior of a pinned CLI

**Dependencies.** U2. **May touch.** `scripts/lib/project_cli.py`, `profiles/cli-json-v1/observer.py`, `scripts/lib/project.py` and the new resource entry in `scripts/lib/pack.py`.

Add `project check --spec FILE [--ref COMMIT]`, with HEAD as the default. Verify approval, resolve the ref to a commit and export its blobs. Require a regular Python entry point in the snapshot. Compile every regular Python source in the exported tree before judging behavior, including sibling modules. Load the installed observer in the host controller. Start each invocation of the application in its own Linux bubblewrap namespace, with a read-only source snapshot, private runtime temporary directory and writable case directory. State in that directory survives fresh processes of one case. Start each other case with an empty directory. The CLI may import its committed sibling modules. Keep expected observations and judgment in the host controller.

Use a five-second invocation timeout and cap stdout alone at 65,536 bytes. Case-state files can exceed that size. Run the subject with the system Python `-I -S -B`, working directory `/state`, stdin from `/dev/null` and fixed PATH, HOME and LC_ALL (`/usr/bin:/bin`, `/tmp` and `C.UTF-8`). Collect the child exit from bubblewrap's status channel and read stdout independently. Compare exact exit and the requested stdout representation. Distinguish empty bytes, malformed JSON, JSON null, JSON booleans and numbers. Ignore stderr as an oracle. Produce an ordered row per claim with `positive`, `counterexample`, per-step `passed` and observed data, plus the claim verdict. Fully observed mismatches give exit 3 `red`. All matches give 0 `green`. Invalid snapshot, missing entry point or failed compilation gives 3 `invalid_artifact`. Unavailable sandbox, unavailable checker, malformed sampler result, timed-out invocation, excessive output and abnormal termination give 5 `infrastructure_error`. Operational failures have no claim evidence that counts as RED. An exception loading the pinned observer gives `observer_unavailable`. An exception raised by its `observe` call gives `invalid_observation`. Both produce exit 5 with empty checks.

Close FOLLOWUPS 140 in the existing records route. A present bubblewrap binary that cannot create its namespace must yield the reason `isolation_unavailable`. Preserve the existing release envelope on the records route. Acceptance runs the packed profile against catalogue and arithmetic fixtures, repeats from a clean commit while the worktree is dirty, changes a sign or ordering rule, exercises a sibling import, and controls the failure classifications.

**Existing evidence.** `scripts/lib/findings.py:113` exports the Git tree, `scripts/lib/findings.py:156` probes the actual namespace and `scripts/lib/findings.py:178` constructs its mounts. `scripts/lib/project.py:357` owns the older records check. `scripts/lib/pack.py:1222` specifies which executable profile resources ship.

**Acceptance.** `test_u3_cli_observer.py`. See `docs/drafts/phase9/unit-u3.md` and `docs/drafts/phase9/p9u3-prototype.diff`.

### P9.U4 — Publish a signed project baseline with a positive RED for every claim

**Dependencies.** U1, U2 and U3. **May touch.** `scripts/lib/project.py` and new `scripts/lib/project_seed.py`.

Add `project init --spec FILE` as an alternative to the required legacy brief. Verify the exact bytes and installation-local signature before creating the target. Construct the initial tree from a runnable placeholder, `project/contract.json` containing the parsed spec and stable approval fields `{tag,id,signer_fingerprint}`, `.lcb-policy.json` and one locked unittest module per named wave. Use fixed generator code. Each public module exercises every positive case and counterexample assigned to that wave. Cases assigned to other waves are excluded. The policy sets both `verify_commands` and `ci_commands` to the fixed selectors, lists each wave module in `locked_tests` and protects `project/contract.json`. The runnable placeholder exits zero with empty stdout. The generated unittest reports an assertion failure on mismatched or malformed stdout and uses the same strict JSON semantics as U3.

Prepare a deterministic Git commit. Run U3 against that commit before publishing the private base or HEAD. For each claim require at least one mismatching positive step. A failed counterexample alone cannot establish this. Return 3 `invalid_red_baseline` with the offending claim IDs if any positive case already passes in full. Propagate setup and artifact refusals without publication. On a genuine all-claim RED, publish the private base and branch and return exit 3 with `initialized=true`, `status=red`, commit, verified approval and per-claim observations. The nonzero exit describes the initial test result.

The private base uses compare-and-swap. A prepublication failure may leave an initialized Git directory and unreachable objects. Without a competing publisher, HEAD and the project base remain unset. After a CAS loss the competing base remains intact. This includes a competing write that commits during the final baseline observation and releases its ref lock before publication. On interruption after private publication, recovery must finish the same commit without overwriting unrelated contents. Repeating a successful initialization against the pristine baseline returns the same commit and behavioral results. Its approval evidence identifies the tag verified on that call, including after same-key re-signing. Use the existing test-only crash protocol with points `project_before_base` and `project_after_base`. Acceptance interrupts each side of the private ref write and checks the ref, HEAD, index or file contents as appropriate.

**Existing evidence.** `scripts/lib/project.py:188` prepares objects, `scripts/lib/project.py:255` publishes the private ref and `scripts/lib/project.py:433` runs the legacy check after bootstrap. P5 already tests recovery in `tests/acceptance/phase5/test_u1_project.py:153`.

**Acceptance.** `test_u4_cli_baseline.py`. See `docs/drafts/phase9/unit-u4.md` and `docs/drafts/phase9/p9u4-prototype.diff`.

### P9.U5 — Compile approved waves into an ordinary manual run

**Dependencies.** U2. The unit test supplies its own project policy and public test files. **May touch.** `scripts/lib/project_spec.py`.

Add `project slice --spec FILE`. Validate structure, wave ownership, dependencies and the signature. Emit one bare JSON plan which can be saved directly as the input to `run start --plan`. Set `goal` to the source text, `mode` to `build` and `budget` to the number of tasks. Emit only `id`, `depends_on` and `verify` per task. Order waves by dependency layers, sorting IDs lexically within each layer. Sort each dependency list. Use the fixed unittest selector for the wave. All output is deterministic for the same approved input.

Exactly one declared wave owns each claim. Every wave owns at least one claim and declares one to ten distinct flat Python implementation paths. Multiple waves may name the same path. An unknown dependency, duplicate dependency, missing owner, duplicate ID, duplicate path or cycle exits 2 before issuing a plan. The declaration cap concerns intended work. The phase-8 CI gate remains responsible for actual changed paths.

Acceptance covers the ten-path boundary, rejects eleven and drives a real two-wave run with the emitted file, claim tokens, committed trailers, local verification and host integration. The later test still fails during the first wave. For independent waves `a` and `c` and a wave `b` depending on `a`, the published order is `a, c, b`.

**Existing evidence.** `scripts/lib/run.py:117` validates the plan. `scripts/lib/run.py:148` restricts manual task members and `scripts/lib/run.py:325` computes the next transition. The existing CI path cap is in `scripts/lib/guard.py:1140`.

**Acceptance.** `test_u5_project_slice.py`. See `docs/drafts/phase9/unit-u5.md` and `docs/drafts/phase9/p9u5-prototype.diff`.

### P9.U6 — Replay release behavior against the approved base

**Dependencies.** U3 and U4 for the command. U5 is also needed for the end-to-end acceptance file. **May touch.** `scripts/lib/release.py`. U2 supplies signature identity, U3 supplies verified checker digests and U4 supplies the stable contract generator. The existing `release_receipt.schema.json` format accommodates this route.

Add `project accept --spec FILE [--ref REF] [--receipt RECEIPT]`. Read and verify the spec against the current installation authority. Resolve the requested commit, require descent from the private project base, regenerate the expected contract, policy and public-test blobs and compare their Git modes and object IDs in both base and candidate. Check every protected input before executing the subject. The private base must be an initial root commit. Compare the stable approval identity in the regenerated contract. Return the verified tag object and authority commit separately in `approval_evidence`.

Run the installed observer against the pinned artifact. Emit a schema-1.0 release receipt with route `project`, artifact commit and tree, base, spec ID, approval record, checker hashes, replay command, per-claim requirement and observation digests, outcomes and problems. Recheck the requested ref and private base at publication, after the final sample returns. Report `ref_moved` and `project_base_moved` for changes to the respective ref. Exit 0 `accepted` only for complete green observations and an exact replay when a previous receipt was provided. A completed mismatch returns 3 `partial` with the affected paths, claims or inputs. An observer infrastructure failure returns 5 with a schema-valid `partial` receipt, the observation failure reason and `incomplete_oracle` when claim results are missing. The per-claim digests cover the entire approved claim and its observed check row respectively. Use SHA-256 of UTF-8 JSON with sorted object keys, compact separators, literal Unicode and finite numbers, as in `scripts/lib/release.py:20`. Individual checker files use their byte digests. The deterministic profile takes no seed. Compare the signer fingerprint with the earlier receipt. A new tag object from the same key over the same bytes is evidence only.

Acceptance takes both domains through independent initialization, slicing, a still-RED intermediate commit, two manual integrations, acceptance and receipt replay. A dirty working file cannot change replay of the committed artifact. A committed behavior change changes results, and changes to a locked test, policy or contract prevent acceptance even when the CLI works. An unrelated root commit, a missing installed observer, and a changed checker digest on replay are separate controls.

**Existing evidence.** `scripts/lib/release.py:48` compares prior receipts, `scripts/lib/release.py:70` pins artifact and checker and `scripts/lib/release.py:87` checks the ref again. Required fields and per-result digests are in `schemas/release_receipt.schema.json:6` and `schemas/release_receipt.schema.json:19`.

**Acceptance.** `test_u6_cli_release.py`. See `docs/drafts/phase9/unit-u6.md` and `docs/drafts/phase9/p9u6-prototype.diff`.

### P9.U7 — Make the guard recursion refusal contractual

**Dependencies.** Independent. May land first. **May touch.** The weakened-tests paragraph in `scripts/lib/README.md`. The shipped guard implementation already produces the required result.

When a changed Python test copy raises `RecursionError` during AST construction or during traversal, the CLI and CI guard must exit 3 with `code=test_audit_failed` and identify the audit base in `details.base`. Stop hooks retain their transport conventions. Antigravity `hook-stop` returns exit 0 and `decision=continue`. Claude, ZCode and OpenCode Stop return exit 0 and `decision=block` on the initial failing stop. The reason must explain that the changed test nests too deeply. If the audit again raises `test_audit_failed`, repeated Claude Stop returns exit 0 and `decision=block`. The agent can simplify its change while preserving the assertions or revert its own change. A problem in the base copy can require the owner. After correction, with all other checks clear, Claude returns `{}`. On repeat ZCode returns `{}`, and OpenCode and Antigravity return `decision=allow`, all with exit 0.

Use a benign changed test and inject the exception separately at parsing that copy and walking its test function. Assert the intended stage actually ran. Exercise CLI, CI and four Stop adapters through the guard command. Document the initial and repeated replies for each adapter in the internal library README. On the base revision the twelve behavior cases already pass. The documentation case supplies the RED for this contract-only unit.

**Existing evidence.** FOLLOWUPS 177, shipped in `dce1d1c`. `scripts/lib/weakened_tests.py:387` preserves parser recursion and `scripts/lib/weakened_tests.py:645` translates it. The Stop adapters handle the error at `scripts/lib/guard.py:1666`, `scripts/lib/guard.py:1991` and `scripts/lib/guard.py:2223`.

**Acceptance.** `test_u7_audit_recursion.py`. See `docs/drafts/phase9/unit-u7.md` and `docs/drafts/phase9/p9u7-prototype.diff`.

## Evidence for the whole phase

Round 4 was measured against unchanged code at `cb63057` with the revised draft tests. Tests were exercised from `tests/acceptance/phase9/`, the proposed frozen layout. The U2–U6 installation fixture builds a real `pack --target bare` bundle with its own throwaway approval repository and keys. Both application domains run on the local Linux/bubblewrap host. The tests do not use the workstation owner's identity.

| Unit | Collected | Base failed | Base passed | Prototype passed | Added / removed lines |
|---|---:|---:|---:|---:|---:|
| U1 | 11 | 8 | 3 | 11 | +31 / −20 |
| U2 | 86 | 86 | 0 | 86 | +445 / −4 |
| U3 | 38 | 38 | 0 | 38 | +206 / −2 |
| U4 | 21 | 21 | 0 | 21 | +104 / −4 |
| U5 | 14 | 14 | 0 | 14 | +12 / −0 |
| U6 | 22 | 22 | 0 | 22 | +72 / −1 |
| U7 | 13 | 1 | 12 | 13 | +9 / −0 |
| **Total** | **205** | **190** | **15** | **205** | |

Three U1 controls already pass on the base: an occupied standalone directory and the commondir refusal for both writers. The remaining U1–U6 failures exercise new commands, preconditions and the records isolation diagnostic. U7 already had working recursion handling and an internal description of the named refusal. Twelve behavior cases therefore pass at the base. Its new documentation control checks the mapping to the four public Stop protocols. In a separate clone an intentionally changed refusal code (`internal_error`) caused exactly **4 failures and 9 passes in 13 collected cases**. Both CLI and CI controls failed for each of the two stages. No skips in these acceptance or mutation counts.

**Sensitivity of the revised tests.** Each run below uses the revised acceptance cases in a separate clone. The U4 losing publisher and U6 receipt tests pause the last real sample after the subject exits. The competing writer commits its ref and releases its Git lock before allowing the observer to return.

| Control | Result |
|---|---|
| Restore the earlier observer exception handlers | 4 of 4 failed, covering load, two sampling exceptions and the partial receipt |
| Run the seven authority-layout and linked-installation cases on the U2 prototype from `fb42518` | 5 failed. Four HEAD or branch symlinks were accepted and the structural request failed with `foreign_git_dir`. The tag-directory symlink and packed/detached positive controls passed |
| Publish the base by unconditional write | 1 of 1 failed because the winner's commit was replaced |
| Generate wave modules with only positive examples | 2 of 3 failed, one per wave with a broken counterexample. The correct application passed |
| Select the next ready wave greedily | 1 of 1 failed on `a, b, c` in place of `a, c, b` |

**Regression result.** All 2,394 tests passed together in the proposed frozen layout. Ruff passed. Strict validation found zero errors and warnings across four skills, 33 scripts and 19 adapters. The draft-only clone validated the original 30 scripts. The regression suite includes legacy records init, build, recovery, signature verification and release receipts. The Stop hook returned 0 in the draft-only checkout. In the simulated move it returned 2 because the current `spec-frozen` tag protects `tests/acceptance/`.

**Reproduction.** Use a standalone clone and the pinned development tools, create a disposable HOME and place the pytest basetemp outside HOME on disk. Copy the entire draft acceptance directory to `tests/acceptance/phase9/` in the clone. Run `python3 -m pytest -q -p no:cacheprovider --basetemp=<short-on-disk-path> tests/acceptance/phase9`. Apply the seven diffs with `git apply` in numerical order and repeat. The individual runs use U1 alone, U2 alone, U2+U3, U1–U4, U2+U5, U1–U6 and U7 alone respectively. Ruff and strict repository validation also run in the standalone clone. For the draft-only Stop hook, set `TMPDIR` to a short on-disk directory and leave `PYTEST_ADDOPTS` unset so nested pytest invocations allocate independent basetemps. The tests use actual Git refs, SSH signatures, bubblewrap subprocesses and release receipts. Parser/walker recursion and interruption at publication use deterministic test instrumentation.

**Changes from the outline.** U2 owns graph validation and the selector because both initialization and slicing need them. U4 keeps test generation and RED publication in a new `project_seed.py`, which the existing library packaging rule includes at `scripts/lib/pack.py:1212`. U3 runs the sampler on the host and only the subject in the namespace so that the process cannot supply its own verdict. The two-domain tests cover this arrangement in a packed installation.

**Freeze layout.** Move `docs/drafts/phase-9.md` to `docs/specs/phase-9.md` and the whole `docs/drafts/acceptance/phase9/` directory to `tests/acceptance/phase9/` under owner control. Unit notes and prototype diffs remain in `docs/drafts/phase9/`. The separate-account hardening entry prepared in `followups-triage.md` transfers to `docs/FOLLOWUPS.md` at the owner’s freeze. The two small scheduling exceptions are U5, which reuses validation already required by U2, and U7, which documents shipped behavior.

## Deliberately not in phase 9

| Deferred work | Proposed destination and reason |
|---|---|
| Autonomous builds and tool-driven workers in worktrees | Alongside planned phase 11. Provider tools, permissions, interrupted edits and resumable ownership need their own qualification. In phase 9 a developer commits each wave. |
| Three-topology acceptance | Two follow-on profile units after U6. An HTTP service with a real DB needs readiness, durable migration and restart checks. A worker needs an observable acknowledgement and a repeated-delivery check. Qualify each before claiming three topologies. Library and browser-app observers also need separate interfaces. |
| Automatic Statement Alignment and independent semantic review | Alongside planned phase 10. The owner judges whether quotes, assumptions, missing cases and examples capture the brief. A valid signature proves approval of bytes. Establishing semantic coverage requires separate evidence. |
| Distribution across hosts and blind, repeated qualification | Planned phases 12 and 13 respectively. This exit uses a trusted Linux installation, system Python, bubblewrap with a working status channel, Git and ssh-keygen. |
| Reworking the hosted records builder and prior receipts | Preserve the two hosted records waves and existing checkpoints. See `scripts/lib/build.py:33`, `scripts/lib/build.py:76` and `schemas/run.schema.json:102`. Revisit hosted migration when a second hosted route is ready. |

## Human checks for the exit

1. **Owner judgment and signature.** On a separately controlled Linux installation provision a real authority and use an owner key. Have the agent present the original multiplication brief and a structurally valid matrix containing only positive inputs. Inspect the quote “Multiply all integers.” Withhold the signature and record the reason. Confirm `spec-check` returns a request, and `init --spec` refuses without creating its target. After adding a negative product case, keep the exact reviewed bytes in an owner-controlled file. Compute `python3 -c 'import hashlib, pathlib, sys; print(hashlib.sha256(b"lcb-project-spec-v2\0" + pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())' "$reviewed"` on the owner side. Compare this value to the request, construct the message from the independently computed ID and sign with the dedicated key. Record request ID and verified tag object. Repeat with a one-byte edit and confirm refusal before target creation.
2. **Two projects from empty directories.** Use separate fresh targets for the catalogue and arithmetic specs. Record each all-claim RED baseline and inspect the generated locked modules. Save `project slice --spec F` to a plan file, run `run start --plan PLAN`, and take a claim with `run resume --worker NAME`. Implement only the first wave, commit with its `LCB-Wave: TOKEN` trailer, run its declared `verify -- ...` and integrate with `run resume --token TOKEN`. Record that the full observer still sees the second wave's missing behavior. Complete wave two in the same way.
3. **Receipt and independent replay.** Save `project accept --spec F --ref HEAD` for each completed project. Replay with `--ref <recorded commit> --receipt FILE` in the same provisioned installation. Record the commit, tree, approval ID, checker digest, counted claims and empty comparison. Commit a change that removes sorting or changes the sign of a product, and record the affected claim and partial verdict. Do not alter the previously accepted commit.
4. The measured automation uses ephemeral test owners and fixture programs. Real owner review, protection of the deployed installation and operation under the owner's actual account remain human exit evidence. Record the chosen filesystem permissions and the identities that can change the authority. A preapproved spec is portable between targets inside that trust domain.

## Decisions (owner)

All decisions below are dated **7 December 2026**, including the follow-up about the trust root. Source: the owner's round-1 answers, the subsequent installation-trust decision, and the owner's answers recorded in the two round-3 review inputs.

1. **Phase exit.** One Linux/Python CLI topology, two genuinely different domains and manual implementation.
2. **Requirements and approval.** The agent drafts source text, exact quotes, examples, counterexamples, assumptions and closed decisions. The owner explicitly approves the exact document. Check the existing SSH-signed approval and use a fixed installed observer. Owner follow-up approved a separate, owner-controlled `project-approvals` Git repository inside the trusted installation. The empty target has neither policy nor tags of its own. Answers A–C fix the installation authority, same-uid limits, dedicated key, inherited-agent refusal, committed checker pins, writability diagnostics and request-ID-plus-signer identity described above.
3. **Compatibility.** Use opt-in `--spec` with the separate `cli-json-v1` profile. Preserve records invocations, historical receipts and hosted checkpoints, with the explicit U1 nested-directory refusal change.
4. **Bootstrap and errors.** Address FOLLOWUPS 147/168 in U1 and 140 in U3. Require an observed behavioral RED for each claim before base publication. Qualify on Linux with working bubblewrap.
5. **Waves.** The approved document declares dependencies and exactly one owning wave per claim. Use one locked unittest module per wave and at most ten declared implementation paths per wave. Use the existing manual journal and actual-change CI rule.
6. **Release and qualification.** Replay all pinned claims from the committed artifact. During the exit exercise the owner rejects the deliberately narrowed arithmetic matrix. Autonomous builds, three-topology qualification and automatic Statement Alignment move to the destinations above.
7. **FOLLOWUPS 177.** Add an independent unit for the shipped exit 3 `test_audit_failed` on parse-time or walk-time recursion. Keep Claude fail-closed on a repeated audit failure and preserve the three other adapters’ repeat replies. The unit can land before U1. The prototype adds no lines to `guard.py`.
