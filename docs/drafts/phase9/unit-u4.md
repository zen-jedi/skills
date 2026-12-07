# P9.U4 — Publish a signed project baseline with a positive RED for every claim

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** U1, U2 and U3.

**May touch.** `scripts/lib/project.py` and new `scripts/lib/project_seed.py`.

## Contract

Add `project init --spec FILE` as an alternative to the required legacy brief. Verify the exact bytes and installation-local signature before creating the target. Construct the initial tree from a runnable placeholder, `project/contract.json` containing the parsed spec and verified approval, `.lcb-policy.json` and one locked unittest module per named wave. Use fixed generator code. Each public module exercises only that wave's declared cases. The policy allows its corresponding verification selectors and protects the contract.

Prepare a deterministic Git commit. Run U3 against that commit before publishing the private base or HEAD. For each claim require at least one mismatching positive step. A failed counterexample alone cannot establish this. Return 3 `invalid_red_baseline` with the offending claim IDs if any positive case already passes in full. Propagate setup and artifact refusals without publication. On a genuine all-claim RED, publish the private base and branch and return exit 3 with `initialized=true`, `status=red`, commit, verified approval and per-claim observations. The nonzero exit describes the initial test result.

The private base uses compare-and-swap. A prepublication failure may leave an initialized Git directory and unreachable objects. Both HEAD and the project base must remain unset. On interruption after private publication, recovery must finish the same commit without overwriting unrelated contents. Repeating a successful initialization against the pristine baseline returns the same commit and result. Acceptance interrupts each side of the private ref write and checks the ref, HEAD, index or file contents as appropriate.

## Evidence and acceptance

`scripts/lib/project.py:188` prepares objects, `scripts/lib/project.py:255` publishes the private ref and `scripts/lib/project.py:433` runs the legacy check after bootstrap. P5 already tests recovery in `tests/acceptance/phase5/test_u1_project.py:153`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u4_cli_baseline.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 9 failed, 0 passed, 0 skipped |
| With dependencies and `p9u4-prototype.diff` | 9 passed, 0 skipped |
| Prototype size | 85 added and 4 removed lines |

The prototype is a reference for this unit. Apply only the dependencies listed above before running this acceptance file.
