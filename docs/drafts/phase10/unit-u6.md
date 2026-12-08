# P10.U6 — Independent host review check replay and atomic publication

Round 3 draft for owner review, based on `aa3f783`, Owner Decision 7a (`/var/tmp/lcb-phase10-inputs/owner-decisions-phase10-round1.md`), Owner Decision 10 (`/var/tmp/lcb-phase10-inputs/owner-decisions-phase10-round2.md`), and Round-2 review fixes (Issues 2, 3, 13, and U6 Nit in `/var/tmp/lcb-phase10-inputs/claude-review-b200527.md`), closing Phase 8 Decision 19 (`docs/specs/phase-8.md:601`) and `docs/FOLLOWUPS.md` `L131`, `L173`. Read the shared contracts in `docs/drafts/phase-10.md`.

**Dependencies.** Independent.

**May touch.** `scripts/lib/findings.py` and `scripts/lib/host_verify.py`. (`scripts/lib/guard.py` remains untouched at `2,433` lines; `scripts/lib/run.py` requires no modification.)

## Contract

1. **Atomic non-replacing publication (`L131`, `scripts/lib/findings.py`, Round-2 Issue 2).** Replace `dest.rename(output)` (`findings.py:590` at `aa3f783`) with `_publish_dir(dest, output)`:
   - **Lazy `ctypes` import:** `ctypes` is imported lazily inside `_publish_dir` only, never at top level in `scripts/lib/findings.py` (so importing `lib.findings` or `lib.project` never loads `ctypes` into `sys.modules`).
   - On Linux, calls `renameat2(AT_FDCWD, src, AT_FDCWD, dst, RENAME_NOREPLACE)` so any pre-existing or racing destination — including an empty directory created in a TOCTOU window after `os.path.lexists(output)`, a non-empty directory, a regular file, or a dangling symlink — fails atomically with `EEXIST` (`FileExistsError`), preserving the existing entry's exact inode and contents.
   - **Hardened fallback (`_publish_dir_fallback`):** Where `renameat2` is unavailable (`ENOSYS`/`EINVAL`, missing symbol, or non-Linux), creates `dst` atomically via `os.mkdir(dst)` (which refuses any existing entry without replacing it), opens both `dst` and `src` with `os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC` (checking `dst` is empty), and renames each entry via `os.rename(name, name, src_dir_fd=src_dir_fd, dst_dir_fd=dst_dir_fd)` (closing descriptors in `finally` and cleaning up on failure) so no path-swap race can occur after `mkdir`.
   - `_check` translates `FileExistsError` from `_publish_dir` into the existing contract refusal: exit 2 `invalid_review_options` ("The output directory already exists and was not replaced"), while `TemporaryDirectory` cleans up staging files cleanly. (Unchanged preflight behaviour: if `--output` already exists before publication with a complete matching result for the same ref, contract and reviewer, `_check` still returns `0`; if it exists without a complete matching result, `_check` exits `2` `invalid_review_options`.)
