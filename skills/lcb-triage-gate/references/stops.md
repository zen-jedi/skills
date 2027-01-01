# When a write is denied or lane hints conflict

**Evidence** — Use the current triage output for the requested paths. Read `lane`, `plan_required`, `next_steps`, `warnings` and the triggered criteria. A scope left over from another invocation cannot supply missing evidence.

**Diagnosis** — A triggered criterion is a warning. Report the exact contract at risk, a missing oracle or an unsafe revert before editing. If triage itself failed, report the error and restore the missing input before rerunning. Never infer Direct from an empty result. Where ordinary lane hints overlap, use the returned lane.

**Decision** — A lane selects the workflow and leaves implementation and verification outstanding. `scope_state_tampered` ends the work: no command lifts it. A human checks what changed the scope state, removes it by hand and runs triage again.

## When a protected write is denied

Check `protected_paths` in the committed policy. No lane grants an
exception. For instance, a project can protect `AGENTS.md` and
`CLAUDE.md`. Respect the hook refusal. Leave the edit to an authorized
maintainer.

CI checks such a change against the base policy. For an authorized committed
change, inspect `guard --mode ci --base-ref <base> --run-verify`, review
each path and have the designated signer use that report's exact
`approval_request.message`. CI binds the base and the changed protected
entries including modes, content IDs and deletions. A different base or
a neighboring protected file needs its own matching request. Removing the
tag removes the waiver. A CI signature never opens the local write hook
and leaves the required verification commands in force.
