# P9.U1 — Recheck both project writers under the target lock

Draft for owner review, 7 December 2026. The phase-wide input grammar, authority provisioning, exit and owner decisions are in `docs/drafts/phase-9.md` (after freeze, `docs/specs/phase-9.md`). Paths with line numbers refer to `cb63057`.

**Dependencies.** Independent.

**May touch.** `scripts/lib/project.py` and `scripts/lib/build.py`. The existing entry-point guards in `scripts/lcb.py` stay in effect.

## Contract

Both `project init` and `project build` must discover an enclosing Git worktree before creating a missing child. Refuse with exit 3 `nested_project` and preserve every component of the requested path. Acquire the target directory lock before acting on a repository that appeared after entry-point preflight. If a Git directory now exists, run the existing safe-config, Git-directory identity and files-ref-storage checks against that exact target before bootstrap, existing-run lookup or provider contact. Preserve their own refusal codes. An ordinary standalone directory or eligible unborn repository remains a valid target. An interrupted initialization still uses the project's private base.

The acceptance file calls both writers on a two-level missing child. Its lock test synchronizes an ordinary `git init` subprocess with the writer immediately before the lock is taken. Each of the three guards is instrumented separately to attempt a second nonblocking lock, verify that it is held, and stop the operation. The new repository has no refs, index entries or project files. This gives a deterministic ordering check on the actual command entry points.

## Evidence and acceptance

FOLLOWUPS 147 and 168. Entry-point preflight is at `scripts/lcb.py:150`. Bootstrap and the two existing lock sites are at `scripts/lib/project.py:188`, `scripts/lib/project.py:429` and `scripts/lib/build.py:346`.

Acceptance file: `docs/drafts/acceptance/phase9/test_u1_project_preconditions.py`. Move the whole acceptance directory at freeze so its installation and signing fixtures travel with the tests.

| Control | Result |
|---|---|
| Unchanged implementation | 8 failed, 0 passed, 0 skipped |
| With dependencies and `p9u1-prototype.diff` | 8 passed, 0 skipped |
| Prototype size | 31 added and 20 removed lines |

The prototype is a reference for this unit. Apply only the dependencies listed above before running this acceptance file.
