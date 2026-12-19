# When a characterization pin does not bite

**Evidence** — Read the current `prove-test` output or its matching `.lcb/prove_receipt.json`. Check `tree_hash`, `base_sha`, `tests` and `cmd`. A stale receipt cannot decide this wave.

**Diagnosis** — Stop at the first matching row. Inspect the candidate before the base, regardless of display order. If both runs executed zero tests, the reason is `candidate_no_tests`. A failing base cannot rescue a broken candidate.

| Reason | What to inspect next |
| --- | --- |
| `no_non_test_change` | Neither run happened. Check that the mutation was captured in the base and restored in the candidate. |
| `candidate_no_tests` | No executed test or missing report. Check collection and runner output. |
| `candidate_failed` | The changed tree failed or errored. Reproduce there first. |
| `test_not_executed` | Inspect `candidate.executed_per_test` for a named file with zero executions. Correct the selector. |
| `base_import_error` or `base_syntax_error` | The base cannot load the test or code. Check the chosen snapshot and public interface. |
| `base_no_tests` | Check skips, collection and report generation on the base. |
| `base_test_error` | Inspect setup, collection, teardown and abnormal runner exits. |
| `base_passed` | The pin missed the mutation. Recheck the behavior and the selected base. |
| `base_failure_outside_tests` | Only unrelated tests failed. Isolate the named pin. |

**Decision** — Report `PROVEN` only for a fresh `verdict` of `PROVEN` with null `reason`. This requires a green candidate executing every named file and an in-scope assertion failure on the base. Keep `UNPROVEN` on refusal. If no receipt was produced, report the error and leave proof outstanding. Repeat step 3 with the corrected inputs, preserving locked tests. Proof covers the pin alone.
