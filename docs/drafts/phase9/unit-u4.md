# P9.U4 — Publish a signed project baseline with a positive RED for every claim

Round 3 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** U1, U2 and U3.

**May touch.** `scripts/lib/project.py` and new `scripts/lib/project_seed.py`.

## Contract

Add `project init --spec FILE` as an alternative to the required legacy brief. Verify the exact bytes and installation-local signature before creating the target. Construct the initial tree from a runnable placeholder, `project/contract.json` containing the parsed spec and stable approval fields `{tag,id,signer_fingerprint}`, `.lcb-policy.json` and one locked unittest module per named wave. Use fixed generator code. Each public module exercises only that wave's declared cases. The policy sets both `verify_commands` and `ci_commands` to the fixed selectors, lists each wave module in `locked_tests` and protects `project/contract.json`. The runnable placeholder exits zero with empty stdout. The generated unittest reports an assertion failure on mismatched or malformed stdout and uses the same strict JSON semantics as U3.

Prepare a deterministic Git commit. Run U3 against that commit before publishing the private base or HEAD. For each claim require at least one mismatching positive step. A failed counterexample alone cannot establish this. Return 3 `invalid_red_baseline` with the offending claim IDs if any positive case already passes in full. Propagate setup and artifact refusals without publication. On a genuine all-claim RED, publish the private base and branch and return exit 3 with `initialized=true`, `status=red`, commit, verified approval and per-claim observations. The nonzero exit describes the initial test result.

The private base uses compare-and-swap. A prepublication failure may leave an initialized Git directory and unreachable objects. Without a competing publisher, HEAD and the project base remain unset. After a CAS loss the competing base remains intact. On interruption after private publication, recovery must finish the same commit without overwriting unrelated contents. Repeating a successful initialization against the pristine baseline returns the same commit and behavioral results. Its approval evidence identifies the tag verified on that call, including after same-key re-signing. Use the existing test-only crash protocol with points `project_before_base` and `project_after_base`. Acceptance interrupts each side of the private ref write and checks the ref, HEAD, index or file contents as appropriate.

## Evidence and acceptance

`scripts/lib/project.py:188` prepares objects, `scripts/lib/project.py:255` publishes the private ref and `scripts/lib/project.py:433` runs the legacy check after bootstrap. P5 already tests recovery in `tests/acceptance/phase5/test_u1_project.py:153`.

Reviews 1, 2, 5, 12 and 13. A prepared Git transaction challenges private-ref CAS. The crash points cover retry, unrelated files and conflicting contents. Public selectors, policy, strict JSON and counterexample-only failure have direct checks.

Acceptance file: `docs/drafts/acceptance/phase9/test_u4_cli_baseline.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 17 failed, 0 passed, 0 skipped |
| With dependencies and `p9u4-prototype.diff` | 17 passed, 0 skipped |
| Prototype size | 104 added and 4 removed lines |
