# P9.U3 — Observe the behavior of a pinned CLI

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** U2.

**May touch.** `scripts/lib/project_cli.py`, `profiles/cli-json-v1/observer.py`, `scripts/lib/project.py` and the new resource entry in `scripts/lib/pack.py`.

## Contract

Add `project check --spec FILE [--ref COMMIT]`, with HEAD as the default. Verify approval, resolve the ref to a commit and export its blobs. Require a regular Python entry point in the snapshot. Check compilation before judging behavior. Load the installed observer in the host controller. Start each invocation of the application in its own Linux bubblewrap namespace, with a read-only source snapshot, private runtime temporary directory and writable case directory. State in that directory survives fresh processes of one case. Start each other case with an empty directory. The CLI may import its committed sibling modules. Keep expected observations and judgment in the host controller.

Use a five-second invocation timeout and at most 65,536 bytes of stdout. Collect the child exit from bubblewrap's status channel and read stdout independently. Compare exact exit and the requested stdout representation. Distinguish empty bytes, malformed JSON, JSON null, JSON booleans and numbers. Ignore stderr as an oracle. Produce an ordered row per claim with `positive`, `counterexample`, per-step `passed` and observed data, plus the claim verdict. Fully observed mismatches give exit 3 `red`. All matches give 0 `green`. Invalid snapshot, missing entry point or failed compilation gives 3 `invalid_artifact`. Unavailable sandbox, unavailable checker, malformed sampler result, timed-out invocation, excessive output and abnormal termination give 5 `infrastructure_error`. Operational failures have no claim evidence that counts as RED.

Close FOLLOWUPS 140 in the existing records route. A present bubblewrap binary that cannot create its namespace must yield the reason `isolation_unavailable`. Preserve the existing release envelope on the records route. Acceptance runs the packed profile against catalogue and arithmetic fixtures, repeats from a clean commit while the worktree is dirty, changes a sign or ordering rule, exercises a sibling import, and controls the failure classifications.

## Evidence and acceptance

`scripts/lib/findings.py:113` exports the Git tree, `scripts/lib/findings.py:156` probes the actual namespace and `scripts/lib/findings.py:178` constructs its mounts. `scripts/lib/project.py:357` owns the older records check. `scripts/lib/pack.py:1222` specifies which executable profile resources ship.

Acceptance file: `docs/drafts/acceptance/phase9/test_u3_cli_observer.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 10 failed, 0 passed, 0 skipped |
| With dependencies and `p9u3-prototype.diff` | 10 passed, 0 skipped |
| Prototype size | 155 added and 2 removed lines |

The prototype is a reference for this unit. Apply only the dependencies listed above before running this acceptance file.
