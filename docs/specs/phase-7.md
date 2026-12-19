# Phase 7: the sandbox's mount points in every reader, and defects the reviews left open

**Goal.** Phase 6 taught the tree hash, `triage` and guard to leave out the mount points Claude Code's Linux sandbox leaves on the host. Two more readers, `worktree land-check` and `ground --diff`, still count them, and the Gemini hook still denies every write while one is there. Each listing also reads the policy once per empty file. Phase 7 closes those, plus three defects from phase 6's reviews: a lone surrogate from OpenCode that lcb saves as `?` and then verifies, a failed config read called a ref storage, and a library README that does not describe phase 6's additions.

**Exit criterion.**
- All files in `tests/acceptance/phase7/` pass, every Phase 7 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 6 acceptance keeps passing; phase 7 replaces no frozen test.
- Every namespace case in `tests/acceptance/phase7/` has been run once with **zero skips** on a host where `unshare -rm` works, and the OpenCode cases with `node` on PATH. Each unit commit whose acceptance file has such cases records the collected, passed and skipped counts.
- A human has done the check under "Human checks for the exit".

**Source.**
- `docs/FOLLOWUPS.md` lines 101, 102, 121, 148, 149, 150, 156, 159, 161 and 163.
- Codex's read-only triage of `docs/FOLLOWUPS.md` on `main@043d579` (on the Codex host: `/var/tmp/lcb-followups-triage-jYyHGlXY/report.md`). It reproduced lines 101, 102, 156, 159, 161 and 163 and grouped them; it also lists 55 open discrepancies in 21 groups, most of them left for later phases (*Deliberately not*).
- Three scratch drafts, each with a prototype, on standalone clones of `main@043d579` (*Evidence*).

**Order.** U2 lands after U1: its acceptance counts policy reads in U1's two readers. The other units are independent.

### P7.U1 `worktree land-check`, `worktree status` and `ground --diff` leave out the sandbox's mount points

**Closes.** `docs/FOLLOWUPS.md` lines 101, 102 and 159 (P1.U3's two notes and P6.U7's draft note).

**Why.** P2.U3, P6.U7 and P6.U8 made one predicate, `git_ops.is_sandbox_placeholder(root, rel, untracked=True)`, decide which untracked paths are the sandbox's mount points: the `/dev/null` character device inside the sandbox, and on the host an empty single-link regular file at one of Claude Code's 23 names or at an exact path lcb's profile denies. The tree hash, triage's two lists and guard's untracked list use it. Two more readers list untracked files and do not:
- `worktree._count_dirty_excluding_lcb` gives `land-check`'s `dirty_worktree` and `worktree status`'s `dirty_count`. On `main@043d579`, an empty untracked `.bash_profile` turns `worktree land-check` from exit 0 into exit 3 `dirty_worktree`. `worktree remove` runs the same check. So a host `land-check` that runs while a sandboxed command runs in that worktree fails closed. The function also runs `git status` without `--untracked-files=all`, so a new directory shows as one `dir/` entry. That entry hides whether the directory holds only mount points, and it counts as one change whatever it holds.
- `ground._collect_diff_changes` lists untracked files for `ground --diff` on the working tree. A mount point at a source path, such as a locked test that does not exist yet (`tests/test_later.py`), shows up in `changed_source_files`. Its ancestor `README.md` is then checked, so a stale mention there makes `ground --diff` exit 3, where without the mount point nothing changed and nothing was checked.

No other reader in `worktree.py` or `ground.py` lists untracked files. `land-check`'s freshness check already goes through the tree hash. `git_ops.unstorable_in_tree` walks the tree for `verify` and already leaves out the character device (it never needs the host form, because an empty regular file is storable).

**Contract.**
- **One decision, two more readers.** Both readers leave out an untracked path when `is_sandbox_placeholder(root, rel, untracked=True)` holds, as triage's `_dirty_status_paths` does:
  - `worktree._count_dirty_excluding_lcb`, and through it `worktree land-check` (`dirty_count`, `dirty_worktree`), `worktree remove` and `worktree status`;
  - `ground._collect_diff_changes`, and through it `ground --diff`'s `changed_source_files`, the docs linked to them, and its exit code.
- **The dirty count counts files.** `_count_dirty_excluding_lcb` reads `git status --porcelain -z --untracked-files=all`. Each untracked file is one entry, as in triage. A new directory with three real files counts 3, not 1. Tracked entries and renames count as before, and `.lcb/` stays out.
- **Nothing else changes:**
  - Only untracked paths count. An emptied tracked file is still dirty.
  - Anything that is not such a file is still a change: a one-byte file at a Claude Code name, a symlink, a hard-linked empty file, an empty file at a name nobody protects (`notes.txt`, an `__init__.py`), an empty file beside a policy path (`config/secret.json.bak`), and a real file in the same new directory as mount points.
  - A path a later commit drops from the policy is no longer a mount point (P6.U8: the policy at `HEAD` decides).
  - `ground --diff` with a commit range (`A..B`) lists no untracked files, as before.
- **Docs.** `scripts/lib/README.md` contains this sentence, verbatim: "`worktree land-check`, `worktree status` and `ground --diff` leave out the same placeholders as the tree hash, and the worktree dirty count counts each untracked file".

**May touch.**
- `scripts/lib/worktree.py`: only `_count_dirty_excluding_lcb` and its imports.
- `scripts/lib/ground.py`: only the untracked loop in `_collect_diff_changes` and its imports.
- `scripts/lib/README.md`: the sentence.

**Acceptance.** `tests/acceptance/phase7/test_u1_worktree_ground_placeholders.py`. The fixture is P6.U8's: a born `HEAD` whose policy protects `migrations/**`, `config/secret.json`, `LICENSE`, `deploy/` and `vendor/**` and locks `tests/test_app.py` and `tests/test_later.py`. The host view is made with `touch` and `chmod`, in mode `0444` and `0644`. The host set is `.bash_profile`, `pkg/.vscode` and `pkg/.idea` in a new directory, `.claude/settings.local.json` in a new directory, and the policy paths `tests/test_later.py`, `config/secret.json` and `deploy`. Each case pins the answer it expects.
- **The host form is not a change.**
  - `worktree land-check` on the main worktree gives exit 0, `ok: true`, `dirty_count: 0`, no reasons, before and with the host set;
  - with no policy, an empty `.lcb-policy.json` and `.bashrc` give the same;
  - `worktree status` gives the main worktree `dirty_count: 0`;
  - in a worktree `lcb worktree create` made, `land-check` and `worktree status` give the same;
  - `ground --diff HEAD` gives exit 0, `ok: true`, no changed source file and no linked doc;
  - with a committed `README.md` that mentions a missing `src/gone.py`, `ground --diff HEAD` still gives exactly that, before and with the host set.
