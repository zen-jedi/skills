# When a green wave still has a partial receipt

**Evidence** — `project check` describes a wave. Read `status`, `artifact.commit`, `problems` and `epistemic_level` from `project accept` for the intended revision.

**Diagnosis** — Use the first applicable repair, then recheck every problem.

- `ref_moved` or `receipt_mismatch` — compare the pinned commit and `receipt_comparison.changed_inputs` and `changed_results` where present. Resolve the discrepancy before repeating acceptance.
- `unrelated_project_base` or `protected_input_changed:` — check ancestry and the named seed input against the approved spec. Stop for the owner if the contract must change.
- `incomplete_oracle` — inspect the observation for missing evidence or infrastructure failure. Restore the required checker and replay. A missing check leaves its claim open.

**Decision** — Repeat `project accept --spec <file>` for the intended revision with the same required inputs. Require a successful command and `status` of `accepted`. Report evidence strength separately. `source_inspected_only` leaves behavior unchecked, `clean_room_replayed` records replay, and `critic_asserted` adds an alignment assertion whose author identity is unverified. No level overrides `partial`.
