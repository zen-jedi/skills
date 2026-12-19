# When a race repro is inconclusive

**Evidence** — Compare the grounded event chain with the exact `tests` and `base_sha` in the current `prove-test` receipt. The base must still exhibit the race. Keep the fix uncommitted for the default comparison.

**Diagnosis** — On `no_non_test_change`, check that the fix differs from the base. On `candidate_no_tests` or `test_not_executed`, check the focused selector and skips. On `candidate_failed`, reproduce on the fixed tree first. A base import, fixture or teardown error leaves the transition untested. For `base_passed`, control the event order with a barrier or stub and assert the stale callback's actual effect. A failure in another file cannot prove this repro.

**Decision** — Repeat the focused proof in step 4. Only a fresh `PROVEN` verdict establishes the repro. Record a refusal or unavailable run separately from the final verification and independent replay. Keep guarded siblings under `Leave As-Is`.