- **The sandbox form is not a change.** With `/dev/null` bound over `.bash_profile`, `pkg/.vscode` and `tests/test_later.py` (`unshare -rm`), `land-check` and `worktree status` give the same. With it bound over `tests/test_later.py` and `.claude/loop.md`, `ground --diff HEAD` gives the same. These cases skip with a reason when `unshare -rm` does not work.
- **Still one dirty file.** `land-check` gives exit 3, `ok: false`, `dirty_count: 1`, reasons `["dirty_worktree"]`, and `worktree status` gives `dirty_count: 1`, for each of: a one-byte `.bash_profile`; a `.bash_profile` symlink to an empty tracked file; a hard-linked empty `.bash_profile`; an empty `notes.txt`; an empty `pkg/m0/__init__.py`; an empty `config/secret.json.bak`; an emptied tracked `src/app.py`; a real `pkg/real.py` next to empty `pkg/.vscode` and `pkg/.idea`.
- **The count counts files.** Three real files in a new directory (`newpkg/a.py`, `newpkg/b.py`, `newpkg/sub/c.py`) give `dirty_count: 3`. Files under `.lcb/` give 0.
- **`ground` still reports a real source file.** A non-empty `tests/test_later.py` and an empty `src/extra.py` are both in `changed_source_files`, the root `README.md` is linked, and its stale mention makes `ground --diff` exit 3.
- **The policy at `HEAD` decides.** After a commit drops `LICENSE` from the policy, an empty `LICENSE` gives `dirty_count: 1`.
- **The docs sentence**, verbatim.

**P7.U1 evidence.** On the clone, about 15 lines in `worktree.py` and `ground.py` and one README sentence. `_count_dirty_excluding_lcb` adds `--untracked-files=all` and skips a `??` entry the predicate holds for; `ground` skips such a path in its untracked loop.
- All 24 U1 tests pass with the change. On the unchanged code 13 of the 24 fail. The 11 that pass are the controls ("still one dirty file", `.lcb/`, `ground`'s real file, the policy at `HEAD`): today's code counts those too, and the eighth control passes only because git shows `pkg/` as one entry.
- No existing test changes. `tests/unit/test_worktree.py` pins `dirty_count` 0 and 1 for cases whose count does not depend on `--untracked-files=all`.

### P7.U2 One read of the policy per untracked listing

**Closes.** `docs/FOLLOWUPS.md` line 163 (P6.U8's review).

**Why.** P6.U8 made an empty single-link untracked file at an exact path the profile denies a placeholder. `is_sandbox_placeholder` checks Claude Code's list first and then calls `sandbox.profile_denied_paths(root)`, which reads the policy at `HEAD` (`policy.read_policy_at`: `rev-parse`, `ls-tree`, and `cat-file` when there is a policy). It does that for every empty single-link untracked file not on Claude Code's list. So every listing costs three git calls per new empty file, such as an `__init__.py`. On `main@043d579`, `run status` over 0, 1, 10 and 50 empty `pkg/mN/__init__.py` makes 28, 31, 58 and 178 git calls; over 50 files that is 50 reads of the same policy. Every hook, `guard`, `triage` and `verify` pays the same per listing.

**Contract.**
- **At most once per listing.** A listing that applies the predicate to the untracked paths it got from one git call reads the policy at `HEAD` for the profile's paths at most once, and only when a path needs it: an empty single-link regular file that is not on Claude Code's list. A one-byte file, a file at a Claude Code name, a character device and a missing path need no read.
- **Nothing is kept between listings.** The next listing reads the policy again. After a commit that changes the policy, the next listing (the next command) uses the new one.
- **The listings.** The tree hash (`compute_tree_hash`), triage's two lists, guard's untracked list, and U1's two readers (`worktree._count_dirty_excluding_lcb`, `ground._collect_diff_changes`).
- **Same selection.** Which paths are left out does not change: P6.U7, P6.U8 and U1 still hold.
- **`is_sandbox_placeholder(root, rel, untracked=True)` keeps working on its own** for a single path, with one read per call.
- **Docs.** `scripts/lib/README.md` contains this sentence, verbatim: "Each untracked listing reads the policy at `HEAD` for these paths at most once".

**May touch.**
- `scripts/lib/git_ops.py`: the predicate, a per-listing helper, and `compute_tree_hash`'s placeholder list.
- `scripts/lib/triage.py`: only the placeholder test in its two untracked lists, and its imports.
- `scripts/lib/guard.py`: only the placeholder test in `_git_nul_paths`, and its imports.
- `scripts/lib/worktree.py` and `scripts/lib/ground.py`: only U1's placeholder test.
- `scripts/lib/README.md`: the sentence.

**Acceptance.** `tests/acceptance/phase7/test_u2_one_policy_read_per_listing.py`. Every case runs lcb as a plain host process with `GIT_TRACE` set to a file. `run_git` passes the variable through (it copies `os.environ`), and so does the helpers' `clean_env`. A policy read is a traced `git ls-tree ... -- .lcb-policy.json`, the call `read_policy_at` makes. The fixture is U1's, with a started run. The new files are empty `pkg/mN/__init__.py`: each one needs the policy and none is a placeholder.
- **Many files, one read per listing.** For each of `run status`, `worktree land-check`, `worktree status`, `ground --diff HEAD`, `guard --mode cli` (with a scope) and `triage --dry-run`, with and without a policy at `HEAD`, over 0, 1 and 10 files:
  - 10 files cost exactly as many policy reads as 1 file;
  - 1 file costs between 1 and 3 reads more than none (one per listing; the most any of these commands makes is 2);
  - for `run status`, `land-check` and `worktree status`, whose other git calls do not depend on the files, 10 files cost exactly as many git calls as 1, and 1 file costs 3 more git calls per read with a policy and 2 without.
- **The P6.U8 review's case.** Over 50 empty `__init__.py`, `run status` stops with `working_tree_changed` (they are changes), after exactly 1 more policy read and 3 more git calls than with none.
- **No read when no path needs one.** Over 10 one-byte files, and over 10 empty files at a Claude Code name (`pkg/mN/.vscode`), `run status`, `land-check` and `worktree status` make exactly the reads and git calls they make over none.
- **The next listing sees a new policy.** An empty `NOTICE` gives `land-check` `dirty_count: 1`. After a commit adds `NOTICE` to the protected paths, an empty `NOTICE` gives exit 0 and `dirty_count: 0`, and `run status` on a run started after that commit gives `claim`.
- **Same selection.** Over 10 empty `__init__.py` plus empty files at `tests/test_later.py`, `config/secret.json`, `LICENSE` and `deploy`, `land-check` gives `dirty_count: 10`.
- **The docs sentence**, verbatim.

**P7.U2 evidence.** On the clone, about 30 lines in `git_ops.py` and one or two lines each in `triage.py`, `guard.py`, `worktree.py` and `ground.py`. `git_ops.untracked_placeholder_test(root)` returns the predicate for one listing; it reads `profile_denied_paths` the first time a path needs it and keeps the set only in that function. `is_sandbox_placeholder` takes an optional `denied` callable; without one it reads the policy as before.

Policy reads (traced `ls-tree` of the policy) over 0, 1 and 10 empty `__init__.py`, with the policy:

| Reader | `main` | Prototype |
|---|---|---|
| `run status` | 1 / 2 / 11 | 1 / 2 / 2 |
| `worktree land-check` | 0 / 0 / 0 (no predicate before U1) | 0 / 1 / 1 |
| `worktree status` | 0 / 0 / 0 (no predicate before U1) | 0 / 1 / 1 |
| `ground --diff HEAD` | 0 / 0 / 0 (no predicate before U1) | 0 / 1 / 1 |
| `guard --mode cli`, with a scope | 0 / 2 / 20 | 0 / 2 / 2 |
| `triage --dry-run` | 3 / 5 / 23 | 3 / 5 / 5 |

All git calls of `run status`: `main` 28 / 31 / 58 (178 over 50), prototype 28 / 31 / 31 (31 over 50). Without a policy at `HEAD` a read costs 2 calls (`rev-parse`, `ls-tree`): prototype 27 / 29 / 29. `ground`'s own git calls still grow with each changed source file (it reads the file at the base), which is outside this unit.
- All 22 U2 tests pass with the change. On the unchanged code 16 of the 22 fail; the 6 that pass are the no-read cases, which hold today because nothing reads the policy there. On U1's change alone (U1's two readers calling `is_sandbox_placeholder` per path), the 12 many-files cases and the 50-file case fail and the others pass; U2 therefore lands after U1, and its acceptance assumes U1's readers.
- No existing test changes.

### P7.U3 The Gemini hook and the OpenCode plugin let `guard` decide whether a scope is active

**Closes.** The P6.U6 review line on other harnesses (`docs/FOLLOWUPS.md`, 2026-12-05, "the Gemini hook ... and the OpenCode plugin ... choose whether to call `guard` from whether `.lcb/scope.json` exists").

**Why.** P6.U6 made lcb read an empty `.lcb/scope.json` with no record as no scope, because Claude Code's Linux sandbox leaves exactly that file on the host while a sandboxed command runs (mode `0444`, one link; seen live twice, see P6.U6's *Why*). P6.U6 left the two other adapters alone. Both decide in their own code whether to start `guard`, and they decide from the file's existence. In a repository that Claude Code and one of them drive at once, the other harness's hook fires in that window. On `main@043d579`:
- **Gemini** (`adapters/gemini/hooks/hooks.json`). Its `BeforeTool` hook on `write_file|replace|run_shell_command` runs `guard --mode cli --no-require-verify` when `[ -f .lcb/scope.json ]`, and turns any non-zero exit into a denial (exit 2, "LCB guard: the working tree breaks the active scope"). `cli` mode has no "no scope" answer: with the placeholder, `guard` exits 2 `missing_scope`. So the installed hook command goes from exit 0 `{}` to exit 2 for every write and shell call for as long as the sandboxed command runs, and back once it ends. A Gemini session beside a Claude Code session cannot write while Claude runs a test.
- **OpenCode** (`adapters/opencode/index.mjs`). `isGuarded` starts `guard` when anything is at `.lcb/scope.json` (by `lstat`), or at the top level at `.lcb-policy.json` or `<git-dir>/lcb`; `guard --mode hook-opencode-pretool|hook-opencode-stop` then decides through `triage.scope_state`. So the answer is already right: the placeholder (and P6.U7's and P6.U8's mount points at `<git-dir>/lcb` and `.lcb-policy.json`) is allowed, as without it. What changes is the route: two tool calls and one `session.idle` in that window start `guard` three times instead of none. Each costs one Python start, and a broken lcb install then denies (the plugin fails closed) where it would have allowed.

