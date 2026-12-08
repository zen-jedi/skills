# P10.U6 — Independent host review check replay and atomic publication

Round 2 draft for owner review, based on `aa3f783` and Owner Decision 7a (`/var/tmp/lcb-phase10-inputs/owner-decisions-phase10-round1.md`), closing Phase 8 Decision 19 (`docs/specs/phase-8.md:601`) and `docs/FOLLOWUPS.md` `L131`, `L173`. Read the shared contracts in `docs/drafts/phase-10.md`.

**Dependencies.** Independent.

**May touch.** `scripts/lib/findings.py` and `scripts/lib/host_verify.py`. (`scripts/lib/guard.py` remains untouched at `2,433` lines; `scripts/lib/run.py` requires no modification.)

## Contract

1. **Atomic non-replacing publication (`L131`, `scripts/lib/findings.py`).** Replace `dest.rename(output)` (`findings.py:590`) with `_publish_dir(dest, output)`:
   - On Linux, calls `renameat2(AT_FDCWD, src, AT_FDCWD, dst, RENAME_NOREPLACE)` via stdlib `ctypes` so any pre-existing or racing destination — including an empty directory created between the start-up `os.path.lexists(output)` preflight and publication, a non-empty directory, a regular file, or a dangling symlink — fails atomically with `EEXIST` (`FileExistsError`), preserving the existing entry's exact inode and contents.
   - Where `renameat2` is unavailable (`ENOSYS`/`EINVAL` or non-Linux), falls back to atomic `os.mkdir(dst)` (which also refuses any existing entry without replacing it) followed by per-entry rename.
   - `_check` translates `FileExistsError` from `_publish_dir` into the existing contract refusal: exit 2 `invalid_review_options` ("The output directory already exists and was not replaced"), while `TemporaryDirectory` cleans up staging files cleanly.
2. **Independent host `review check` replay (`L173` / Phase 8 Decision 19, `scripts/lib/host_verify.py` + `scripts/lib/findings.py`).** Upgrade `host_verify.replay_review_check` so host `run resume` never trusts an outside-checkout `--output/report.json` on read-back alone:
   - Validate `--output` via `findings.output_location`, read `contract` and `reviewer` once through pinned `O_NOFOLLOW` / `/proc/self/fd` readers (`_pinned_input`), and verify the published directory (`report.json`, `contract.json`, `reviewer.json`, `snapshot.json`) via `_pinned_result` and `findings.published_report` (preserving `review_input_refused`, `invalid_review_contract`, and `review_not_published` before spawning any replay).
   - Privately re-execute `findings._report(args, root, private_dest, contract, reviewer_bytes=reviewer)` in a fresh host-owned `TemporaryDirectory` using the already-pinned `reviewer` bytes (avoiding TOCTOU and cwd drift, and never writing to `--output`).
   - If `"isolation_unavailable"` is in `replayed["problems"]`, propagate `_isolation_unavailable` directly so `run resume` exits 3 `isolation_unavailable` with zero journal mutation (matching normal host verifiers).
   - If `replayed["status"] != "complete"`, or if canonical JSON comparison (`findings._equal`, guarded against non-finite `NaN`/`Infinity`) detects any disagreement between `published` and `replayed` (status, findings, case statuses, proofs, extra keys) or between published and replayed `snapshot.json`, fail closed with `review_replay_mismatch` (surfaced through `run resume` as exit 3 `host_verification_failed` with `review_replay_mismatch` in `details.host_receipt.output_tail`) and zero journal mutation.
   - Integrate (`event == "integrated"`, exit 0) only when the private host replay completes and matches the published report and snapshot exactly.
3. **Frozen Phase 8 test replacement (Phase 6 precedent, `docs/specs/phase-6.md:415-425`).** `tests/acceptance/phase8/test_u2_host_receipt.py:430-525` (`test_lcb_own_review_check_is_re_read_by_lcb_from_pinned_regular_files`) tested Phase 8 Decision 19 by publishing a synthetic forged `report.json` (`status: "complete"`, `findings: []`) paired with a stale `CONTRACT` (`sha: "0"*40`, `argv: ["true"]`) and dummy `REVIEWER` (`print('{}')`) for its 3 positive cases (`repo_after_review`, `repo_after_check`, `symlinked_parent_dotdot_output`). Under `P10.U6`, honest independent replay intentionally refuses those 3 forged cases (exact unreplaced result: `3 failed, 27 passed`). A surgical replacement at `docs/drafts/phase10/replacements/phase8/test_u2_host_receipt.py` updates only those 3 positive cases to publish a genuine complete `review check` result while preserving all 7 refusal cases and every other test verbatim (exact replaced result: `30 passed, 0 skipped`). The owner applies this replacement at Phase 10 freeze alongside `P10.U0`.

## Evidence and acceptance

`scripts/lib/findings.py:397-424, 580-628`, `scripts/lib/host_verify.py:295-360`, `docs/specs/phase-8.md:601`, `tests/acceptance/phase8/test_u2_host_receipt.py:430-525`.

Acceptance file: `docs/drafts/acceptance/phase10/test_u6_host_review_replay.py`. Freeze replacement file: `docs/drafts/phase10/replacements/phase8/test_u2_host_receipt.py`. Move the entire `docs/drafts/acceptance/phase10/` directory to `tests/acceptance/phase10/` and apply the replacement when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 11 failed, 1 passed, 0 skipped (12 collected; 1 genuine-wave positive control passes on base) |
| With `p10u6-prototype.diff` | 12 passed, 0 skipped |
| Phase 8 `test_u2_host_receipt.py` (unreplaced) | 3 failed, 27 passed, 0 skipped (only the 3 synthetic Decision 19 cases at `:519`) |
| Phase 8 `test_u2_host_receipt.py` (with freeze replacement) | 30 passed, 0 skipped |
| Existing review regressions (`test_review_check.py`, `phase3/test_u4_findings.py`, `phase5/test_u2_review_report.py`, `phase5/test_u3_review_packet.py`) | 62 passed, 0 skipped |
| Prototype size | 113 added and 16 removed lines (`scripts/lib/guard.py`: 2,433 lines, 0 lines touched) |

### Sensitivity of the acceptance tests (mutants, 0 fixture errors)

| Mutant | Result (`collected / failed`) | Failing assert(s) |
|---|---|---|
| U6-M1: revert `replay_review_check` in `host_verify.py` to `published_report`-only forgery bypass | 12 / 7 failed (5 passed) | `test_u6_host_review_replay.py:107` (6 forgery cases), `:283` (`isolation_unavailable`) |
| U6-M2: restore `dest.rename(output)` in `findings.py:_check` instead of `_publish_dir` | 12 / 4 failed (8 passed) | `test_u6_host_review_replay.py:344` (`empty_dir` silently overwritten rc 0; other 3 crash rc 1 `internal_error`) |
| U6-M3: drop `published_snapshot` vs `replayed_snapshot` check in `host_verify.py:replay_review_check` | 12 / 1 failed (11 passed) | `test_u6_host_review_replay.py:107` (`forged_snapshot_drops_unanalyzed_area`) |