2. **Independent host `review check` replay (`L173` / Phase 8 Decision 19 / Owner Decision 10, `scripts/lib/host_verify.py` + `scripts/lib/findings.py`, Round-2 Issue 3).** Upgrade `host_verify.replay_review_check` so host `run resume` never trusts an outside-checkout `--output/report.json` on read-back alone:
   - **Supersedes Phase 8 Decision 17 B' (`docs/specs/phase-8.md:599`):** Per Owner Decision 10 (2026-12-08), `run resume` now executes the reviewer and its runtime probes inside a Bubblewrap namespace instead of running no process at all. Two owner-approved consequences follow:
     - a review wave on a host without working Bubblewrap gets `isolation_unavailable` (exit 3, zero journal mutation);
     - a nondeterministic reviewer or probe gets `review_replay_mismatch` (exit 3 `host_verification_failed`, zero journal mutation).
   - Validate `--output` via `findings.output_location`, read `contract` and `reviewer` once through pinned `O_NOFOLLOW` / `/proc/self/fd` readers (`_pinned_input`), and verify the published directory (`report.json`, `contract.json`, `reviewer.json`, `snapshot.json`) via `_pinned_result` and `findings.published_report` (preserving `review_input_refused`, `invalid_review_contract`, and `review_not_published` before spawning any replay). Both `review_not_published` messages (`_pinned_result` and `replay_review_check`) state accurately that a complete result must be published before `run resume` privately replays and verifies it (removing the superseded `"lcb never produces a review during run resume"` text).
   - Privately re-execute `findings._report(args, root, private_dest, contract, reviewer_bytes=reviewer)` in a fresh host-owned `TemporaryDirectory` using the already-pinned `reviewer` bytes (avoiding TOCTOU and cwd drift, and never writing to `--output`).
   - If `"isolation_unavailable"` is in `replayed["problems"]`, propagate `_isolation_unavailable` directly so `run resume` exits 3 `isolation_unavailable` with zero journal mutation (matching normal host verifiers).
   - If `replayed["status"] != "complete"`, or if canonical JSON comparison (`findings._equal`, guarded against non-finite `NaN`/`Infinity`) detects any disagreement between `published` and `replayed` (status, findings, case statuses, proofs, extra keys) or between published and replayed `snapshot.json`, fail closed with `review_replay_mismatch` (surfaced through `run resume` as exit 3 `host_verification_failed` with `review_replay_mismatch` in `details.host_receipt.output_tail`) and zero journal mutation.
   - Integrate (`event == "integrated"`, exit 0) only when the private host replay completes and matches the published report and snapshot exactly.
3. **Frozen Phase 8 test replacement (Phase 6 precedent, `docs/specs/phase-6.md:415-425`, Round-2 Issue 13).** `tests/acceptance/phase8/test_u2_host_receipt.py:430-525` (at `aa3f783`) (`test_lcb_own_review_check_is_re_read_by_lcb_from_pinned_regular_files`) tested Phase 8 Decision 19 by publishing a synthetic forged `report.json` (`status: "complete"`, `findings: []`) paired with a stale `CONTRACT` (`sha: "0"*40`, `argv: ["true"]`) and dummy `REVIEWER` (`print('{}')`) for its 3 positive cases (`repo_after_review`, `repo_after_check`, `symlinked_parent_dotdot_output`). Under `P10.U6`, honest independent replay intentionally refuses those 3 forged cases (exact unreplaced result: `3 failed, 27 passed`). A surgical replacement at `docs/drafts/phase10/replacements/phase8/test_u2_host_receipt.py` makes exactly these disclosed changes:
   - updates the 3 positive cases to publish a genuine complete `review check` result (`REAL_CASE` / `REAL_REVIEWER`, `:436-442, :482, :518-521`);
   - adds a `bwrap` skip (`if integrates and not _bwrap_works(): pytest.skip(...)` at `:476-477`) on those 3 positive cases only, because Owner Decision 10 requires a working Bubblewrap namespace for host replay (all 7 refusal cases still run without `bwrap`);
   - updates the section header comment (`:430-431`), `_publish` docstring (`:446`), and test docstring (`:472-474`) to describe private host replay (`P8.U2 + P10.U6`).
   All 7 refusal cases and every other test remain verbatim (exact replaced result: `30 passed, 0 skipped`). The owner applies this replacement at Phase 10 freeze alongside `P10.U0`.
4. **Known properties / FOLLOWUPS note (Round-2 U6 Nit, `claude-review-b200527.md:137`).** `reviewer.json` identity is checked through `adapter_sha256` against the pinned reviewer bytes (other metadata keys in `reviewer.json` are not separately diffed against replay), and private host replay roughly doubles review-wave verification runtime.

## Evidence and acceptance

