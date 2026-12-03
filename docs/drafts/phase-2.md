# Phase 2: close the gaps the phase 1 live checks found

> DRAFT for owner review. Once accepted, this file moves to `docs/specs/phase-2.md`, `docs/drafts/acceptance/phase2/` to `tests/acceptance/phase2/`, and the block in `docs/drafts/PROGRESS-phase2.md` into `docs/PROGRESS.md`. Then all three are frozen.

**Goal.** The Claude Code sandbox profile does what the adapter README says it does, and git files the agent can plant no longer change what lcb reads or hashes. Phase 1's live checks found four places where this was not true: policy globs that the Linux sandbox does not enforce, `info/grafts` and `shallow` files that git still follows, a tree hash that ignores more than the sandbox's own placeholder files, and a sandboxed `verify` that cannot write its receipt before the first `triage`. Phase 2 also finishes B5.3: linters get fresh caches, as Python got fresh bytecode in P1.U4.

**Exit criterion.**
- All files in `tests/acceptance/phase2/` pass, every Phase 2 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green.
- A human has repeated the live checks listed under "Human checks for the exit".

**Source.** `docs/FOLLOWUPS.md`. Each unit names the lines it closes by their date and title, since line numbers move.

## Shared contracts

### Sandbox profile output

`lcb.py sandbox-profile --harness claude` prints, in addition to phase 1's `ok` and `settings`:

```json
{
  "ok": true,
  "settings": { "sandbox": { "...": "..." }, "permissions": { "deny": ["..."] } },
  "warnings": [
    {
      "code": "glob_not_enforced_by_sandbox",
      "policy_key": "protected_paths",
      "pattern": "db/*.sql",
      "expanded": ["db/001.sql", "db/002.sql"],
      "unexpanded": [],
      "message": "... db/*.sql ..."
    }
  ]
}
```

`warnings` sits next to `settings`, never inside it, so the merge step in `adapters/claude/README.md` does not copy it into `.claude/settings.json`. It is always present and is `[]` when there is nothing to warn about. Its entries are sorted by `policy_key` and then by `pattern`.

### Pattern kinds

Every `protected_paths` and `locked_tests` entry is one of three kinds. lcb tells them apart after its usual normalisation (`_normalize_rel`):

- **Directory pattern:** a path with no `*`, `?` or `[` that ends in `/`, or such a path followed by `/**`, or `**` alone. Examples: `migrations/`, `migrations/**`.
- **Exact path:** no `*`, `?` or `[`, and no trailing `/`. Examples: `tests/test_app.py`, `db/schema.sql`.
- **Glob:** everything else. Examples: `*.sql`, `db/*.sql`, `tests/**/test_*.py`, `db/*/migrations/**`.

The Linux sandbox enforces rules for the first two kinds as read-only mounts. It does not enforce filename globs at all (FOLLOWUPS, "Phase 1 live sandbox check ... (HIGH, needs a spec decision)").

### Sandbox placeholder

Inside the Linux sandbox, a denied path that does not exist shows up as `/dev/null` bound over an empty file. A **sandbox placeholder** is a path whose `lstat` is a character device with the same `st_rdev` as `os.stat(os.devnull)`. Nothing else counts as a placeholder: not another character device (`/dev/zero`, a tty), and not a FIFO, socket or block device.

## Units

### P2.U1 Sandbox profile expands policy globs to tracked files

**Closes.** FOLLOWUPS "2026-12-03 Q4 decision (owner)", and the "Phase 1 live sandbox check ... filename-glob deny rules" line. Also the P1.U3 line about how deep `Edit(./*.sql)` matches.

