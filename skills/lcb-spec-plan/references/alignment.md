# When the critic cannot confirm a claim

**Evidence** — Separate `project spec-check` from `project align-verify`. The former checks the spec. The latter binds the returned review to the spec and packet.

**Diagnosis** — For a `spec_id` or `packet_id` mismatch, regenerate the packet for the intended input and request a fresh review. Never transplant identifiers. For missing or duplicate claim coverage, return the packet for one verdict per claim. For a non-aligned verdict or missing cases, ask about the highest-risk unresolved requirement first. Refresh dependent checks after an answer changes the spec.

**Decision** — Record `aligned` only after successful alignment verification. `critic_asserted` describes the review and leaves reviewer identity unverified. Keep owner approval and executable wave oracles separate. An absent review stays `NOT_RUN`. Do not slice an unapproved project spec.
