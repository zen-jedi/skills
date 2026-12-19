# When triage stops or lane hints conflict

**Evidence** — Use the current triage output for the requested paths. Read `lane`, `plan_required`, `next_steps` and the triggered criteria. A scope left over from another invocation cannot supply missing evidence.

**Diagnosis** — Exit 4 with `stop_for_human` takes precedence over a small file count. Report the exact contract at risk and `approval_request.message`. If triage itself failed, report the error and restore the missing input before rerunning. Never infer Direct from an empty result. Where ordinary lane hints overlap, use the returned lane. A missing oracle or unsafe revert still requires a human decision.

**Decision** — Stop without edits on a hard stop. Only after an authorized signer supplies the matching signed tag may you repeat triage for the same targets with `--approval <tag>`. Recheck the result. A lane selects the workflow and leaves implementation and verification outstanding.
