# P9.U4 — Publish a signed project baseline with a positive RED for every claim

Round 6 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** U1, U2 and U3.

**May touch.** `scripts/lib/project.py` and new `scripts/lib/project_seed.py`.

## Contract

Add `project init --spec FILE` as an alternative to the required legacy brief. Verify the exact bytes and installation-local signature, and verify all observer and `project_seed.py` checker pins (`seed=True`), before importing or calling the generator or creating the target; a pin mismatch or missing checker exits 5 `infrastructure_error` with `observer_pin_mismatch` or `missing_checker:<basename>` (per `docs/drafts/phase-9.md`) and empty `checks`. Construct the initial tree from a runnable placeholder, `project/contract.json` with exact top-level keys `{"spec": <parsed spec>, "approval": {"tag": ..., "id": ..., "signer_fingerprint": ...}}`, `.lcb-policy.json` and one locked unittest module per named wave. Use fixed generator code. Each public module exercises every positive case and counterexample assigned to that wave. Cases assigned to other waves are excluded. The policy sets both `verify_commands` and `ci_commands` to the fixed selectors, lists each wave module in `locked_tests` and protects `project/contract.json`. The runnable placeholder exits zero with empty stdout. The generated unittest reports an assertion failure on mismatched or malformed stdout and uses the same strict JSON semantics as U3.

Prepare a deterministic Git commit. Run U3 against that commit before publishing the private base or HEAD. For each claim require at least one mismatching positive step. A failed counterexample alone cannot establish this. Return 3 `invalid_red_baseline` with the offending claim IDs if any positive case already passes in full. Propagate setup and artifact refusals without publication. On a genuine all-claim RED, publish the private base and branch and return exit 3 with `initialized=true`, `status=red`, commit, verified approval and per-claim observations. The nonzero exit describes the initial test result.

The private base uses compare-and-swap. A prepublication failure may leave an initialized Git directory and unreachable objects. Without a competing publisher, HEAD and the project base remain unset. After a CAS loss the competing base remains intact. This includes a competing write that commits during the final baseline observation and releases its ref lock before publication. On interruption after private publication, recovery must finish the same commit without overwriting unrelated contents. Repeating a successful initialization against the pristine baseline returns the same commit and behavioral results. Its approval evidence identifies the tag verified on that call, including after same-key re-signing. Use the existing test-only crash protocol with points `project_before_base` and `project_after_base`. Acceptance interrupts each side of the private ref write and checks the ref, HEAD, empty index and worktree, or file contents as appropriate. For the target-lock rendezvous, acceptance hooks `fcntl.flock` by attribute lookup on the `fcntl` module (not `from fcntl import flock`).

## Evidence and acceptance

`scripts/lib/project.py:188` prepares objects, `scripts/lib/project.py:255` publishes the private ref and `scripts/lib/project.py:433` runs the legacy check after bootstrap. P5 already tests recovery in `tests/acceptance/phase5/test_u1_project.py:153`.

Reviews 1, 2, 5, 12 and 13. A competing process commits its own base during the last sample. Init must preserve that commit after the competitor releases its lock. The crash points cover retry, unrelated files and conflicting contents. Independent positive and counterexample controls exercise both wave modules. Additional checks cover pre-import observer and seed-generator pin verification (including a tampered generator marker and deleted `project_seed.py`) and both writability fields on init and retry.

Acceptance file: `docs/drafts/acceptance/phase9/test_u4_cli_baseline.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 22 failed, 0 passed, 0 skipped |
| With dependencies and `p9u4-prototype.diff` | 22 passed, 0 skipped |
| Prototype size | 111 added and 4 removed lines |
