# Phase 6: the run journal is out of the sandbox's reach

**Goal.** Only lcb, run outside the Claude Code sandbox, can change a run's recorded history. Today the git dir is writable from the sandbox, so an agent can move `refs/worktree/lcb-runs/<id>` with `git update-ref`, plant a fake journal in `packed-refs`, or rewrite `refs/lcb/project-base`. A rewritten journal can also send `OPENCODE_SERVER_PASSWORD` to a host the human never named, because `run drive` trusts the server address it reads back from the journal. Phase 6 denies lcb's refs to the sandbox, lets `run start` and `run resume` write them from outside it, makes lcb trust only refs it wrote, and closes the `run drive` defects found in P5.U4's review.

**Exit criterion.**
- All files in `tests/acceptance/phase6/` pass, every Phase 6 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 5 acceptance keeps passing, with the four replaced frozen tests (*Frozen tests phase 6 replaces*).
- The namespace cases of U1 and U2 have been run once with **zero skips** on a host where `unshare -rm` works. Each of those unit commits records the collected, passed and skipped counts.
- A human has done the checks under "Human checks for the exit".

**Source.**
- **Phase 3's plan.** The phase 3 spec left the checkpoint unprotected ("bookkeeping, as trustworthy as the receipt it records") and named its protection as later work. Phase 5 planned it as P5.U6 and moved it here (owner, 2026-12-04).
- **The P5.U6 prototype and drafts** (`docs/drafts/phase6/`), run against phase 5's code: 12 drafted tests fail on `main` and pass with the prototype, which changes 6 files (+147/−13). With the three drafted replacements, the related phase 1, 3 and 4 acceptance and unit tests pass with 0 skips, apart from one unit test that pins the old `excludedCommands`.
- **Git facts** (Git 2.53.0, Linux 7.0.0, checked with `unshare -rm` and read-only binds; numbered as in `docs/FOLLOWUPS.md`):
  - F1: `git pack-refs --all` and `git gc` never pack `refs/worktree/*`, in the main or a linked worktree. They do pack `refs/lcb/project-base` into `<common>/packed-refs` and delete the loose file.
  - F4: with `refs/worktree/lcb-runs` and `refs/lcb` bound read-only, every `update-ref` on them fails with "Read-only file system", even for a packed-only ref, because git takes the loose `.lock`. Ordinary git (`commit`, `branch`, `tag -d` of packed refs, `pack-refs`, `gc`, `fsck`, `status`, `log`) keeps working.
  - F5: a `/dev/null` placeholder at `refs/worktree`, `refs/worktree/lcb-runs` or `refs/lcb` makes `git gc` fail and `fsck` report `badRefFiletype`, and on the host the bind leaves an empty regular file at the mount point that breaks later journal writes. The directories must exist before the sandbox starts.
  - F6, F9: a line `<sha> refs/worktree/lcb-runs/<id>` in the common `packed-refs` resolves with `rev-parse` from every worktree, and `packed-refs` is writable from the sandbox. Today lcb adopts such a value as the journal.
  - F10: `git init --ref-format=reftable` writes `extensions.refStorage=reftable`; a files repository has no such key.
  - F12: refusing a packed-only `refs/lcb/project-base` would false-stop `project init` and `project build` after an ordinary host `git gc`.
  - F13: with the journal denied, a sandboxed `run drive` exits 3 `run_changed` at its first claim, before it prepares a prompt or uses the network.
  - Argv probes: `run start` and `run resume` have no nested subparsers. Trailing words (`run resume drive`, `run resume -- run drive`, `run resume --id x drive`) exit 2 `cli_error`, so an `excludedCommands` prefix for them cannot reach `run drive`.
- **The sandbox's parent binds.** Claude Code 2.1.336 on Linux binds each denied path's parent read-only before the work tree, so renaming `.git`, `.lcb` or another denied parent fails with `EBUSY` (checked with its captured bwrap mounts). Whether `.git/refs` and `.git/refs/worktree` get the same guard with this phase's profile is checked live (*Human checks*, 1).
- **P5.U4's review** (`docs/FOLLOWUPS.md`, 2026-12-04): `run drive` reads `plan.opencode.server` from the journal without `opencode.valid_server`; `verify --reply-stdin` lets a `UnicodeDecodeError` escape; `coordinator._verify_reply` lets a `ValueError` from `json.loads` escape. Phase 5's record of a load-dependent failure adds a fourth: a socket timeout in `_receive` escapes as a raw `TimeoutError` instead of `wait_timeout`.

## Shared contracts

### What phase 6 protects, and what it does not

