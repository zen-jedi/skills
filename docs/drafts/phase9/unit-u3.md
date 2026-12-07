# P9.U3 — Observe the behavior of a pinned CLI

Round 5 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** U2.

**May touch.** `scripts/lib/project_cli.py`, `profiles/cli-json-v1/observer.py`, `scripts/lib/project.py` and the new resource entry in `scripts/lib/pack.py`.

## Contract

Add `project check --spec FILE [--ref COMMIT]`, with HEAD as the default. Verify approval, resolve the ref to a commit and export its blobs. Require a regular Python entry point in the snapshot. Compile every regular Python source in the exported tree before judging behavior, including sibling modules. Load the installed observer in the host controller. Start each invocation of the application in its own Linux bubblewrap namespace, with a read-only source snapshot, private runtime temporary directory and writable case directory. State in that directory survives fresh processes of one case. Start each other case with an empty directory. The CLI may import its committed sibling modules. Keep expected observations and judgment in the host controller.

Use a five-second invocation timeout and cap stdout alone at 65,536 bytes. Case-state files can exceed that size. Run the subject with the system Python `-I -S -B`, working directory `/state`, stdin from `/dev/null` and fixed PATH, HOME and LC_ALL (`/usr/bin:/bin`, `/tmp` and `C.UTF-8`). Collect the child exit from bubblewrap's status channel and read stdout independently. Compare exact exit and the requested stdout representation. Distinguish empty bytes, malformed JSON, JSON null, JSON booleans and numbers. Ignore stderr as an oracle. Produce an ordered row per claim with `positive`, `counterexample`, per-step `passed` and observed data, plus the claim verdict. Fully observed mismatches give exit 3 `red`. All matches give 0 `green`. Invalid snapshot, missing entry point or failed compilation gives 3 `invalid_artifact`. Unavailable sandbox, unavailable checker, malformed sampler result, timed-out invocation, excessive output and abnormal termination give 5 `infrastructure_error`. Operational failures have no claim evidence that counts as RED. An exception loading the pinned observer gives `observer_unavailable`. An exception raised by its `observe` call gives `invalid_observation`. Both produce exit 5 with empty checks. Both boundaries catch `(Exception, SystemExit)` rather than `BaseException`, converting observer `sys.exit()` / `SystemExit` into exit 5 instead of a silent exit 0 while allowing `KeyboardInterrupt` and `GeneratorExit` to propagate normally. Expose `verify_pins` in `project_cli.py` so callers (including U6) can validate all observer and generator pins without executing the observer.

Close FOLLOWUPS 140 in the existing records route. A present bubblewrap binary that cannot create its namespace must yield the reason `isolation_unavailable`. Preserve the existing release envelope on the records route. Acceptance runs the packed profile against catalogue and arithmetic fixtures, repeats from a clean commit while the worktree is dirty, changes a sign or ordering rule, exercises a sibling import, and controls the failure classifications.

## Evidence and acceptance

`scripts/lib/findings.py:113` exports the Git tree, `scripts/lib/findings.py:156` probes the actual namespace and `scripts/lib/findings.py:178` constructs its mounts. `scripts/lib/project.py:357` owns the older records check. `scripts/lib/pack.py:1222` specifies which executable profile resources ship.

Reviews 1, 4, 5, 7, 9 and 11. The 65,536/65,537 stdout pair and a 70,000-byte state file distinguish the output limit from case storage. Syntax errors in sibling modules, five-second timeout, signals, invalid JSON, pins and revoked approvals are exercised separately. Pinned observers raise ordinary exceptions and `SystemExit(0)` during loading and sampling, with a green positive control in the same fixture. The subject checks read-only mounting via `os.statvfs(os.path.dirname(__file__))` without hardcoding a literal mount path, and reports its Python flags, `/dev/null` stdin under non-empty `lcb` stdin (`"x\n"`), environment and working directory. The sampler also exercises a missing launcher, and the public check reports both writability fields.

Acceptance file: `docs/drafts/acceptance/phase9/test_u3_cli_observer.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 40 failed, 0 passed, 0 skipped |
| With dependencies and `p9u3-prototype.diff` | 40 passed, 0 skipped |
| Prototype size | 213 added and 2 removed lines |
