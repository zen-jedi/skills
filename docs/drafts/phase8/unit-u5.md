### P8.U5 Removing a worktree waits until its sandbox mount points are gone

**Closes.** `docs/FOLLOWUPS.md:171`, P7.U1 review of `b4bbbda`.

**Why.** On this base, `worktree.py:564` accepts the land-check for a merged worktree with an empty untracked `.bash_profile`. Lines 581–596 then delete the worktree's private `.lcb/`. Git at line 599 refuses the remaining untracked file. The worktree stays registered, but it has lost its state. A reader can safely ignore a temporary mount point while determining what changed. A command that removes the entire directory must wait for the mount owner to release it.

**Contract.**

- Run the existing main-worktree and land-check gates first. A real dirty file, unmerged work or a stale verification receipt keeps its existing refusal. A host placeholder still gives a clean land-check and status.
- After land-check passes and before touching `.lcb`, check for Git-visible tracked or untracked changes outside the top-level `.lcb`, including untracked files inside new directories. Use the target worktree and its normal Git ignore rules. Read the status successfully before proceeding. A nonempty result gives exit 3 and a remove report with `ok: false`, `removed: false`, `lcb_cleaned: false`, and `reasons: ["worktree_not_clean_for_removal"]`.
- On this refusal the state, mount point and registration stay in place. The command neither unlinks a mount point nor calls Git with force. This applies in the host view and in a mount namespace with a live bind: an attempt to unlink the mounted name there can fail with EBUSY. The host cannot infer from an empty regular file that the sandbox has finished using it.
- A repeat while the path is present gives the same refusal. Once the mount owner clears it, retry runs the ordinary removal: exit 0, the worktree is gone, `removed: true`, and `lcb_cleaned: true` when state was present. The branch remains. A clean worktree containing only private state still removes normally.

**May touch.** `scripts/lib/worktree.py`, only the pre-cleanup portion of `handle_worktree_remove`. No change to the shared placeholder predicate, readers, Git ignore files or sandbox profile.

**Acceptance.** `tests/acceptance/phase8/test_u5_worktree_remove_atomic.py` creates a real linked worktree through lcb. It stores a nested binary sentinel under `.lcb/`, and checks its exact bytes after a refusal.

- Host cases: top-level `.bash_profile` (0444), nested `pkg/.vscode` (0644) and the missing policy path `deploy/` (0444). Land-check gives zero dirty files and no reasons. Two removals preserve the inode, mode, file size, sentinel and registration. Removing the fixture file and retrying succeeds.
- Namespace case: bind `/dev/null` over `.bash_profile` with `unshare -rm` and call remove while the bind is active. Inspect the refusal and state; after the namespace exits and its host placeholder is removed, retry succeeds. Qualification requires one run with zero skips.
- Controls: a one-byte `.bash_profile` retains the earlier `dirty_worktree` refusal and its contents; a clean linked worktree with state removes and leaves its branch available.

**Evidence.** Drafted by Codex on a standalone clone of `phase8-draft@b165fd3`; rerun by the lead. On the unchanged code 4 failed and 2 passed. In each failing case, including the active bind, reading the sentinel after the refusal raised `FileNotFoundError`. The prototype adds one Git status read after land-check, excludes just the top-level private state using a pathspec and leaves the existing non-force removal intact. With it, 6 passed, 0 skipped, including the real namespace case. The temporary test repositories were removed after both runs.

**Left out.** This is a preflight for changes already visible to Git. It does not make Git registration and filesystem deletion a transaction. A new file created after preflight, a worktree lock, I/O failures, or mount points entirely inside ignored paths (including private state) need a broader design if state must survive those failures as well. No polling, automatic unmount, change to ignored-file removal, or automatic deletion of a stale empty file. Landing remains a read-only decision about project changes.

**Owner decisions.** Adopt an immediate retriable refusal instead of deleting ambiguous host files; approve the reason name. The outline reserves U5 for a deferred JUnit unit; this draft uses the requested filename. Assign the permanent number before freezing either unit.
