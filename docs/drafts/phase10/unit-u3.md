# P10.U3 — Phase 9 CLI, approval, seed & release hardening

Round 2 draft for owner review. Read the shared contracts and owner decisions (8 December 2026) in `docs/drafts/phase-10.md`. Repository evidence below refers to `aa3f783`.

**Dependencies.** Independent. Precondition before any future edit to `scripts/lib/schema_check.py` or additional greenfield topologies. `P10.U5` (via `scripts/lib/project.py`) and `P10.U7` (via `scripts/lib/release.py`) order cleanly after `P10.U3`.

**May touch.** `scripts/lib/project_seed.py`, `scripts/lib/project_spec.py`, `scripts/lib/project_cli.py`, `scripts/lib/project.py`, `profiles/cli-json-v1/observer.py`, `scripts/lib/release.py`, and `scripts/lib/approval.py`. Adds `+0` lines to `scripts/lib/guard.py` (`2,433` lines untouched).

## Contract

1. **Decouple baseline test generation from `schema_check.py` (`L193`).** Replace `inspect.getsource(schema_check.*)` in `scripts/lib/project_seed.py` with a pinned, self-contained `STRICT_JSON_DECODER` constant preserving identical strict JSON semantics (UTF-8, no BOM, depth `<= 64`, signed 64-bit integers, finite doubles, no duplicate keys, no lone surrogates) and byte-for-byte parity with `aa3f783`'s generated public test decoder. Reviewed edits or comments in `scripts/lib/schema_check.py` never alter generated wave test blobs or trigger false `protected_input_changed` during `project accept --spec` on older baselines; the checker upgrade surfaces only in `receipt_comparison` when replaying an earlier receipt.
2. **Schema pin and corruption handling (`F1`).** Separate loading `schemas/project_spec.schema.json` from user JSON decoding in `scripts/lib/project_spec.py`. Missing or unreadable `SCHEMA` (`OSError`) exits **5** `infrastructure_error` (`missing_checker:project_spec.schema.json`); invalid JSON or invalid schema (`ValueError`/`SchemaError`) exits **5** `infrastructure_error` (`observer_pin_mismatch`). Operational commands (`check`, `init`, `accept`) pass `verify_schema_pin=True` so a valid-JSON replacement of `SCHEMA` is also caught against committed `observer-pins.json` before `validate()` runs. Preserve command envelopes: `check` emits top-level `status`/`reason`/`checks` with exit 5; `init` emits `code="infrastructure_error"` with `details` and creates no target; `accept` emits a schema-1.0 `partial` receipt with exit 5, `results={}`, `observation`, and `incomplete_oracle`.
3. **Authority directory ordering and `dedicated_keys` hardening (`F3`, `L189`).** In `scripts/lib/project_spec.py`, verify that `AUTHORITY/.git` contains regular `HEAD`, `objects/` and `refs/` entries and satisfies `git_dirs(AUTHORITY) == (AUTHORITY, admin, admin)` before calling `require_safe_git_config(AUTHORITY)`, so an empty `AUTHORITY/.git` inside an unrecorded linked worktree returns exit **3** `approval_invalid` rather than leaking `foreign_git_dir` while a real authority with broken config retains native `unsafe_git_config`. In `dedicated_keys`, resolve relative `user.signingkey` paths against both `Path.cwd()` (Git's working-directory resolution) and `root`, fail closed with exit **3** `approval_invalid` when `ssh-keygen` is unavailable or `ssh-keygen -lf` exits 0 with empty or `< 2`-token output (never `IndexError` exit 1), and inspect every output line against approver fingerprints.
4. **CLI observer, pin validation, symlink skip and `--seed` refusal (`L190`, `L191`, `F2`).**
   - Refuse `--seed` on `project check --spec` with exit **2** `invalid_project_seed` (matching `release.py`).
   - Read `observer-pins.json` via `git cat-file blob <revision>:observer-pins.json` and validate strictly: non-empty JSON object, every key in the known 13-checker basename set (`checker_paths(seed=True)`), every value matching `^[0-9a-f]{64}$`. Any stray key, non-hex/uppercase/short value, duplicate key or non-blob entry yields exit **5** `observer_pin_mismatch`.
   - Add `and not path.is_symlink()` to snapshot `*.py` compilation (`project_cli.py`) so committed in-snapshot relative symlinks such as `alias.py -> data.txt` do not trigger false `build_failed`.
5. **Observer status channel and deadline EOF (`L192`).** In `profiles/cli-json-v1/observer.py`, classify bwrap status JSON containing `"child-pid"` without `"exit-code"` as `abnormal_exit` (retaining `isolation_unavailable` for empty/unparseable status without `"child-pid"`). In `capture()`, allow an already-arrived stdout EOF at the 5 s deadline to finish cleanly via a non-blocking poll without extending the deadline for unread data or a still-running child.
6. **Release single-pass hashing, non-root base short-circuit and post-check base-ref corruption (`L195`, `F4`).** In `scripts/lib/release.py`, pass `verify_pins` digests directly into `_base(..., checker_digests=digests)` so `_accept_spec` hashes checker files once instead of re-reading them. Set `base_ok = False` on a non-root `BASE_REF` (`len(base_info) != 1`) so `project_seed.files()` is skipped. Wrap the post-check `project_base(root)` verification so repacking `BASE_REF` into `packed-refs`, corrupting/symlinking it, or replacing it with legacy `refs/lcb/project-base` records `project_base_moved` and emits a schema-valid `partial` receipt (exit **3**) rather than aborting without a receipt.
7. **Raw-bytes first-line parity on legacy approvals (`L188`, Owner Decision 5b) and P9.U1 error polish (`L184–L185`, Owner Decision 5c).**
   - `scripts/lib/approval.py` reads the tag object once with `binary_output=True` and checks byte-for-byte first-line parity (`lcb-approve <expected_id>`) in `_check_message` for both legacy and project approvals (rejecting raw `\r`, CRLF, and surrounding whitespace). Verified against all 278 existing legacy/CI approval tests (`tests/unit/test_approval.py`, `tests/unit/test_ci_approval.py`, `phase0/test_u6_approval.py`, `phase1/test_u6_ci_approval.py`, `phase8/test_u3_weakened_test.py`) plus all 220 frozen `tests/acceptance/phase9/` tests: **0 breakages**.
   - In `scripts/lib/project.py`, `locked_target` checks `not existing.is_dir()` (walking up with `os.path.lexists`) so a regular-file or dangling-symlink ancestor outside any repo returns exit **3** `project_not_empty` instead of exit 1 `internal_error` (`L184`), and `_bootstrap` delegates nested checks to `_require_standalone` so nested locations return `nested_project` (`L185`).
   - Acceptance also pins the two Phase 9 frozen-test coverage gaps (`M5a` raw `\r` signed tag line and `M8` simultaneous `"error"`+`exit`+`raw` observer return).

## Evidence and acceptance

Pre-phase code references at `aa3f783`: `scripts/lib/project_seed.py:47-53`, `scripts/lib/project_spec.py:70,160,168,199-214`, `scripts/lib/project_cli.py:23-42,67-73,110,137-144`, `scripts/lib/project.py:207-236,471`, `profiles/cli-json-v1/observer.py:12-57`, `scripts/lib/release.py:70-84,120-146,174-175`, and `scripts/lib/approval.py:193-199,252-264`. Closes `FOLLOWUPS.md` lines `L184, L185, L188, L189, L190, L191, L192, L193, L195` and Phase 9 audit findings `F1–F4` (`gemini-review-phase9-922517f.md`).

Acceptance file: `docs/drafts/acceptance/phase10/test_u3_p9_hardening.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 32 failed, 3 passed, 0 skipped |
| With `p10u3-prototype.diff` | 35 passed, 0 skipped |
| Regression (`tests/acceptance/phase9/` + legacy/CI approval suites) | 498 passed, 0 failed, 0 skipped (`220/220` Phase 9 frozen tests) |
| Prototype size (`p10u3-prototype.diff`) | 298 added and 94 removed lines (`guard.py`: `+0`, 2,433 lines) |

The 3 base passes on `aa3f783` are the existing empty-status `isolation_unavailable` control, the `observer-pins.json` tree-entry control (whose non-JSON `git show` output was already rejected), and the `M8` `run_sample` regression control (already enforced at `project_cli.py:70` on `aa3f783`, previously unpinned by frozen Phase 9 tests).

| Mutant (against `aa3f783 + U3`) | Collected / Failed | Killing assert |
|---|---:|---|
| `U3-M1`: restore `inspect.getsource` in `project_seed.py` (`L193`) | 35 / **1** | `test_u3_p9_hardening.py:70` (`test_schema_check_comment_edit_preserves_older_baseline_acceptance`) |
| `U3-M2`: restore unguarded `SCHEMA` read inside `project_spec.read()` (`F1`) | 35 / **14** | `test_u3_p9_hardening.py:70` (all 12 `check`/`init`/`accept` × 4 modes + 2 `spec-check` modes) |
| `U3-M3`: drop `and not path.is_symlink()` in `project_cli.py` (`F2`) | 35 / **1** | `test_u3_p9_hardening.py:70` (`test_snapshot_relative_py_symlink_does_not_fail_build`) |
| `U3-M4`: revert `require_safe_git_config` before `git_dirs` in `project_spec.py` (`F3`) | 35 / **1** | `test_u3_p9_hardening.py:362` (`test_empty_authority_git_in_unrecorded_worktree_returns_approval_invalid`) |
| `U3-M5`: drop `_valid_pins` strict check in `project_cli.py` (`L191`) | 35 / **4** | `test_u3_p9_hardening.py:70` (`stray_key`, `non_hex`, `uppercase_hex`, `short_hex`) |
| `U3-M6`: drop `"error" not in sample` in `project_cli.py:run_sample` (`M8`) | 35 / **1** | `test_u3_p9_hardening.py:687` (`test_run_sample_rejects_simultaneous_error_and_exit_and_strips_extra`) |
