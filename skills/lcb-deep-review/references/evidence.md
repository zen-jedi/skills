# When review evidence disagrees

**Evidence** — Match the reviewed SHA, contract and cited lines to the snapshot that produced each finding. A resolved citation locates code. An assumption count describes what tests may obscure.

**Diagnosis** — If a path moved, ground the citation again at the pinned revision or drop it. If discovery or a reviewer proposes a failure, look for a matching replay and check which contract claim it exercises. A skipped probe, missing adapter or failing setup leaves a gap. Keep model-only extras in `unverified_extra` even when their line numbers resolve.

**Decision** — Use replayed behavior for verified findings. Report uncovered claims and assumptions beside the separate Standards and Spec judgments. A clean discovery run cannot certify untested claims. After two rounds, list the outstanding gaps and stop. Keep replay output outside the checkout.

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