The Gemini hook is the only one of the two that gives a different answer, and the reason is that it judges the file itself. The fix keeps one decision, P6.U6's, in Python: an adapter may skip `guard` only when nothing is at the path, and otherwise asks `guard`, which knows `scope_state`.

**Contract.**
- **One decision.** An adapter's own test of the file system only decides whether to start `guard`, never whether a scope is active. It starts `guard` whenever anything is at `.lcb/scope.json` (by `lstat`: a regular file of any size, a symlink, a directory, a FIFO), and `guard` gives the answer. An adapter never reads the file, its size or its link count.
- **Gemini.** The hook command:
  - starts Python only when `[ -e .lcb/scope.json ] || [ -L .lcb/scope.json ]` holds in the hook's working directory (the project's top level, as today). With nothing there it prints `{}` and exits 0 without starting Python, as today;
  - otherwise runs `python3 "${extensionPath}/scripts/lcb.py" guard --mode pre-commit --no-require-verify` with `LCB_REQUIRE_SCOPE` set to the empty string, stdout discarded. Exit 0 gives `{}` and exit 0. Any other exit gives today's denial, unchanged: nothing on stdout, exit 2, and the same stderr message.
  - `pre-commit` mode evaluates an active scope exactly as `cli` does; the only mode-dependent branches of `guard._evaluate_guard` are the no-scope answer (`pre-commit` and `pre-push` pass with `skipped: no_scope`, `ci` checks the policy, `cli` exits 2 `missing_scope`) and `pre-push`'s dirty-tree check. So every state with an active scope, a tampered one included, gets the answer it gets today, and only "no scope" changes: from a denial to `{}`.
  - `LCB_REQUIRE_SCOPE` is cleared because the hook already allows when nothing is at the path, whatever that variable says; with it set, the placeholder would still deny (`missing_scope`), and the placeholder must get the absent file's answer.
