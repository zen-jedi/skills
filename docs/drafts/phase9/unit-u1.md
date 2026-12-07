# P9.U1 — Recheck both project writers under the target lock

Round 5 draft for owner review. Read the shared input, approval and command-result contracts in `docs/drafts/phase-9.md`. Repository evidence below refers to `cb63057`.

**Dependencies.** Independent.

**May touch.** `scripts/lib/project.py` and `scripts/lib/build.py`. The existing entry-point guards in `scripts/lcb.py` stay in effect.

## Contract

Both writers detect an enclosing Git worktree whenever its root is a strict ancestor of the target, including missing, existing empty and existing occupied directories. For legacy `project init --brief` this deliberately changes the existing nested-directory JSON code from `project_not_empty` to `nested_project`. A standalone occupied directory retains `project_not_empty`. A repository whose root equals the target receives the normal eligibility checks, even if physically nested. Refuse with exit 3 `nested_project` and preserve every component of the requested path. When the target lies inside a linked `git worktree add` checkout (unrecorded by `lcb worktree create`), exit 3 `foreign_git_dir` takes precedence over `nested_project` and nothing is created. Acquire the target directory lock before acting on a repository that appeared after entry-point preflight. Immediately after acquiring the lock, re-check `git_dirs(root)` so that if an ancestor became a Git repository concurrently, both writers refuse with exit 3 `nested_project` without modifying the ancestor or contacting a provider; empty directories created before the concurrent ancestor `git init` may remain. If a Git directory now exists at the target, run the existing safe-config, Git-directory identity and files-ref-storage checks against that exact target before bootstrap, existing-run lookup or provider contact. Preserve their own refusal codes. An ordinary standalone directory or eligible unborn repository remains a valid target. An interrupted initialization still uses the project's private base.

Acceptance synchronizes Git initialization at acquisition of the directory lock by hooking `fcntl.flock` via attribute lookup on the `fcntl` module (not `from fcntl import flock`), checking the public refusals for an invalid config, commondir, reftable, or concurrently initialized ancestor repository. It records coordinator calls and inspects the untouched target and ancestor. Existing-directory cases cover both writers and compare filenames and contents before and after refusal, alongside a nested own-repository root eligibility check.

## Evidence and acceptance

FOLLOWUPS 147 and 168. Entry-point preflight is at `scripts/lcb.py:150`. Bootstrap and the two existing lock sites are at `scripts/lib/project.py:188`, `scripts/lib/project.py:429` and `scripts/lib/build.py:346`.

Review 13, the owner’s U1 decision, and Owner Decision 2 (7 December 2026). The lock rendezvous exercises the real config, commondir, ref-format, and concurrent-ancestor failures. Directory-content checks cover both writers and the existing JSON-code change.

Acceptance file: `docs/drafts/acceptance/phase9/test_u1_project_preconditions.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation | 9 failed, 7 passed, 0 skipped |
| With dependencies and `p9u1-prototype.diff` | 16 passed, 0 skipped |
| Prototype size | 34 added and 22 removed lines |