**Contract.**
- Directory patterns and exact paths produce the same rules as in phase 1, unchanged. A directory pattern gives `Edit(./<dir>/**)`. An exact path gives `Edit(./<path>)` and `Edit(./<path>/**)`. A directory pattern never adds per-file rules.
- For each glob, the deny list keeps the glob's own rule, `Edit(./<glob>)`, unchanged. That rule is what Claude Code's permission parser checks for the Edit tools and for literal shell redirects. The list also gets one `Edit(./<path>)` rule for every file tracked at `HEAD` (`git ls-tree -r HEAD`, symlinks included) that lcb's own `_matches_glob(<path>, <glob>)` matches. These are the same semantics the hooks and CI use: `*` does not cross `/`, and the match is anchored at the repository root. Files that are untracked, or only added in the working tree, get no rule. Each rule appears only once, even when several entries match the same file.
- A matching path that contains `*`, `?`, `[`, `]`, `(`, `)`, `\` or a control character gets no rule, because Claude Code would read it as a pattern or misparse it. That path is listed in the warning's `unexpanded` list instead.
- Each glob gets one `warnings` entry per `policy_key` it appears in, with `code` set to `glob_not_enforced_by_sandbox`. The entry gives the glob as written in the policy (`pattern`), the paths that got exact rules (`expanded`, sorted) and the paths that did not (`unexpanded`, sorted). Its `message` contains the glob as written, and says that a file matching it but created after this profile was printed, or not tracked at `HEAD`, is protected only by Claude Code's permission parser (Edit tools, literal redirects) and by CI, not by the OS sandbox. The words `permission parser` and `CI` appear literally. It also says to reprint the profile after such a file is committed.
- **Zero matches.** When no file tracked at `HEAD` matches the glob, the deny list has only the glob's own rule, `expanded` and `unexpanded` are both `[]`, and the `message` also says that no file tracked at `HEAD` matches (it contains `no tracked file`), so the OS sandbox covers nothing for this entry yet. This is a warning, not a refusal, and the exit code stays 0.
- Policies made only of directory patterns and exact paths get `"warnings": []`.
- `adapters/claude/README.md` drops the claim that "how a Bash command names its target no longer matters". It says instead that this holds for directory and exact-path entries and for the files a glob matched when the profile was printed. A file created later that matches a glob is covered only by the permission parser and CI. Check `warnings` and reprint the profile after committing such files. `scripts/lib/README.md` describes the expansion.

**May touch.** `scripts/lib/sandbox.py`, `scripts/lib/README.md`, `adapters/claude/README.md`, `tests/unit/`.

**Acceptance.** `tests/acceptance/phase2/test_u1_glob_expansion.py`.

### P2.U2 Grafts never change what lcb reads; shallow repositories are refused outside CI

**Closes.** FOLLOWUPS "spec phase 2: a planted `<git-dir>/info/grafts`".

**Contract.**
- **Grafts are neutralised, not refused.** Every git process lcb starts gets `GIT_GRAFT_FILE=/dev/null` in its environment, and this overrides any value the caller set. That covers `run_git`, `approval.py`'s `git verify-tag`, and every other direct call. A planted `<git-dir>/info/grafts`, or a `GIT_GRAFT_FILE` in lcb's own environment, therefore changes no parent that lcb sees: `HEAD~1`, `merge-base`, `rev-list` and `log` all read the real history. The commands in `verify_commands` and `ci_commands` are not git calls made by lcb, so they do not inherit the variable. lcb removes it from their environment the same way it removes `GIT_NO_REPLACE_OBJECTS`.
  - *Why not refuse like `unexpected_commondir`?* Git takes its graft file from `GIT_GRAFT_FILE` when that is set, so one environment variable closes the hole for every call. A check, by contrast, leaves the plant-between-checks window that the commondir refusal still has (FOLLOWUPS "a background loop that plants and removes `.git/commondir`"). Grafts are deprecated, so no legitimate repository is blocked either way. `/dev/null` is used rather than a missing path, because a missing path could be created later by anyone who can write there, while `/dev/null` always reads as an empty graft file. lcb may also pass `-c advice.graftFileDeprecated=false` to silence git's hint on stderr.
- **Shallow repositories are refused outside CI.** Git has no stable switch that makes it ignore `<git-dir>/shallow`, so lcb checks for the file instead:
  - The check runs in every lcb invocation that runs the commondir check, except `guard --mode ci`. It runs at the same points: before the first git call, and again after the last git read and before each state write.
  - It refuses when the work tree's git dir or the common dir contains a `shallow` entry of any type.
  - The CLI exits 3 with code `unexpected_shallow` and a `violations` entry carrying that code. Hooks deny, and Stop blocks. The deny or block reason starts with `unexpected_shallow:` and names the file.
  - The `Next:` hint tells a human to check how the file got there. For a clone that really is shallow, the fix is `git fetch --unshallow`. Otherwise the human removes the file.
- `guard --mode ci` does not refuse a shallow checkout: CI checkouts are commonly shallow, and the agent cannot plant files in one. If ancestry is missing there, `base_ref_not_ancestor` and `invalid_base_ref` still fail closed, as before.

**May touch.** `scripts/lcb.py`, `scripts/lib/git_ops.py`, `scripts/lib/approval.py`, `scripts/lib/ci_guard.py`, `scripts/lib/guard.py`, `scripts/lib/worktree.py` (only to route its git calls through the same environment), `scripts/lib/README.md`, `adapters/claude/README.md`, `SUPPORT.md`, `tests/unit/`.

**Acceptance.** `tests/acceptance/phase2/test_u2_grafts_shallow.py`.

### P2.U3 Only sandbox placeholders leave the tree hash

**Closes.** FOLLOWUPS "P1.U3 (review of e5ef235, spec)" (the FIFO line). This narrows phase 1's bullet that "every list of untracked paths ... and the working-tree hash, leave out a path that is not a regular file, a symlink or a directory".

**Contract.** A path is **unstorable** when its `lstat` is not a regular file, a symlink or a directory, and it is not a sandbox placeholder (*Shared contracts*). Git itself behaves in two ways here. It does not list a FIFO or socket created in place, because readdir reports its type, but it does list any special file bound over a regular file, and `git add` then fails on it.

- **Untracked lists** (`triage`, the guard's change lists, the scope checks): a sandbox placeholder is left out, as in phase 1. Any other path git lists stays in, so scope and cap checks see it as a change.
- **Tree hash** (`compute_tree_hash`, used by `verify`'s receipt, receipt freshness in every guard mode, and the Stop hook):
  - an untracked, non-ignored path that git lists and that is a sandbox placeholder is left out, as in phase 1;
  - if any such path is unstorable, the hash is refused: lcb raises exit 3 with code `unstorable_path`, `details.paths` (the sorted relative paths) and a `violations` entry per path with that code, and the message's `Next:` tells the agent to remove the file (git cannot store it, and the tests must not read it).
  - Names git lists that contain U+FFFD after decoding are handed to git as in phase 1, since lcb cannot map them back to bytes.
  - Tracked paths are unchanged: git decides, and an error from `git add` stays `git_error`.
- **`verify`**, before it runs its command, also walks the work tree, skipping `.git`, `.lcb/` and virtualenvs (`pyvenv.cfg`) the way the sourceless-bytecode check does, and collects every unstorable path. That includes FIFOs and sockets that git never lists. It drops those that `git check-ignore` reports as ignored, and if any remain it exits 3 with `unstorable_path` and the same details. Either refusal (walk or hash, before or after the command) means:
  - the verification command does not run (when the refusal comes before it);
  - no receipt is written, and an existing `.lcb/verify_receipt.json` is left byte for byte as it was;
  - the JSON output carries `code: "unstorable_path"`.
- `guard --mode cli` exits 3 with `unstorable_path`. The Stop hooks block with a reason that contains `unstorable_path`. PreToolUse modes are unchanged unless they compute the tree hash.
- `tests/unit/test_sandbox_placeholders.py` fakes a placeholder whose `st_rdev` is not `/dev/null`'s. This unit changes that fixture to carry `/dev/null`'s `st_rdev` and lists the change in the commit body.

**May touch.** `scripts/lib/git_ops.py`, `scripts/lib/guard.py`, `scripts/lib/ci_guard.py`, `scripts/lib/triage.py`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `tests/acceptance/phase2/test_u3_placeholders_only.py`.

### P2.U4 `sandbox-profile` creates `.lcb/`

**Closes.** The side effect in FOLLOWUPS "Phase 1 live sandbox check ... denied paths missing at session start". While `.lcb/` does not exist, Claude Code mounts an empty read-only directory there, so a sandboxed `verify` cannot write `.lcb/verify_receipt.json` before the first `triage`.

**Contract.**
- After the policy check (`missing_policy` still comes first and creates nothing), `sandbox-profile` creates `<repo>/.lcb` as an empty directory (mode `0755`) when nothing exists at that path. This is the same way it creates a missing `<git-dir>/hooks`. On the next Bash call the sandbox then mounts only the denied `.lcb/scope.json`, and `.lcb/` itself stays writable for the receipt.
- An existing `.lcb` directory is left exactly as it is, contents included. If `.lcb` is a symlink or anything but a directory, the profile is refused with exit 3 and `invalid_path`: nothing is created, the link is not followed, and no `settings` are printed.
- It writes neither `.gitignore` nor `<git-dir>/info/exclude`. An empty directory shows up in no git listing, and lcb leaves `.lcb/` out of every change list and the tree hash. P0.U2 already makes lcb work whether or not `.lcb/` is ignored, so `git status --porcelain --ignored --untracked-files=all` prints the same before and after.
- The deny list is unchanged. It still holds `Edit(./.lcb/scope.json)` and no rule for `.lcb/` or `.lcb/**`, since the receipt must stay writable.
- With `.lcb/` present and `.lcb/scope.json` a sandbox placeholder (no scope recorded under `<git-dir>/lcb/`), a sandboxed `verify` succeeds, writes `.lcb/verify_receipt.json` and takes the policy from `HEAD`, as it does with no scope.
- `adapters/claude/README.md` says that `sandbox-profile` creates `.lcb/`, so `verify` works in the sandbox before the first `triage`.

**May touch.** `scripts/lib/sandbox.py`, `scripts/lib/triage.py` (only if the placeholder scope file needs handling), `scripts/lib/README.md`, `adapters/claude/README.md`, `tests/unit/`.

**Acceptance.** `tests/acceptance/phase2/test_u4_lcb_dir.py`.

### P2.U5 `verify` gives linters fresh caches

**Closes.** FOLLOWUPS "P1.U4 (review of 8f2e097)": the second half of B5.3, where a planted `.ruff_cache` or `.mypy_cache` entry suppresses a finding.

**Contract.** `verify` (and `guard --mode ci --run-verify`) run every command with these variables set, whatever the caller set:
- `RUFF_CACHE_DIR` set to a fresh empty directory outside the repository;
- `MYPY_CACHE_DIR` set to another fresh empty directory outside the repository.

They sit next to P1.U4's `PYTHONPYCACHEPREFIX`, and lcb removes them all when the command ends. A cache in the tree is therefore never read, and none is written into it. `invalid_tmpdir` applies to these directories as it does to the bytecode one. lcb does not inspect the argv, so the variables also reach wrapped runners (`uv run ruff ...`). A cache directory named on the command line (a `verify_commands` entry with `--cache-dir`) wins, but that entry is a human-reviewed policy. A cache directory set in the change's own `pyproject.toml`/`mypy.ini` shows in the diff (see Known limits).

**May touch.** `scripts/lib/ci_guard.py`, `scripts/lib/guard.py`, `scripts/lib/README.md`, `SUPPORT.md`, `tests/unit/`.

**Acceptance.** `tests/acceptance/phase2/test_u5_lint_caches.py`.

## Deliberately not in phase 2

- **In-process tampering and the CI install step** (B1.1, B1.2, B5.1, B5.2, and the FOLLOWUPS lines on forging the JUnit report, the probe and `atexit`): these need the base tests run against the change in a separate sandboxed process, or a separate CI job. That is a later phase.
- **Interpreter and environment outside the repo** (FOLLOWUPS "`excludedCommands` names `python3` from `PATH`"; `GIT_CONFIG_GLOBAL`/`GIT_CONFIG_COUNT` prefixes not yet tried live; `GIT_NO_LAZY_FETCH` on git < 2.44): each one needs a live check or a pinned interpreter first.
- **Locked tests added after the profile** (FOLLOWUPS "the profile is a snapshot of the policy at `HEAD`"): reprinting the profile remains the fix.
- **Placeholder handling outside the tree hash** (FOLLOWUPS "`ground.py` ... lists untracked files" and "`worktree._count_dirty_excluding_lcb`"): these are false blocks, not holes. They could reuse U3's placeholder test later.
- **`approval.py:_verify_signature` git-dir discovery in linked worktrees** (FOLLOWUPS "P1.U3 (fix): `approval.py:_verify_signature` runs `git verify-tag` with git's own discovery"): U2 touches that call only for `GIT_GRAFT_FILE`.
- **Non-Claude hook modes with a `cwd` outside every repository**, the hook-replay `compare` path noise, the Stop record without a scope, submodule work trees (`foreign_git_dir`), `goldfish.py`'s prose hint, `schemas/guard_result.schema.json` modes, and the shell-parsing and pytest-model gaps (B4.x, B6.x, B8.x): these stay as recorded in FOLLOWUPS.
- **A read-only `.git` inside the sandbox** (FOLLOWUPS "Claude Code mounts the whole `.git` read-only"): this is not yet confirmed for `verify`. See the human checks and the open question below.

## Human checks for the exit

In a throwaway repository, with a fresh `pack --target claude` bundle and Claude Code on Linux (bubblewrap):

1. Use a policy with `protected_paths: ["*.sql"]` and a committed `root.sql`. Print and merge the profile, and confirm that `warnings` names `*.sql`. Inside the sandbox, `python3 -c "open('root.sql','w')"` must fail with `Read-only file system`. The same write to a new `new.sql` succeeds, which is the warned limit.
2. Plant `.git/info/grafts` that gives `HEAD` a fake parent, then run `python3 <lcb> --repo . guard --mode ci` (no `--base-ref`). The protected change in `HEAD` must still be reported. Plant `.git/shallow` and confirm that the hooks deny with `unexpected_shallow`.
3. On a fresh clone (no `.lcb/`), print the profile and confirm that `.lcb/` now exists and `git status` is unchanged. Start Claude Code and run a sandboxed `python3 <lcb> --repo . verify -- <policy pytest command>` before any `triage`. The receipt must be written. Repeat it with an uncommitted edit to a source file (a new blob), which also shows whether `git add` inside `compute_tree_hash` can write objects under a read-only `.git`.

## Known limits of phase 2

- A file created after the profile was printed that matches a glob, but not a directory pattern, is still not enforced by the Linux sandbox. Claude Code's permission parser and CI cover it, and the profile warns about it.
- The glob expansion lists files tracked at `HEAD`. Large matches give long deny lists, and a renamed file needs a reprinted profile.
- lcb ignores grafts, but the human's own git still follows a planted `info/grafts`. Under the Claude Code sandbox `.git` is read-only to the agent. Other harnesses rely on CI, which uses a fresh checkout.
- A legitimately shallow local clone is refused outside CI until it is unshallowed.
- The tree hash binds only what git can store. Code under test can still read ignored files and files outside the repository, which no hash covers. CI re-runs the oracle from a clean checkout.
- `MYPY_CACHE_DIR` is overridden by `--cache-dir` on the command line, and a change can set `cache_dir` in its own mypy config. That is visible in the diff, and CI starts with no cache.

## Open questions for the owner (remove before freezing)

1. **A read-only `.git` in the sandbox.** If human check 3 shows that a sandboxed `verify` fails in `compute_tree_hash` because `git add` cannot write objects, U4 alone does not give a working sandboxed `verify`. A further bullet would then be needed: the tree hash writes objects into a fresh temporary object directory (`GIT_OBJECT_DIRECTORY`, with the real one as `GIT_ALTERNATE_OBJECT_DIRECTORIES`). Add it to U4 now, or wait for the live check?
2. **Unexpandable file names (U1).** A tracked file whose name contains `*?[]()\` is only listed under `unexpanded`. The alternative is to refuse the profile (exit 3) until the file is renamed or the policy names it with a directory pattern. Warning was chosen so that one odd name does not block the whole profile.
3. **Shallow refusal scope (U2).** Every mode except `guard --mode ci` refuses, including `guard --mode pre-commit`/`pre-push` and `pack`/`validate`. Should the human-run git-hook modes be exempt as well?
4. **U3's walk.** `verify` walks the whole work tree, as the sourceless-bytecode check already does, and asks `git check-ignore` only about the special files it finds. A FIFO or socket in a non-ignored tool directory (for example a dev server's socket in the repo root) then blocks `verify` until it is removed or ignored.