- **The answers, Gemini.**

  | At `.lcb/scope.json` (no record unless stated) | Today | After |
  |---|---|---|
  | nothing | `{}`, no Python | `{}`, no Python |
  | empty regular file, one link (`0444` or `0644`) | exit 2 (`missing_scope`) | `{}` |
  | the same, with `LCB_REQUIRE_SCOPE=1` | exit 2 | `{}` |
  | a scope from `triage`, tree inside it | `{}` | `{}` |
  | a scope from `triage`, a change outside `allowed_paths` | exit 2 | exit 2 |
  | empty file under a record (tampering) | exit 2 | exit 2 |
  | `"\n"`, `{}`, `{not json`, a symlink to an empty file, a hard-linked empty file | exit 2 (`invalid_scope`) | exit 2 |
  | a directory or a FIFO | `{}` (`-f` is false) | exit 2 (`invalid_scope`, as `guard` and every Claude Code hook already say since P6.U6) |

  Only something at `.lcb/scope.json` starts Python. An empty `<git-dir>/lcb` or `.lcb-policy.json` alone leaves the hook at `{}` without Python, as today.
- **OpenCode keeps its code.** `index.mjs` already asks `guard` whenever its `lstat` finds anything at one of its three paths, so it already meets the rule above. This unit pins what it does: with any of P6's host mount points the plugin allows each call and the stop, as without it, and asks `guard` once per guarded call and per `session.idle`; a policy, a real scope, a tampered scope and an unusable record (a one-byte `<git-dir>/lcb`) are still enforced. It does not repeat P6.U6's test in JavaScript (*Deliberately not*).
- **What this costs.**
  - Gemini: no new Python start where nothing is at the path, so a repository that does not use lcb pays nothing, as today. While the placeholder is there, one Python start per `BeforeTool` call, as today; the answer changes.
  - OpenCode: while any mount point is there, one Python start per guarded call and per idle (about 1 s each on the evidence host at load average 52; 6 ms for the hook with nothing at the path), and a broken lcb install denies in that window.
  - Gemini: a directory or a FIFO at `.lcb/scope.json` with no record now denies, as `guard` does. The sandbox never leaves either there: where `.lcb/` exists it leaves an empty file, and where `.lcb/` is missing it makes `.lcb` itself an empty directory (P6.U8's *Why*), so nothing is at `.lcb/scope.json`.
- **Nothing else changes.** `scripts/` is unchanged; `guard` already gives every answer above. The Gemini hook still reads neither the tool call nor the policy nor the record (*Deliberately not*). The OpenCode plugin's code is unchanged.
- **Docs.** `adapters/gemini/README.md` and `adapters/opencode/README.md` each contain this sentence, verbatim: "An empty `.lcb/scope.json` with no record is no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs, and `guard`, not the adapter, decides." The Gemini README says when the hook starts Python and which `guard` mode it runs. The OpenCode README describes `isGuarded` (it still names `hasActiveScope`, a helper the plugin no longer has, and says the plugin runs only when `.lcb/scope.json` exists).

**May touch.**
- `adapters/gemini/hooks/hooks.json`: the hook's `command` and `description`. Its matcher, name, type and timeout stay.
- `adapters/gemini/README.md`: the sentence and the hook's rule.
- `adapters/opencode/README.md`: the sentence, `isGuarded` in place of `hasActiveScope`, and the invariant and side-effect bullets that describe it.

**Acceptance.** `tests/acceptance/phase7/test_u3_adapter_scope_placeholder.py`. The Gemini hook runs exactly as `hooks.json` writes it, with `${extensionPath}` replaced by the checkout (Gemini CLI substitutes it), through `sh -c` from the repository's top level, with a `BeforeTool` payload on stdin. The OpenCode plugin is imported by `node` from `adapters/opencode/index.mjs` and driven through its real `tool.execute.before` and `event` callbacks. Both find `python3` on PATH as a shim that runs this interpreter and records each call, so each case counts the `guard` calls. Every case runs on the host; the host view is made with `touch` and `chmod`, in mode `0444` and `0644`. Each case pins the answer it expects. The OpenCode cases skip with a reason when `node` is not on PATH.
- **Gemini, no scope.** With an empty `.lcb/scope.json` and no record, in either mode, the hook gives `{}` and exit 0:
  - absent, then the placeholder, then absent again: `{}` three times;
  - with a policy at `HEAD` and no scope yet;
  - in the fresh repository seen live (the scope file, `<git-dir>/lcb` and, without a policy, `.lcb-policy.json`, all empty), with and without a policy;
  - with `LCB_REQUIRE_SCOPE=1`, absent and with the placeholder.
- **Gemini starts Python only for the scope path.** Nothing there: no call. The placeholder: one `guard` call. Each mount point alone, before, during and after: `{}` each time, with `guard` calls `0, 1, 0` for the scope file and `0, 0, 0` for `<git-dir>/lcb` and for `.lcb-policy.json`.
- **Gemini still denies** (exit 2, empty stdout, the hook's message on stderr):
  - a `triage` scope with a change outside `allowed_paths` (and `{}` while the tree is inside it);
  - an emptied scope under a record, in either mode;
  - a recorded scope whose record differs from it (one byte);
  - with no record: `"\n"`, `{}`, `{not json`, a symlink to an empty file, a hard-linked empty file, a directory and a FIFO (which does not block).
- **OpenCode, no scope.** With an empty `.lcb/scope.json` and no record, in either mode, a source `write`, a `README.md` `write` and a `bash` call are allowed and the idle sends no prompt. Each mount point alone, before, during and after: the same answers, with `guard` calls `0, 3, 0`. In the fresh repository seen live, with and without a policy: allowed, no prompt.
- **OpenCode still enforces.** With the placeholder and a policy, a `write` to `migrations/001.sql` is denied (`protected path`). A `triage` scope denies a `README.md` write (`allowed_paths`). An emptied recorded scope denies and the idle prompts with `scope_state_tampered`, and so does a one-byte `<git-dir>/lcb` with no scope file. `"\n"` with no record denies (`Invalid scope.json`).
- **What OpenCode's route costs.** With `lcbCliPath` naming a script that exits 1: nothing at the path allows with no `guard` call; the placeholder denies the write ("execution failed") and the idle prompts, after two calls.
- **The docs.** The sentence in both READMEs, verbatim (whitespace-normalised); the OpenCode README names `[adapters/opencode/index.mjs:isGuarded]` and not `hasActiveScope`.

**Deliberately not.**
- **OpenCode skipping `guard` for the placeholder.** Repeating P6.U6's test (zero bytes after a successful read, one link, same inode after the read, no record) and P6.U7's and P6.U8's in JavaScript would save one Python start per call in the window, at the price of a second copy of the decision that must follow every later change to it. The acceptance's `guard`-call counts and the broken-install case pin the choice; the owner chose to keep `guard` (*Decisions*, 2).
- **The Gemini hook's other gaps.** It checks the working tree after the fact and ignores the tool call it is asked about, so it cannot deny a write before it happens; it ignores a committed policy without a scope; and it ignores the record, so a scope file deleted under a record (tampering) leaves it at `{}`. Closing them needs a `guard --mode hook-gemini-pretool` that reads Gemini's `BeforeTool` payload (`tool_name`, `tool_input`) and answers in Gemini's format, as the Claude Code, zcode and OpenCode modes do, and a hook that also looks at `<git-dir>/lcb` (one `git rev-parse` per call). That is new adapter work, not this fix.
- **A dangling symlink at `.lcb/scope.json`.** `guard` reads it as no scope with no record (`_read_legacy_scope` treats the missing target as absent), so after this unit the Gemini hook allows it, as OpenCode already does; P6.U6's "a symlink stays `{}`" covers only a symlink to an existing file. Not pinned here; a `docs/FOLLOWUPS.md` line goes with this draft.
- **Gemini CLI or OpenCode as harnesses in their own right beside Claude Code**: a sandbox profile for them, `run drive` through them, their own placeholders (neither is known to leave any). P6's *Deliberately not* still holds: without a profile there is nothing to deny.
- **A live check with Gemini CLI or OpenCode.** No unit in phase 6 ran them live, and neither CLI is on the evidence host. The Gemini case runs the installed command string; the OpenCode case runs the real plugin module.

**Evidence.** On a standalone clone of `main` at `043d579`:
- **The change.** `adapters/gemini/hooks/hooks.json` (the command's test, mode and `LCB_REQUIRE_SCOPE`; the description) and the two READMEs: 3 files, +6/−5. No change in `scripts/` or `index.mjs`.
- **The acceptance file.** All 38 tests pass with the change. On the unchanged code 14 of the 38 fail: 11 Gemini cases (the placeholder in every setting, the live sequence, `LCB_REQUIRE_SCOPE`, the Python-start count, the directory and the FIFO) and the 3 docs cases. The 24 that pass guard the unchanged behaviour, all 13 OpenCode cases among them. No case skips (`node` v24.16.0).
- **Planted failures.** Four wrong versions of the hook each fail Gemini cases: `[ -s .lcb/scope.json ]` (skip any empty file) fails 7, among them both emptied recorded scopes; dropping `LCB_REQUIRE_SCOPE=` fails 1; always starting Python fails 4 (the Python-start counts); keeping `[ -f ]` with the new mode fails 2 (the directory and the FIFO).
- **The rest of the suite.** No existing test changes, none fails and none is replaced; no frozen test pins the Gemini command's `-f` or `cli` (`tests/unit/test_adapter_parity.py` checks only that it names `scripts/lcb.py`, `tests/unit/test_false_blocks.py` that it has a `Next:`). With the acceptance file copied in, the whole suite passes in the standalone clone (`-n auto tests`, 1679 tests, 0 failures, 0 skips; phase 6 ended at 1641). Ruff and `validate --strict --require-skills --builtin-collisions` are clean.
- **Latency** (median of 10, load average 52 on 32 cores). The Gemini hook with nothing at the path: 6 ms, no Python, before and after. With the placeholder: 1.04 s, one `guard` start, as before the change (which then denied). One `guard --mode hook-opencode-pretool` start: 1.05 s.

### P7.U4 Text that is not valid Unicode gives one JSON answer with a code

**Closes.** `docs/FOLLOWUPS.md` 2026-12-05 "P6.U4 review (pre-existing)" (line 149, the lone surrogate in an OpenCode reply) and 2026-12-03 "P2.U3 (review of 0d1a8f6)" (line 121, `sourceless_bytecode` with a name that is not UTF-8).

**Why.** Python strings can hold a lone surrogate (U+D800 to U+DFFF), which has no UTF-8 form. lcb gets one in two ways.
- **An OpenCode reply.** `json.load` turns the escape `"\ud800"` into a lone surrogate, and so do the raw bytes `ED A0 80`, because it decodes bytes with `surrogatepass`. `opencode.OpenCode.observe` returns the text as it is (`scripts/lib/opencode.py:134` at `043d579`). The follow-up expected `internal_error` from `attempt["text"].encode("utf-8")` in `coordinator._verify_reply` (`coordinator.py:31`). That line is never reached. Before `verify`, `_drive` saves the answered attempt. `run._save` writes the journal through `run_git`'s text stdin, which encodes with `errors="replace"` (`run.py:191`, `git_ops.py:464`). So the journal silently records `?` in place of the surrogate. The verifier then judges a text OpenCode never sent, and the receipt's `stdin_sha256` hashes that text (`run.py:314`). A reply `7\ud8003` is saved as `7?3`, verified as `7?3` and stops as `reply_rejected` (exit 4, status `failed`). A verifier that accepted `7?3` would integrate it. In a hosted build the same saved text becomes the committed source (`build.py:235`, through `_revision`'s blobs, `build.py:214`; read from the code, not run).
- **A file name.** On Linux a name that is not UTF-8 decodes with `surrogateescape` (`bad\xff.pyc` becomes `bad\udcff.pyc`). `ci_guard._sourceless_bytecode` (`ci_guard.py:119`) returns such names as they are. `verify` puts them in its error and `details` (`guard.py:655`), CI in a violation (`ci_guard.py:426`). `json_emit` writes with `ensure_ascii=False`, so stdout raises `UnicodeEncodeError`. Seen on `main`: `verify` prints a traceback, exits 1 and writes nothing to stdout, because the error JSON itself holds the name. `guard --mode ci --run-verify` exits 1 `internal_error` ("'utf-8' codec can't encode character '\udcff' ...") and its violations are lost. `git_ops._display_path` already shows such bytes as `\xNN` for `unstorable_path`.

**Contract.**
- **What lcb saves from OpenCode is UTF-8 text.** When OpenCode reports a finished turn, every string lcb saves from it is checked before anything is saved: for an answer the text, the reply id and the tokens; for a failed turn the outcome and the error. A string with a lone surrogate, from an escape or from raw bytes, makes the drive:
  - block the attempt: `status: "blocked"`, `reason: "invalid_opencode_response"` (the code a malformed OpenCode body already gets), and `error`: "The OpenCode reply contains a lone surrogate (U+D800), so it is not UTF-8 text; lcb neither saves nor verifies it.", with the first lone surrogate's code point in place of U+D800;
  - save no `text`, `reply_id` or `tokens` for the attempt;
  - stop the run with `stop_reason` and `next.reason` `invalid_opencode_response`: exit 4, run status `waiting_for_input`;
  - run no verifier and write no receipt; nothing is integrated or landed.
- **The check comes first.** A reply that would also be a `needs_input` question is blocked, not asked. The check is a non-transient `HostError`, so `_drive` turns it into the blocked attempt as for an empty or incomplete reply. A surrogate pair (`"😀"`, one character U+1F600) is text: saved and verified exactly as sent, as today.
- **The run stays readable.** `run status` and a repeated `run drive` print one JSON object, exit 4 with the same reason, write no new journal commit and send no second prompt.
- **A path that is not UTF-8 is shown, not printed raw.** `ci_guard._sourceless_bytecode` returns each repo-relative path as it is, and both reports (`sourceless_error` for `verify`, `sourceless_violations` for CI) render each path through `git_ops._display_path` (P13.U17, wording only; the outputs are unchanged). So `verify` exits 3 `sourceless_bytecode` with `details.paths` `["bad\\xff.pyc"]` in the JSON (the text `bad\xff.pyc`), and writes no receipt. CI reports a `sourceless_bytecode` violation whose `path` is that same text. A UTF-8 name is reported as it is.
- **In every case stdout is one JSON object** on one line, in strict UTF-8, with a code, and stderr has no traceback.
- **Unchanged:** `verify --reply-stdin` (`invalid_reply`, P6.U4), `reply_rejected`, `verification_blocked`, `verifier_interrupted`, the session and message ids, lost-ack recovery, `wait_timeout` and the wait budget (P6.U5). `json_emit` and `run_git` are unchanged; the check sits where the text enters lcb.
- **Docs.** `scripts/lib/README.md` contains these sentences, verbatim: "A finished OpenCode turn whose saved strings are not UTF-8 text (a lone surrogate, from a JSON escape such as `\ud800` or the bytes `ED A0 80`) blocks the attempt with `invalid_opencode_response` and an `error` that names the code point; nothing from it is saved or verified." and "A path that is not UTF-8 is listed as `[scripts/lib/git_ops.py:_display_path]` shows it (`bad\xff.pyc`), so the JSON that reports it can be printed."

**May touch.** `scripts/lib/opencode.py` (`observe` and `HostError`), `scripts/lib/coordinator.py` (only the `HostError` branch of `dispatch`), `scripts/lib/ci_guard.py` (only `_sourceless_bytecode` and its import), `scripts/lib/README.md` (the two sentences).

**Acceptance.** `tests/acceptance/phase7/test_u4_invalid_unicode.py`. Loopback networking only: phase 6's fake OpenCode server, no live server or model. Each case parses stdout as exactly one JSON object.
- **Escaped lone surrogates.** A high, a low, a truncated pair and a leading one each give the blocked attempt above, with its exact `error`, no saved text, no verifier run (a marker file), no receipt, nothing integrated, one prompt request, and a journal equal to what the drive printed.
- **Raw bytes.** The fake server writes the reply as UTF-8 with `surrogatepass` (`ED A0 80`): the same answer.
- **A `needs_input` reply** with a lone surrogate in its question is blocked, not asked.
- **Afterwards.** `run status` and a second `run drive` (subprocesses) each exit 4 with one JSON object; no new journal commit and no second prompt.
- **Guard.** A surrogate pair is saved as sent and reaches the verifier.
- **File names.** `verify` with `bad\xff.pyc` in the tree, and `guard --mode ci --run-verify` with it committed, each give the exact `sourceless_bytecode` answer above. The case skips, with a reason, on a file system that stores only UTF-8 names. Guard: `café.pyc` is reported as it is.
- **The docs sentences**, verbatim.

**Evidence.** On the clone at `043d579`, all 13 U4 tests pass with a change of +31/−7 lines (`opencode.py` +17/−3, `coordinator.py` one line, `ci_guard.py` +13/−3, most of it the import list) plus the two README sentences. On the unchanged code 11 of the 13 fail; the 2 that pass are the surrogate-pair and UTF-8-name guards. Seen on `main` before the change: the reply `7\ud8003` was journalled and verified as `7?3` (exit 4 `reply_rejected`, status `failed`), `verify` with `bad\xff.pyc` exited 1 with a traceback and an empty stdout, and CI with it committed exited 1 `internal_error`.

**Left out.** A general fallback in `json_emit` (write with `ensure_ascii=True` when strict UTF-8 fails) would turn any future raw surrogate into valid JSON, but it hides where the bad string came from and changes every command's output path. The owner kept the unit to the two sites (*Decisions*, 3).

### P7.U5 A config read that fails is not a ref storage

**Closes.** `docs/FOLLOWUPS.md` 2026-12-05 "P6.U2 review" (line 148).

**Why.** `git_ops.require_files_ref_storage` (`scripts/lib/git_ops.py:490` at `043d579`) runs `git config --local --get extensions.refStorage` with `-C` the path it is given. Exit 1 means no key, so files. Every other failure becomes `unsupported_ref_storage` with `ref_storage: "unknown"`. So a path below a files repository that is missing, or is a file, is called an unsupported ref storage: `git -C` cannot enter it. Below a reftable repository the answer says `unknown` rather than `reftable`. A config git cannot parse or open is also called a ref storage.

Its callers today: `scripts/lcb.py:157` for every `run` and `project` subcommand (not a new `project init`/`project build` target), `sandbox.build_profile_and_warnings` for `sandbox-profile` (`sandbox.py:682`), and `project._bootstrap` after `git init` (`project.py:208`). On the CLI the path is checked first. `require_own_git_dir` (`lcb.py:155`) and `sandbox-profile`'s `repo_root` give exit 2 `invalid_repo_path` for a missing path. A config git cannot read already fails in `require_safe_git_config` (exit 3 `unsafe_git_config`, `run` and `project`) or in `repo_root` (exit 2 `not_a_git_repo`, `sandbox-profile`). Git 2.53 also refuses an invalid `extensions.refStorage` value (`FILES`, empty, or set under `repositoryformatversion` 0) before any command runs. So on the CLI the misleading answer is not reached today. It is reached by any other caller, and by a future one that calls it first. It still fails closed.

**Contract.**
- **The key is read at the work tree's top.** `require_files_ref_storage(path)` finds the work tree with `git_dirs(path)`, as today, and runs `git config` there, not at `path`. A path below the top that is missing, or is not a directory, reads the top's config:
  - below a files repository it passes;
  - below a reftable repository it is exit 3 `unsupported_ref_storage` with `details: {"ref_storage": "reftable"}` and the message "LCB needs files-backed refs. This repository reports 'reftable'.".
- **A config git cannot read is `unsafe_git_config`.** Any `git config` exit other than 0 and 1 is exit 3 `unsafe_git_config`, the code `require_safe_git_config` gives the same condition. Its details are `keys: []`, `origins: []`, `reason` "git cannot read the git config of `<top>` (`<git's stderr, at most 200 characters>`)" and `next`. Its message is "`<reason>`; lcb cannot tell how this repository stores its refs. Next: stop and ask a human to fix the config (`git config --list --show-origin` shows the error).". It has no `ref_storage`.
- **Unchanged:**
  - a path with no `.git` around it passes (the command then fails or initialises it on its own terms);
  - no key, or `files`, passes; any other value read is `unsupported_ref_storage` with that value;
  - the callers and their order, `foreign_git_dir`, and every CLI answer: `run status`, `run start`, `project check` and `sandbox-profile` with `--repo <repo>/missing` stay exit 2 `invalid_repo_path`, in a files and in a reftable repository, and change nothing. An existing subdirectory of a reftable repository stays `unsupported_ref_storage` `reftable`.
- **Docs.** `scripts/lib/README.md` contains this sentence, verbatim: "The check reads `extensions.refStorage` at the work tree's top, so a `--repo` below it that is missing or not a directory reads the same config; a config git cannot read is `unsafe_git_config`, never `unsupported_ref_storage`."

**May touch.** `scripts/lib/git_ops.py` (only `require_files_ref_storage`), `scripts/lib/README.md` (the sentence).

**Acceptance.** `tests/acceptance/phase7/test_u5_ref_storage_read.py`. The function is called in-process, since the CLI checks the path first; the CLI answers are pinned as guards. Reftable cases skip, with a reason, where git is older than 2.45.
- **Below the top.** `missing`, `missing/deeper`, a file (`README.md`) and an existing `sub`: a files repository passes; a reftable repository gives exactly `unsupported_ref_storage`, `reftable`, with the message above.
- **A config git cannot read.** A line git cannot parse (at the top and below it) and a mode-`000` config give exactly the `unsafe_git_config` answer above, with git's stderr (`bad config line`, `Permission denied`) in `reason`. The mode-`000` case needs a non-root user and skips under euid 0.
- **Guards.** No key, an explicit `files` (`repositoryformatversion` 1) and a directory outside any repository pass; a reftable top is `unsupported_ref_storage`.
- **CLI.** For `run status`, `run start --plan`, `project check` and `sandbox-profile`, `--repo <repo>/missing` gives exactly `{"ok": false, "error": "Repository path does not exist: <path>", "code": "invalid_repo_path", "exit_code": 2, "details": {"path": "<path>"}}` in a files and in a reftable repository. The work tree, the git dir apart from objects, and every ref are unchanged, and `missing` is not created. In a reftable repository, `--repo <repo>/sub` gives exit 3 `unsupported_ref_storage` `reftable` with nothing changed.
- **The docs sentence**, verbatim.

**Evidence.** On the clone at `043d579`, all 26 U5 tests pass with a change of +15/−4 lines to `require_files_ref_storage` plus the README sentence. On the unchanged code 10 of the 26 fail: the six path cases (`missing`, `missing/deeper` and `README.md` in each kind; `sub` already passes), the three unreadable-config cases (`unsupported_ref_storage` `unknown`) and the docs sentence. The 16 that pass guard the CLI and the unchanged answers. Checked by hand on `main`: with git 2.53, a config with `[[[`, a mode-`000` config, `extensions.refStorage` `FILES` or empty, and `files` plus `reftable` under version 0 all fail in `require_safe_git_config` or `repo_root` before this check.

**Left out.** `docs/FOLLOWUPS.md` line 128 (a loaded run `state.json` is checked only for `schema_version`) was grouped with this unit in Codex's triage. A fix needs a stdlib mirror of `schemas/run.schema.json` (450 lines; compare `policy.validate_policy`) and a refusal code. Since P6.U2 only lcb writes a trusted journal ref, so a hand-edited checkpoint needs a host process. It is not small, so it stays a separate unit.

### P7.U6 `scripts/lib/README.md` describes next commands, denied journal writes and argument files

**Closes.** `docs/FOLLOWUPS.md` 2026-12-05 "P6.U3" (line 150).

**Why.** P6.U3 added `next_command` (`run.next_command`), `journal_denied` (`run.JournalDenied`, `git_ops.ref_write_denied`) and the argument-file reader (`git_ops.read_argument_file`, `git_ops.parse_argument_json`). `adapters/claude/README.md` describes the first two for users. `scripts/lib/README.md`, the library's map, names none of the five.

**Contract.**
- **Docs only.** `scripts/lib/README.md` gets one bullet under *Interface*, "Next commands, denied journal writes and argument files", that contains these sentences, verbatim:
  - "`run status` and `run resume` add `next_command`, the exact shell command for the next step, when `[scripts/lib/run.py:next_command]` can build one; it is printed only, never stored in the journal and never inside `next`."
  - "For an OpenCode plan it is `run drive --id <id>` for every step in `[scripts/lib/run.py:HOSTED_ACTIONS]`; otherwise it is `run resume --id <id> --worker <worker>` for a claim (only when the call was given `--worker`), `run resume --id <id> --token <token>` for an integration and `verify -- <argv>` for a verification."
  - "It is absent for any other step, and whenever `[scripts/lib/run.py:command_prefix]` finds lcb's path or the repository's unsafe to paste unquoted."
  - "When the `update-ref` in `[scripts/lib/run.py:_save]` fails and `[scripts/lib/git_ops.py:ref_write_denied]` finds the ref's nearest existing directory on a read-only mount (`EROFS`) or not writable by this process (`EACCES`), `[scripts/lib/run.py:JournalDenied]` exits 3 `journal_denied` instead of `run_changed`, and the journal is unchanged."
  - "Its message names the command to repeat outside the sandbox when there is one (`next_command`, `run resume --id <id>` for a manual verification, `[scripts/lib/run.py:drive_command]` for `run drive`, the full command for `project build`), and for `run drive` and `project build` it says to use a host shell."
  - "`run start --plan` and the `--brief` of every `project` subcommand are read with `[scripts/lib/git_ops.py:read_argument_file]`: a regular file with one link and at most `[scripts/lib/git_ops.py:ARGUMENT_FILE_LIMIT]` bytes, opened with `O_NOFOLLOW | O_NONBLOCK`, checked again with `fstat`, and decoded as UTF-8."
  - "`[scripts/lib/git_ops.py:parse_argument_json]` parses the plan, and a brief that is not the installed records CLI brief."
  - "Any failure exits 2 with the command's code (`invalid_run_plan`, `invalid_project_brief`), and the message names the path and the reason, never a byte of the file."
- **Every reference resolves.** `validate --strict` does not check `[scripts/lib/<file>.py:<name>]` references. `lcb ground --citations` does, by an AST lookup. Every reference in these sentences, and every one in the README (252 on `main`, all resolving), must resolve with it.
- **No code changes.** The sentences describe the code at `043d579`: `run.next_command` and `run.command_prefix`, `run.transition`'s `retry`, `coordinator.drive` and `build._build`/`_command`, `git_ops.ref_write_denied` (`statvfs` `ST_RDONLY`, then `access(W_OK|X_OK)`), `git_ops.read_argument_file` (1 MiB limit) and `project._requirements` (the brief is parsed only when it differs from the template).

**May touch.** `scripts/lib/README.md` (the new bullet).

**Acceptance.** `tests/acceptance/phase7/test_u6_lib_readme.py`.
- Each sentence above is in `scripts/lib/README.md`, verbatim.
- Together they cite exactly `next_command`, `HOSTED_ACTIONS`, `command_prefix`, `_save`, `ref_write_denied`, `JournalDenied`, `drive_command`, `read_argument_file`, `ARGUMENT_FILE_LIMIT` and `parse_argument_json`.
- `lcb ground --no-tsc --citations` resolves all of them (exit 0, `ok: true`), and every reference in the README.
- The resolver is not vacuous: a reference to a missing name gives exit 3 `symbol_not_found`.

**Evidence.** On the clone, all 12 U6 tests pass with the 4-line README bullet. On the unchanged README 8 of the 12 fail, one per sentence; the 4 that pass are the name list (it reads the test's own sentences), the two resolver checks and the whole-README guard.

## Evidence for the whole phase

On a standalone clone of `main@043d579`, the three prototypes applied together cleanly (`git apply -3`): 12 files under `scripts/lib/` and `adapters/` (+114/−32). With the six files in `tests/acceptance/phase7/`, the whole suite gives 1776 passed, 0 failed, 0 skips (`-n auto tests`: phase 6's 1641 plus 135). On the unchanged code 72 of the 135 phase 7 tests fail. No existing unit or frozen acceptance test fails, and none is replaced. Ruff and `validate --strict --require-skills --builtin-collisions` are clean. The prototypes are not part of this spec; each implementer writes their own.

## Deliberately not in phase 7

- **An empty `.git/lcb` as a root's only marker** (`docs/FOLLOWUPS.md` line 161). On the host it is real: with a repository `R` that has no other marker, a project directory `R/sub` and an empty `0444` file at `R/.git/lcb`, `hook-claude-pretool` denies with `project_below_lcb_root` and the Stop hook blocks, where without the file both give `{}`. No live session leaves that state:
  - mount points appear only at denied paths. Claude Code's own list (P6.U7) names none of the three markers, and lcb's profile names them only as relative rules (`Edit(./.lcb-policy.json)`, `Edit(./.lcb/scope.json)`, `Edit(./.git/lcb/**)`);
  - Claude Code 2.1.337 resolves a relative rule against its working directory, the project directory. A session in `R/sub` leaves an empty file `R/sub/.lcb-policy.json` and empty directories `R/sub/.lcb` and `R/sub/.git`, and with exactly those the hooks still give `{}`;
  - a session at `R` that leaves an empty `R/.git/lcb` also has `R/.lcb` (made by `sandbox-profile`, or the sandbox's empty directory) and `R/.lcb-policy.json` (committed, or its P6.U8 mount point), so `R` is already marked.

  Reading an empty single-link `.git/lcb` or `.lcb-policy.json` as no marker would change no live answer and would loosen a check that fails closed (*Decisions*, 1).
- **Validating a loaded run `state.json` against its schema** (line 128). It needs a stdlib mirror of `schemas/run.schema.json` and a refusal code. Since P6.U2 only lcb writes a trusted journal ref.
- **A `json_emit` fallback to `ensure_ascii=True`.** It would hide where a bad string came from (*Decisions*, 3).
- **A full Gemini hook** (`guard --mode hook-gemini-pretool` reading the `BeforeTool` payload, the policy and the record), Gemini CLI or OpenCode as harnesses with their own profile, and a live check with either CLI. See U3's *Deliberately not*.
- **`tests/unit/test_run.py::test_review_requires_a_new_receipt_for_each_task`** failed once on CI (line 137). Its cause is not known, so there is no contract to write yet.
- **The rest of Codex's triage.** Bash operation precision, the legacy and recorded scope lifecycle, locked-test collection, and the other groups go to later phases.

## Human checks for the exit

1. **The two readers in a live sandbox.** In Claude Code 2.1.337 on Linux, with a `pack --target claude` bundle of the phase's last commit and the merged profile, in a fresh repository with a policy that also protects a missing `deploy/`. Use one worktree from `lcb worktree create`. While a sandboxed Bash command runs there (it waits on a FIFO the host writes to):
   - a host `worktree land-check` and `worktree status` for that worktree give `dirty_count: 0` and no `dirty_worktree`, as before the command;
   - a host `ground --diff HEAD` gives the same answer as before the command;
   - record which mount points the host saw.

## Decisions (owner, 2026-12-06)

1. **No unit for an empty `.git/lcb` above the project directory.** No live session produces the state (*Deliberately not*). Hardening the marker check anyway was rejected: it would loosen a check that fails closed, for a state only a host process can make.
2. **U3: the adapters let `guard` decide.** Gemini runs `guard --mode pre-commit --no-require-verify` whenever anything is at `.lcb/scope.json`. A new `hook-gemini` mode was rejected for now: same evaluation, more surface. OpenCode keeps asking `guard`; repeating P6.U6's test in JavaScript was rejected, because it makes a second copy of the decision.
3. **U4: `invalid_opencode_response`, attempt `blocked`, only the two sites.** `invalid_reply` was rejected: it names a reply `verify --reply-stdin` reads from its input, while this body comes from OpenCode's API, which `invalid_opencode_response` already names. `failed` was rejected because a model that sends a lone surrogate once may send it again. The `json_emit` fallback is not part of this phase.
4. **U5: `unsafe_git_config`, read at the top.** A config git cannot read is the condition `require_safe_git_config` already names. A new code was rejected, and so was `git_error`, which reads as an lcb fault. A missing path below the top reads the top's config, so the command reports the path itself.
5. **U1 counts each untracked file; U2 reads the policy once per listing.** Keeping one entry per new directory was rejected: it costs an extra git call and hides what the directory holds. A per-process cache keyed by `HEAD` was rejected: it must be invalidated after an in-process commit.
