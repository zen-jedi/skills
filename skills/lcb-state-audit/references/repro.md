# When a race repro is inconclusive

**Evidence** — Compare the grounded event chain with the exact `tests` and `base_sha` in the current `prove-test` receipt. The base must still exhibit the race. Keep the fix uncommitted for the default comparison.

**Diagnosis** — `prove-test` runs only the base, so confirm GREEN on the fixed tree yourself. On `base_passed`, check that the fix differs from the base, control the event order with a barrier or stub and assert the stale callback's actual effect. On `test_not_executed` (exit 0, not a proof), check the focused selector, skips and `base.report_error`. `PROVEN` also covers a base import, fixture or teardown error, which leaves the transition untested. Read `base.output_tail`.

**Decision** — Repeat the focused proof in step 4. Only a fresh `PROVEN` verdict with the expected failure establishes the repro. Record a refusal or unavailable run separately from the final verification and independent replay. Keep guarded siblings under `Leave As-Is`.
