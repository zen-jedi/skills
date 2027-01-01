# When a characterization pin does not bite

**Evidence** — Read the current `prove-test` output or its matching `<worktree>/.lcb/prove_receipt.json`. Check `tree_hash`, `base_sha`, `tests` and `cmd`. A stale receipt cannot decide this wave.

**Selector** — Keep the file path in `--test`. After `--`, select just the test for this pin, for example `python -m pytest tests/test_cost.py::test_total` or `python -m unittest tests.test_cost.CostTest.test_total`. Include the parameter ID when cases protect different behaviors. A sibling can fail on the mutant while this pin stays green. Inspect the failure and repeat for each pin. Run the full locked suite separately for verification. Unsupported runners are `NOT_RUN`.

**Diagnosis** — The command runs once, on the base code with your test files. It never runs the restored tree, so the pin must pass there separately.

| Result | What to inspect next |
| --- | --- |
| `PROVEN` | A named file failed or errored on the base, whatever the cause. Read `base.failed_tests` and `base.output_tail`. An import, syntax or fixture error says nothing about the mutated behavior, so choose a mutation that the pin itself catches. |
| `base_passed` | Refused. The pin missed the mutation. Recheck the behavior, the selected base and that the mutation was captured in it. |
| `test_not_executed` | A note with exit 0, not a proof. No test of the named files is known to have run. Check the selector, skips and `base.report_error`. |

**Decision** — Report `PROVEN` only for a fresh `verdict` of `PROVEN` with null `reason` and the expected failure in the output. Otherwise keep `UNPROVEN`. If no receipt was produced, report the error and leave proof outstanding. Repeat step 3 with the corrected inputs, preserving locked tests. Proof covers the pin alone.
