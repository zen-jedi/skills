# When the critic cannot confirm a claim

**Evidence** — Separate `project spec-check` from `project align-verify`. The former checks the spec. The latter binds the returned review to the spec and packet.

**Diagnosis** — For a `spec_id` or `packet_id` mismatch, regenerate the packet for the intended input and request a fresh review. Never transplant identifiers. For missing or duplicate claim coverage, return the packet for one verdict per claim. For a non-aligned verdict or missing cases, ask about the highest-risk unresolved requirement first. Refresh dependent checks after an answer changes the spec.

**Decision** — Record `aligned` only after successful alignment verification. `critic_asserted` describes the review and leaves reviewer identity unverified. Keep owner approval and executable wave oracles separate. An absent review stays `NOT_RUN`. Do not build from an unapproved project spec.

## Before requesting a signature

Read `advisory_prompts`. Compare contradictory expectations only after
matching the complete input history from a fresh state. The first step has
index 1. For example, `list` after `put z` can legitimately differ from
`list` in an empty store. Equal inputs and different JSON types, exits or
stream expectations deserve clarification. A contradiction across waves
is still visible because each case starts fresh.

If a result should vary, try a second successful input with a different
answer. For signed addition, `1 + 2 = 3` alone also accepts a program that
always returns 3. Add `-2 + 3 = 1` and check zero. Keep a deliberately
constant result when the source requires it. Cues leave the draft, signing
request and alignment packet ID intact. They cannot validate the arithmetic.

Use the existing decision answer for a short, owner-confirmed reason when
a choice is irreversible, grants an exception or rejects an alternative.
Record the constraint and its consequence. Keep proposals awaiting an
answer outside the approved decisions. Never infer consent from silence.
