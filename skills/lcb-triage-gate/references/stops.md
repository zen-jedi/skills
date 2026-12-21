# When triage stops or lane hints conflict

**Evidence** — Use the current triage output for the requested paths. Read `lane`, `plan_required`, `next_steps` and the triggered criteria. A scope left over from another invocation cannot supply missing evidence.

**Diagnosis** — Exit 4 with `stop_for_human` takes precedence over a small file count. Report the exact contract at risk and `approval_request.message`. If triage itself failed, report the error and restore the missing input before rerunning. Never infer Direct from an empty result. Where ordinary lane hints overlap, use the returned lane. A missing oracle or unsafe revert still requires a human decision.

**Decision** — Stop without edits on a hard stop. Only after an authorized signer supplies the matching signed tag may you repeat triage for the same targets with `--approval <tag>`. Recheck the result. A lane selects the workflow and leaves implementation and verification outstanding.

## When triage is direct but a protected write is denied

Check `protected_paths` in the committed policy. A direct lane by itself
grants no exception. For instance, a project can protect `AGENTS.md` and
`CLAUDE.md` while triage emits no local approval request for either.
Respect the hook refusal. Leave the edit to an authorized maintainer.
Do not manufacture a stop or ask for a tag when no request was issued.

A local approval binds the base, targets and triggered criteria. CI checks
a different request against the base policy. For an authorized committed
change, inspect `guard --mode ci --base-ref <base> --run-verify`, review
each path and have the designated signer use that report's exact
`approval_request.message`. CI binds the base and the changed protected
entries including modes, content IDs and deletions. A different base or
a neighboring protected file needs its own matching request. Removing the
tag removes the waiver. A CI signature never opens the local write hook
and leaves the required verification commands in force.