Base `aa3f783` sites: `scripts/lib/findings.py:394-424, 573-593`, `scripts/lib/host_verify.py:260-330`, `docs/specs/phase-8.md:599-601`, `tests/acceptance/phase8/test_u2_host_receipt.py:430-525`. Prototype sites: `scripts/lib/findings.py:396-428, 584-678` (`_publish_dir_fallback:584`, `_publish_dir:629`, `_check:659`), `scripts/lib/host_verify.py:260-380` (`_pinned_result:260`, `replay_review_check:303`).

Acceptance file: `docs/drafts/acceptance/phase10/test_u6_host_review_replay.py`. Freeze replacement file: `docs/drafts/phase10/replacements/phase8/test_u2_host_receipt.py`. Move the entire `docs/drafts/acceptance/phase10/` directory to `tests/acceptance/phase10/` and apply the replacement when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 17 failed, 2 passed, 0 skipped (19 collected; 2 regression controls pass on base: genuine review check wave + lazy-`ctypes` import guard) |
| With `p10u6-prototype.diff` | 19 passed, 0 skipped |
| Lazy `ctypes` import check (`import lib.findings; assert "ctypes" not in sys.modules`) | Pass (`ctypes` not loaded at import time) |
| Phase 8 `test_u2_host_receipt.py` (unreplaced) | 3 failed, 27 passed, 0 skipped (only the 3 synthetic Decision 19 cases at `:519`) |
| Phase 8 `test_u2_host_receipt.py` (with freeze replacement) | 30 passed, 0 skipped |
| Existing review regressions (`test_review_check.py`, `phase3/test_u4_findings.py`, `phase5/test_u2_review_report.py`, `phase5/test_u3_review_packet.py`) | 62 passed, 0 skipped |
| Prototype size | 159 added and 20 removed lines (`scripts/lib/guard.py`: 2,433 lines, 0 lines touched) |

### Sensitivity of the acceptance tests (mutants, 0 fixture errors, 0 skipped)

| Mutant | Result (`collected / failed`) | Failing assert(s) |
|---|---|---|
| U6-M1: revert `replay_review_check` in `host_verify.py` to `published_report`-only forgery bypass | 19 / 8 failed (11 passed) | `test_u6_host_review_replay.py:109` (6 forgery cases + 1 nondeterministic probe), `:285` (`isolation_unavailable`) |
| U6-M2: restore `dest.rename(output)` in `findings.py:_check` instead of `_publish_dir` | 19 / 7 failed (12 passed) | `test_u6_host_review_replay.py:404`, `:530`, `:649` |
| U6-M3: drop `published_snapshot` vs `replayed_snapshot` check in `host_verify.py:replay_review_check` | 19 / 1 failed (18 passed) | `test_u6_host_review_replay.py:109` (`forged_snapshot_drops_unanalyzed_area`) |
| U6-M4 (Claude TOCTOU mutant): replace `_publish_dir` with `if os.path.lexists(dst): raise FileExistsError(...); os.rename(src, dst)` | 19 / 3 failed (16 passed) | `test_u6_host_review_replay.py:530` (TOCTOU replacing-rename spy), `:649` (fallback probe ×2) |
| U6-M4b (Claude N4 `os.lstat` TOCTOU mutant): replace `_publish_dir` with `if _lstat_exists(dst): raise FileExistsError(...); os.rename(src, dst)` | 19 / 3 failed (16 passed) | `test_u6_host_review_replay.py:530` (`test_review_check_toctou_empty_dir_defeats_check_then_rename` spy assert itself), `:649` (fallback probe ×2) |
| U6-M5: break `_publish_dir_fallback` (`os.makedirs(dst, exist_ok=True)` + path `entry.rename` without `O_NOFOLLOW`/`dir_fd`) | 19 / 2 failed (17 passed) | `test_u6_host_review_replay.py:659` (dir-fd check), `:666` (racing empty dir) |
| U6-M6: move `import ctypes` back to top level in `findings.py` | 19 / 1 failed (18 passed) | `test_u6_host_review_replay.py:347` |
| U6-M7: restore false `"lcb never produces a review during run resume"` text in `host_verify.py` | 19 / 2 failed (17 passed) | `test_u6_host_review_replay.py:325` |
