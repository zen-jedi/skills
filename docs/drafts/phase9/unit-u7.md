# P9.U7 — Make the guard recursion refusal contractual

Round 5 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** Independent. May land first.

**May touch.** The weakened-tests paragraph in `scripts/lib/README.md`. The shipped guard implementation already produces the required result.

## Contract

When a changed Python test copy raises `RecursionError` during AST construction or during traversal, the CLI and CI guard must exit 3 with `code=test_audit_failed` and identify the audit base in `details.base`. Stop hooks retain their transport conventions. Antigravity `hook-stop` returns exit 0 and `decision=continue`. Claude, ZCode and OpenCode Stop return exit 0 and `decision=block` on the initial failing stop. The reason must explain that the changed test nests too deeply. If the audit again raises `test_audit_failed`, repeated Claude Stop returns exit 0 and `decision=block`. The agent can simplify its change while preserving the assertions or revert its own change. A problem in the base copy can require the owner. After correction, with all other checks clear, Claude returns `{}`. On repeat ZCode returns `{}`, and OpenCode and Antigravity return `decision=allow`, all with exit 0.

Use a benign changed test and inject the exception separately at parsing that copy and walking its test function. Assert the intended stage actually ran. Exercise CLI, CI and four Stop adapters through the guard command. Document the initial and repeated replies for each adapter in the internal library README. On the base revision the twelve behavior cases already pass. The documentation case supplies the RED for this contract-only unit.

## Evidence and acceptance

FOLLOWUPS 177, shipped in `dce1d1c`. `scripts/lib/weakened_tests.py:387` preserves parser recursion and `scripts/lib/weakened_tests.py:645` translates it. The Stop adapters handle the error at `scripts/lib/guard.py:1666`, `scripts/lib/guard.py:1991` and `scripts/lib/guard.py:2223`.

Review 10 and the owner’s U7 decision. The behavior cases cover initial and repeated calls in one repository, including Claude returning an empty reply after correction. The documentation control checks each adapter’s row in the internal library README.

Acceptance file: `docs/drafts/acceptance/phase9/test_u7_audit_recursion.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 1 failed, 12 passed, 0 skipped |
| With dependencies and `p9u7-prototype.diff` | 13 passed, 0 skipped |
| Prototype size | 9 added and 0 removed lines |

Changing the named refusal to `internal_error` in a disposable clone produced 4 failures and 9 passes out of 13 collected cases. Both CLI and CI detected each stage. The control was then reverted.