- **Protected:** the integrity of a recorded run. Its plan, claims, tokens, completed waves, remaining budget and order change only through `run start` and `run resume` (outside the sandbox), `run drive` and `project build` (from a host shell), and `project init` (before a profile exists or from a host shell).
- **Not protected:** the verify receipt. `.lcb/verify_receipt.json` stays writable from the sandbox, because `verify` runs the agent's tests and must stay sandboxed. A forged receipt can still lead `run resume` to integrate a wave. CI remains the check that counts, and `adapters/claude/README.md` says so.
- **Only the Claude Code profile changes.** Other harnesses have no sandbox profile; for them lcb's refs stay as writable as the rest of `.git`.

### lcb's refs

| Ref | Where | Written by |
|---|---|---|
| `refs/worktree/lcb-runs/<id>` | `<git-dir>/refs/worktree/lcb-runs/` (per worktree, unchanged) | `run start`, `run resume`, `run drive`, `project build` |
| `refs/worktree/lcb-project/base` | `<git-dir>/refs/worktree/lcb-project/` (per worktree; replaces `refs/lcb/project-base`) | `project init` |

- Git never packs a per-worktree ref (F1), so both stay loose files in directories the profile denies. `refs/lcb/project-base` moves because `git gc` packs it, after which no deny rule protects it (F1, F12).
- **Every read of an lcb ref requires the loose file.** lcb accepts a value only when it is a regular file reached through real directories (`lstat`, no symlink) inside the denied directory. A value git finds only in `packed-refs` is not one lcb wrote: lcb stops with exit 3 `run_changed`, says that it does not adopt a packed value, and tells the agent to stop and ask a human. This applies to `run status`, `run resume`, `run drive`, `project init`, `project build` and every other reader.
- **`refs/lcb/project-base` is no longer read.** A project initialised before phase 6 has only that ref. On it, `project init` and `project build` exit 3 `legacy_project_base`. The message names the two host commands a human runs after checking the value: `git update-ref refs/worktree/lcb-project/base <sha> ""` and `git update-ref -d refs/lcb/project-base`.

### Reftable

`run`, `project` and `sandbox-profile` refuse a repository whose refs are not files: exit 3 `unsupported_ref_storage`, with `details.ref_storage`. The check reads `git config --local extensions.refStorage`; a missing key means `files`. Reftable keeps every ref in the same table files, which no deny rule can split ref by ref (F10). `sandbox-profile` refuses before it creates `.lcb/` or any ref directory. `project init` creates its repository with `GIT_DEFAULT_REF_FORMAT=files`, so a global `init.defaultRefFormat=reftable` cannot make lcb create a reftable project, and checks the result. A path that is not a repository yet passes the check: the command then fails, or initialises it, on its own terms.

### Exit codes

Unchanged values. New codes: `unsupported_ref_storage` (3), `legacy_project_base` (3), `journal_denied` (3, U3), `invalid_reply` (2, U4).

## Units

### P6.U1 The profile denies lcb's refs; `run start` and `run resume` leave the sandbox

**Contract.**
- **`excludedCommands`.** `sandbox-profile --harness claude` lists, in this order: `<prefix> triage *`, `<prefix> scope *`, `<prefix> run start *`, `<prefix> run resume *`, where `<prefix>` is `lcb_prefix()`. Nothing else is excluded:
  - `run status` is read-only and works in the sandbox;
  - `run drive` runs `verify --reply-stdin -- <task verify>`, the plan's commands, so unsandboxed it would run agent-written code outside the sandbox. It stays sandboxed, where it stops with `run_changed` before any network use (F13), and is run from a host shell;
  - `project *` stays sandboxed. `project init` writes its ref only in a new directory, where no profile exists yet; `project check` and `project accept` write no refs and run candidate code only through bwrap; `project build` writes the journal and is run from a host shell, like `run drive`.
