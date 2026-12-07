# P9.U1 — Recheck both project writers under the target lock

Round 3 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** Independent.

**May touch.** `scripts/lib/project.py` and `scripts/lib/build.py`. The existing entry-point guards in `scripts/lcb.py` stay in effect.

## Contract

Both writers detect an enclosing Git worktree whenever its root is a strict ancestor of the target, including missing, existing empty and existing occupied directories. For legacy `project init --brief` this deliberately changes the existing nested-directory JSON code from `project_not_empty` to `nested_project`. A standalone occupied directory retains `project_not_empty`. A repository whose root equals the target receives the normal eligibility checks, even if physically nested. Refuse with exit 3 `nested_project` and preserve every component of the requested path. Acquire the target directory lock before acting on a repository that appeared after entry-point preflight. If a Git directory now exists, run the existing safe-config, Git-directory identity and files-ref-storage checks against that exact target before bootstrap, existing-run lookup or provider contact. Preserve their own refusal codes. An ordinary standalone directory or eligible unborn repository remains a valid target. An interrupted initialization still uses the project's private base.

Acceptance synchronizes Git initialization at acquisition of the directory lock and checks the public refusal for an invalid config, commondir or reftable. It records coordinator calls and inspects the untouched target. The existing-directory cases compare filenames and contents before and after refusal.

## Evidence and acceptance

FOLLOWUPS 147 and 168. Entry-point preflight is at `scripts/lcb.py:150`. Bootstrap and the two existing lock sites are at `scripts/lib/project.py:188`, `scripts/lib/project.py:429` and `scripts/lib/build.py:346`.

Review 13 and the owner’s U1 decision. The lock rendezvous exercises the real config, commondir and ref-format failures. Directory-content checks cover the existing JSON-code change.

Acceptance file: `docs/drafts/acceptance/phase9/test_u1_project_preconditions.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 8 failed, 3 passed, 0 skipped |
| With dependencies and `p9u1-prototype.diff` | 11 passed, 0 skipped |
| Prototype size | 31 added and 20 removed lines |
