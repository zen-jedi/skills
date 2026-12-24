# When review evidence disagrees

**Evidence** — Match the reviewed SHA, contract and cited lines to the snapshot that produced each finding. A resolved citation locates code. An assumption count describes what tests may obscure.

Both `ground` checks read files from their `--repo` directory. Use the current checkout only if it is clean and its HEAD matches the reviewed commit. Otherwise use a separate clean copy at that commit, outside the working checkout. Leave local edits and the index untouched. A missing line in a different tree cannot refute a replay.

**Stop conditions** — A clean checkout means the requested commit with no Git changes. A checkout can be clean and still contain skipped tests. If every available checkout is dirty or at another commit, do not infer a count from a different revision, history or a diff. If the user specifies a fallback token, return it alone. A `review_snapshot_mismatch` invalidates that scan. Resolve the requested commit independently of the candidate checkout. `--review-sha` checks HEAD and Git status at both boundaries. Positive file citations and scanned Python files must be tracked without assume-unchanged or skip-worktree flags. The check does not lock the tree or isolate executable code.

For a read-only review, avoid test collection and caches unless execution is requested. Run requested examples or tests only in authorized isolation at the reviewed revision. For pytest use `python3 -B -m pytest -p no:cacheprovider` and the requested selector. Record an observed mismatch with expected and actual values, including the failing example's location. If discovery reports `isolation_unavailable`, record its coverage gap. Do not retry through another scope or fabricate an adapter. Use independent replay evidence already obtained and finish the report. Address public API changes, migrations, persisted formats and irreversible choices.

**Diagnosis** — If a path moved, ground the citation again at the pinned revision or drop it. If discovery or a reviewer proposes a failure, look for a matching replay and check which contract claim it exercises. A skipped probe, missing adapter or failing setup leaves a gap. Keep model-only extras in `unverified_extra` even when their line numbers resolve.

**Decision** — Use replayed behavior for verified findings. Report uncovered claims and assumptions beside the separate Standards and Spec judgments. A clean discovery run cannot certify untested claims. After two rounds, list the outstanding gaps and stop. Keep replay output outside the checkout.

## Owner-supplied replay

When the owner supplies both a contract and a reviewer adapter, run `lcb.py --repo <snapshot> review check --ref <sha> --contract <file> --reviewer <file> --output <dir_outside_checkout>`. Without those inputs, finish the review from the available evidence and name the missing coverage.

## Incoming findings

Use the same two review rounds. Restate the smallest testable claim with the
revision, client or runtime version, initial state, trigger and predicted effect.
Replay those conditions with a working control. Compare observed output and
side effects. Preserve a reproduced failure even if a different platform passes.

- A working counterexample under the stated conditions refutes an absolute
  claim. For example, seeing all seven expected names and bodies with the
  object form of `skills` refutes “the object cannot load skills” on that
  client. Deprecation concerns future compatibility. It says nothing about hook execution.
- If the required runner or version is unavailable, record the missing
  observation in Gaps. A successful Linux probe cannot clear a macOS report.
  Keep inconclusive and intermittent reports open with the missing conditions.
- Identify the basis separately from the strength of evidence. Cite the
  promised behavior for Spec or the adopted rule for Standards. A naming
  preference without a rule is nonblocking. A grounded citation alone cannot
  verify a runtime failure. A defect affecting both axes still counts once.

For an exception, irreversible choice or rejected alternative, give the
deciding constraint in one sentence. Attribute an owner decision only to
an explicit record. Keep a reviewer's recommendation distinct.