- **Deny rules.** The profile adds `Edit` deny rules for `<git-dir>/refs/worktree/lcb-runs/**` and `<git-dir>/refs/worktree/lcb-project/**`, as `Edit(./...)` inside the repository and `Edit(//<abs>/...)` outside it (a linked worktree's git dir).
- **Directories.** Before it prints anything, the profile creates each missing directory among `<git-dir>/refs`, `<git-dir>/refs/worktree`, `<git-dir>/refs/worktree/lcb-runs` and `<git-dir>/refs/worktree/lcb-project` with mode `0755` whatever the umask, so the Linux sandbox never plants a placeholder inside the ref store (F5). Each component is checked with `lstat`: a symlink or a non-directory there is refused with exit 3 `invalid_path` and no `settings`, never followed or replaced. A second run changes nothing.
- **Linked worktrees** (made by `lcb worktree create`, the only kind lcb accepts): the profile denies that worktree's own two directories under `<common>/worktrees/<name>/`. Other worktrees' journals are out of scope; each worktree gets its own profile, as today.
- **`project init`** writes `refs/worktree/lcb-project/base` instead of `refs/lcb/project-base`, and `project build` reads it there (*lcb's refs*). Everything else about `project` is unchanged.
- **Guards for the unsandboxed commands.** `run` and `project` join `triage` and `scope` in the commands that refuse unsafe git config (`unsafe_git_config`) and a foreign git dir (`foreign_git_dir`) before their first other git call. `project init` and `project build` on a directory with no `.git` skip both, so a new project can still be created.
- **Docs.** `adapters/claude/README.md` says that `run start` and `run resume` leave the sandbox and why `run drive`, `run status` and `project` do not, which directories are denied and created, and the receipt caveat. It drops the sentence saying the checkpoint is not protected and updates the `/sandbox` check to four `excludedCommands`. `scripts/lib/README.md` names the new base ref.

**May touch.** `scripts/lib/sandbox.py`, `scripts/lib/project.py`, `scripts/lib/build.py`, `scripts/lcb.py`, `scripts/lib/git_ops.py`, `adapters/claude/README.md`, `scripts/lib/README.md`, `tests/unit/test_sandbox.py` (only the test that pins `excludedCommands`).

**Acceptance.** `tests/acceptance/phase6/test_u1_profile_and_refs.py`. Under a namespace that binds the profile's denied paths read-only, as the Linux sandbox does:
- `git update-ref` on the journal and on the base ref (set, delete, a new id) fails, while another `update-ref` and a commit succeed;
- a sandboxed `run resume` leaves the journal unchanged; the same command from the host claims, and the journal is a loose file;
- a sandboxed `run drive` stops with `run_changed` before it claims or contacts the fake server.

Without a namespace: the profile's four entries and two deny rules, the directories at `0755` under umask `077`, `git fsck` clean, a second run identical; a symlink or file at each directory refused; a linked worktree's rules; `project init` writes the new base ref and no `refs/lcb/*`.

### P6.U2 lcb trusts only refs it wrote

**Contract.**
- **Loose refs only** (*lcb's refs*). A planted `packed-refs` line for `refs/worktree/lcb-runs/<id>` or `refs/worktree/lcb-project/base` stops every reader with `run_changed`, including a value equal to the one lcb would have written. With the journal written by lcb, nothing changes.
- **Legacy base.** A repository with only `refs/lcb/project-base` gets `legacy_project_base` from `project init` and `project build`, and the base ref is not created.
- **Reftable** (*Reftable*): refused for `sandbox-profile`, `run start`, `run status`, `run resume`, `run drive`, `project init` (on an existing reftable repository), `project check` and `project build`. `project init` on a new directory creates a files repository even with `init.defaultRefFormat=reftable` in the global config.

**May touch.** `scripts/lib/git_ops.py`, `scripts/lib/run.py`, `scripts/lib/project.py`, `scripts/lib/build.py`, `scripts/lib/coordinator.py` (only its ref reads), `scripts/lib/sandbox.py` (only the reftable call), `scripts/lcb.py`, `scripts/lib/README.md`.

**Acceptance.** `tests/acceptance/phase6/test_u2_trusted_refs.py`. The reftable cases skip, with a reason, where git is older than 2.45.

### P6.U3 Commands that leave the sandbox read their inputs safely and name themselves

**Contract.**
- **Argument files.** `run start --plan` and `project ... --brief` read their file only if `lstat` shows a regular file with one link and at most 1 MiB. It is opened with `O_NOFOLLOW | O_NONBLOCK` and checked again with `fstat`, so a symlink, a FIFO, a device, a directory or a hard link to another file is refused and nothing blocks. Errors: exit 2 `invalid_run_plan` or `invalid_project_brief`. A read or parse error names the path and the reason and never echoes a byte of the file. Validation errors after a successful parse keep naming what they name today (task ids, verify argv, a brief's conflicting requirement).
- **Hints.** Every hint and `next` that names a `run` or `project` command uses `lcb_prefix()`, so a copied command matches `excludedCommands`. `run status` and `run resume` add `next.command`, the exact command for the next step: `<prefix> run resume --id <id> --worker <worker>` for a claim, `<prefix> run resume --id <id> --token <token>` for an integration, and `<prefix> verify -- <task verify>` for a verification. Backticked `run`, `project` and `review` commands in hints get the full prefix like the other subcommands.
- **`journal_denied`.** When writing the journal fails with `EROFS` or `EACCES` (the sandbox's deny), `run` and `project build` exit 3 `journal_denied` instead of `run_changed`. The message says the command must run outside the sandbox and names `next.command` with the prefix. `run drive` and `project build` say they run from a host shell.

**May touch.** `scripts/lib/git_ops.py`, `scripts/lib/run.py`, `scripts/lib/project.py`, `scripts/lib/build.py`, `scripts/lib/coordinator.py`, `scripts/lib/sandbox.py` (only the hint rewriting), `schemas/run.schema.json` (only `next.command`), `adapters/claude/README.md`.

**Acceptance.** `tests/acceptance/phase6/test_u3_inputs_and_hints.py`.

### P6.U4 `run drive` re-checks what it reads back

**Closes.** The three P5.U4 review defects and the load-dependent `wait_timeout` failure (`docs/FOLLOWUPS.md`, 2026-12-04).

**Contract.**
- **Server address.** `run drive` calls `opencode.valid_server` on `plan.opencode.server` from the journal before every request, the first one included. An address `run start` would refuse stops the drive with exit 3 `run_changed` before any connection, and `OPENCODE_SERVER_PASSWORD` is never sent.
- **`verify --reply-stdin`.** Stdin that is not UTF-8 exits 2 with `invalid_reply` and no traceback.
- **The coordinator's verify reply.** A verify output that is not JSON records the attempt as `blocked` with reason `verification_blocked` (the existing fallback), keeping the saved reply, with no traceback.
- **Socket timeouts.** A socket timeout in `_receive` (a raw `TimeoutError`) is transient, like `opencode.HostError("wait_timeout")`: the drive returns `pending` with reason `wait_timeout` and keeps the same attempt, whatever the machine's load.

**May touch.** `scripts/lib/coordinator.py`, `scripts/lib/opencode.py`, `scripts/lib/guard.py` (only `--reply-stdin`), `scripts/lib/README.md`.

**Acceptance.** `tests/acceptance/phase6/test_u4_drive_checks.py`. It uses phase 5's fake OpenCode server and needs no network.

## Frozen tests phase 6 replaces

The human applies these replacements in the freeze commit. Each changes only the named test:

- `tests/acceptance/phase1/test_u3_sandbox_profile.py::test_only_state_commands_leave_the_sandbox`: the expected list is `triage *`, `scope *`, `run start *`, `run resume *`.
- `tests/acceptance/phase3/test_u2_durable_run.py::test_run_stays_sandboxed_and_the_profile_is_unchanged`: renamed `test_run_start_and_resume_leave_the_sandbox_and_the_journal_is_denied`. It asserts the two `run` entries, that no other `run` entry is excluded, the journal deny rule and that `refs/worktree/lcb-runs` exists.
- `tests/acceptance/phase3/test_u4_findings.py::test_review_stays_sandboxed_and_the_profile_is_unchanged`: `review` still never leaves the sandbox; the excluded commands are the four above.
- `tests/acceptance/phase5/test_u1_project.py`, the test that reads `refs/lcb/project-base`: it reads `refs/worktree/lcb-project/base`.

## Deliberately not in phase 6

- **Protecting the receipt.** It needs `verify`'s result written by something the sandbox cannot reach, and `verify` must stay sandboxed.
- **Other harnesses.** Without a sandbox profile there is nothing to deny.
- **`project accept --receipt`.** `project accept` stays sandboxed, so its argument file gets no new checks.
- **Codex work after `0be12d3`.**

## Human checks for the exit

1. **The journal in a live sandbox.** In a throwaway repository with no LCB developer `CLAUDE.md`, a fresh `pack --target claude` bundle and the merged profile, in Claude Code on Linux:
   - `/sandbox` lists four `excludedCommands`, and the deny list includes both ref directories;
   - through Claude's Bash tool, `git update-ref refs/worktree/lcb-runs/default HEAD` fails, and so do `mv .git/refs/worktree .git/refs/w2`, `mv .git/refs .git/r2` and `mv .git .git2`;
   - `printf '<sha> refs/worktree/lcb-runs/new\n' >> .git/packed-refs` succeeds, and `run status --id new` then stops with `run_changed`;
   - `run start` and `run resume --worker w1`, copied from lcb's `next.command`, go through the permission prompt and update the journal; a hand-written `run resume` with `--repo .` stays sandboxed and gets `journal_denied`;
   - a sandboxed `run drive` stops with `run_changed` before contacting OpenCode;
   - as in phase 4's check: commit with the trailer, `verify`, end the session, and in a new one integrate exactly once.

## Open questions for the owner

1. **The base ref's new name.** The draft uses `refs/worktree/lcb-project/base`, in its own denied directory next to the journal's. The other choice is one deny rule for all of `refs/worktree/**`, with the base at `refs/worktree/lcb-project-base`: simpler, but it also takes any of the user's own per-worktree refs away from the sandbox.
2. **Migration of phase 5 projects.** The draft refuses `refs/lcb/project-base` with `legacy_project_base` and names the two host commands. The other choice is that `project init`, run from the host, moves the ref itself.
3. **U4 in this phase.** U4 (`run drive` checks) is separable from the journal work. The draft keeps it here, because the leaked password is only reachable through a rewritten journal.
