# P9.U7 — Make the guard recursion refusal contractual

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** Independent. May land first.

**May touch.** The weakened-tests paragraph in `scripts/lib/README.md`. The shipped guard implementation already produces the required result.

## Contract

When a changed Python test copy raises `RecursionError` during AST construction or during traversal, the CLI and CI guard must exit 3 with `code=test_audit_failed` and identify the audit base in `details.base`. Stop hooks retain their transport conventions. Antigravity `hook-stop` returns exit 0 and `decision=continue`. Claude, ZCode and OpenCode Stop return exit 0 and `decision=block` on the initial failing stop. The reason must explain that the changed test nests too deeply. Preserve existing repeat-stop behavior.

Use a benign changed test and inject the exception separately at parsing that copy and walking its test function. Assert the intended stage actually ran. Exercise CLI, CI and four Stop adapters through the guard command. Extend the existing published description of the named refusal with the initial Stop replies for the four adapters. On the base revision the twelve behavior cases already pass. The documentation case supplies the RED for this contract-only unit.

## Evidence and acceptance

FOLLOWUPS 177, shipped in `dce1d1c`. `scripts/lib/weakened_tests.py:387` preserves parser recursion and `scripts/lib/weakened_tests.py:645` translates it. The Stop adapters handle the error at `scripts/lib/guard.py:1666`, `scripts/lib/guard.py:1991` and `scripts/lib/guard.py:2223`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u7_audit_recursion.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 1 failed, 12 passed, 0 skipped |
| With dependencies and `p9u7-prototype.diff` | 13 passed, 0 skipped |
| Prototype size | 1 added and 1 removed lines |

In a separate disposable clone, changing only the refusal code to `internal_error` produced 4 failures and 9 passes in 13 collected cases. Both stages failed on CLI and CI. The Stop replies continued to pass. Restore the code after this control.
