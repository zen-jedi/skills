# Phase 6: the run journal is out of the sandbox's reach

**Goal.** Only lcb, run outside the Claude Code sandbox, can change a run's recorded history. Today the git dir is writable from the sandbox, so an agent can move `refs/worktree/lcb-runs/<id>` with `git update-ref`, plant a fake journal in `packed-refs`, or rewrite `refs/lcb/project-base`. A rewritten journal can also send `OPENCODE_SERVER_PASSWORD` to a host the human never named, because `run drive` trusts the server address it reads back from the journal. Phase 6 denies lcb's refs to the sandbox, lets `run start` and `run resume` write them from outside it, makes lcb trust only refs it wrote, and closes the `run drive` defects found in P5.U4's review.

**Exit criterion.**
- All files in `tests/acceptance/phase6/` pass, every Phase 6 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 5 acceptance keeps passing, with the replaced frozen tests (*Frozen tests phase 6 replaces*: four from U1–U4, one from U6).
- Every namespace case in `tests/acceptance/phase6/` has been run once with **zero skips** on a host where `unshare -rm` works. Each unit commit whose acceptance file has such cases records the collected, passed and skipped counts.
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
  - F13: with the journal denied, a sandboxed `run drive` exits 3 `run_changed` at its first claim on a fresh unclaimed run, before it prepares a prompt or uses the network. A saved pending attempt is received from OpenCode before the next journal write, so on recovery the drive may reach the (validated, U4) server before it stops.
  - Argv probes: `run start` and `run resume` have no nested subparsers. Trailing words (`run resume drive`, `run resume -- run drive`, `run resume --id x drive`) exit 2 `cli_error`, so an `excludedCommands` prefix for them cannot reach `run drive`.
- **The sandbox's parent binds.** Claude Code 2.1.336 on Linux binds each denied path's parent read-only before the work tree, so renaming `.git`, `.lcb` or another denied parent fails with `EBUSY` (checked with its captured bwrap mounts). Whether `.git/refs` and `.git/refs/worktree` get the same guard with this phase's profile is checked live (*Human checks*, 1).
- **P5.U4's review** (`docs/FOLLOWUPS.md`, 2026-12-04): `run drive` reads `plan.opencode.server` from the journal without `opencode.valid_server`; `verify --reply-stdin` lets a `UnicodeDecodeError` escape; `coordinator._verify_reply` lets a `ValueError` from `json.loads` escape. Phase 5's record of a load-dependent failure adds a fourth: a socket timeout is reported with the reason string `TimeoutError` (the exception's class name, wrapped by `OpenCode.request`) instead of `wait_timeout`, so a test that expects `wait_timeout` fails under load.

## Shared contracts

### What phase 6 protects, and what it does not

- **Protected:** the integrity of a recorded run. Its plan, claims, tokens, completed waves, remaining budget and order change only through `run start` and `run resume` (outside the sandbox), `run drive` and `project build` (from a host shell), and `project init` (before a profile exists or from a host shell).
- **Not protected:** the verify receipt. `.lcb/verify_receipt.json` stays writable from the sandbox, because a manual `verify` through Claude's Bash tool runs the agent's tests and must stay under the profile. The verifier of a host-side `run drive` runs on the host instead (U1). Either way a passing receipt records the command's result; it does not by itself show where the command ran or how it was isolated. A forged receipt can still lead `run resume` to integrate a wave. CI remains the check that counts, and `adapters/claude/README.md` says so.
- **Only the Claude Code profile changes.** Other harnesses have no sandbox profile; for them lcb's refs stay as writable as the rest of `.git`.

### lcb's refs

| Ref | Where | Written by |
|---|---|---|
| `refs/worktree/lcb-runs/<id>` | `<git-dir>/refs/worktree/lcb-runs/` (per worktree, unchanged) | `run start`, `run resume`, `run drive`, `project build` |
| `refs/worktree/lcb-project/base` | `<git-dir>/refs/worktree/lcb-project/` (per worktree; replaces `refs/lcb/project-base`) | `project._bootstrap`, called by `project init` and a first-time `project build` |

- Git never packs a per-worktree ref (F1), so both stay loose files in directories the profile denies. `refs/lcb/project-base` moves because `git gc` packs it, after which no deny rule protects it (F1, F12).
- **Every lookup lcb trusts checks the loose file.** Every lookup used to trust a journal or the project base, existence checks included, accepts a value only when it is a direct object id (hex, the repository's hash length; not `ref: ...` and nothing else) read, at the time of the lookup, from a regular file reached through real directories (`lstat`, no symlink) inside the denied directory, and when `packed-refs` has no entry for that exact name. Git never packs these names (F1), so any packed entry for one is planted, whether or not a loose file exists and whatever its value: lcb stops with exit 3 `run_changed`, says that it does not adopt a packed value, and tells the agent to stop and ask a human. The readers today are `run._ref` (used by `run.transition`, the coordinator's compare-and-swap and `build`'s existence check), `project._bootstrap` and `build.contract_at`; each must use the trusted reader. Independent git audits (scenario drivers, matrix tooling, test helpers) and caller-selected `--ref` revisions keep their current meaning.
- **`refs/lcb/project-base` is no longer read.** A project initialised before phase 6 has only that ref. On it, `project init` and `project build` exit 3 `legacy_project_base`. The message names the two host commands a human runs after checking the value: `git update-ref refs/worktree/lcb-project/base <sha> ""`, with `<sha>` replaced by the value `refs/lcb/project-base` holds, and `git update-ref -d refs/lcb/project-base`.

### Reftable

`run`, `project` (every subcommand, `project accept` included) and `sandbox-profile` refuse a repository whose refs are not files: exit 3 `unsupported_ref_storage`, with `details.ref_storage`. The check reads `git config --local extensions.refStorage`; a missing key means `files`. Reftable keeps every ref in the same table files, which no deny rule can split ref by ref (F10). `sandbox-profile` refuses before it creates `.lcb/` or any ref directory. `project init` creates its repository with `GIT_DEFAULT_REF_FORMAT=files`, so a global `init.defaultRefFormat=reftable` cannot make lcb create a reftable project, and checks the result. A path that is not a repository yet passes the check: the command then fails, or initialises it, on its own terms.

### Exit codes

Unchanged values. New codes: `unsupported_ref_storage` (3), `legacy_project_base` (3), `journal_denied` (3, U3), `invalid_reply` (2, U4).

## Units

### P6.U1 The profile denies lcb's refs; `run start` and `run resume` leave the sandbox

**Contract.**
- **`excludedCommands`.** `sandbox-profile --harness claude` lists, in this order: `<prefix> triage *`, `<prefix> scope *`, `<prefix> run start *`, `<prefix> run resume *`, where `<prefix>` is `lcb_prefix()`. Nothing else is excluded:
  - `run status` is read-only and works in the sandbox;
  - `run drive` runs `verify --reply-stdin -- <task verify>`, the plan's commands, so unsandboxed it would run agent-written code outside the sandbox. It is not excluded. In the sandbox, a fresh unclaimed run stops at its first journal write with exit 3, before any request reaches OpenCode (F13). A human runs it from a host shell, and then its verifier runs in the host's environment, not in the sandbox, as when the human runs the project's tests by hand; nothing in this phase claims that verification ran sandboxed;
  - `project *` stays sandboxed. `project init` writes its ref only in a new directory, where no profile exists yet; `project check` and `project accept` write no refs and run candidate code only through bwrap; `project build` writes the journal and is run from a host shell, like `run drive`.
- **Deny rules.** The profile adds `Edit` deny rules for `<git-dir>/refs/worktree/lcb-runs/**` and `<git-dir>/refs/worktree/lcb-project/**`, as `Edit(./...)` inside the repository and `Edit(//<abs>/...)` outside it (a linked worktree's git dir).
- **Directories.** Before it prints anything, the profile creates each missing directory among `<git-dir>/refs`, `<git-dir>/refs/worktree`, `<git-dir>/refs/worktree/lcb-runs` and `<git-dir>/refs/worktree/lcb-project` with mode `0755` whatever the umask, so the Linux sandbox never plants a placeholder inside the ref store (F5). Each component is checked with `lstat`: a symlink at any of the four, or a non-directory at any but `refs` (where git would no longer see a repository), is refused with exit 3 `invalid_path` and no `settings`, never followed or replaced. A second run changes nothing.
- **Linked worktrees** (made by `lcb worktree create`, the only kind lcb accepts): the profile denies that worktree's own two directories under `<common>/worktrees/<name>/`. Other worktrees' journals are out of scope; each worktree gets its own profile, as today.
- **The base ref moves.** `project._bootstrap` (called by `project init` and a first-time `project build`) writes `refs/worktree/lcb-project/base` instead of `refs/lcb/project-base`, and `_bootstrap` and `build.contract_at` read it there (*lcb's refs*). A linked worktree does not inherit a base: a direct hosted-build `run start` there with no local base exits with `missing_project_baseline`, as a checkout without a baseline does today. Everything else about `project` is unchanged.
- **Guards for the unsandboxed commands.** `run` and `project` join `triage` and `scope` in the commands that refuse unsafe git config (`unsafe_git_config`) and a foreign git dir (`foreign_git_dir`) before their first other git call. `project init` and `project build` on a directory with no `.git` skip both, so a new project can still be created.
- **Docs.** `adapters/claude/README.md` says that `run start` and `run resume` leave the sandbox and why `run drive`, `run status` and `project` do not, which directories are denied and created, and the receipt caveat. It tells the two verify runs apart with these three sentences, verbatim: "A manual `verify` through Claude's Bash tool runs under the profile.", "The verifier of a host-side `run drive` runs on the host, not in the sandbox." and "A passing receipt does not by itself show where the command ran or how it was isolated." It drops the sentence saying the checkpoint is not protected and updates the `/sandbox` check to four `excludedCommands`. `scripts/lib/README.md` names the new base ref.

**May touch.** `scripts/lib/sandbox.py`, `scripts/lib/project.py`, `scripts/lib/build.py`, `scripts/lcb.py`, `scripts/lib/git_ops.py`, `adapters/claude/README.md`, `scripts/lib/README.md`, `tests/unit/test_sandbox.py` (only the test that pins `excludedCommands`).

**Acceptance.** `tests/acceptance/phase6/test_u1_profile_and_refs.py`. Under a namespace that binds the profile's denied paths read-only, as the Linux sandbox does:
- `git update-ref` on the journal and on the base ref (set, delete, a new id) fails, while another `update-ref` and a commit succeed;
- a sandboxed `run resume` leaves the journal unchanged; the same command from the host claims, and the journal is a loose file;
- a sandboxed `run drive` on a fresh unclaimed run exits 3, leaves the journal unchanged, and the fake server sees no request. (U3 pins the code.)

Without a namespace: the profile's four entries and two deny rules, the directories at `0755` under umask `077`, `git fsck` clean, a second run identical; a symlink or file at each directory refused; a linked worktree's rules; `project init` writes the new base ref and no `refs/lcb/*`.

### P6.U2 lcb trusts only refs it wrote

**Contract.**
- **Loose refs only** (*lcb's refs*). Any `packed-refs` entry for `refs/worktree/lcb-runs/<id>` or `refs/worktree/lcb-project/base` stops every trusted reader with `run_changed`: packed-only, and next to a loose file with an equal or a different value, including the value lcb would have written. With only the loose file lcb wrote, nothing changes.
- **Legacy base.** A repository with only `refs/lcb/project-base` gets `legacy_project_base` from `project init` and `project build`, and the base ref is not created.
- **Reftable** (*Reftable*): refused for `sandbox-profile`, `run start`, `run status`, `run resume`, `run drive`, `project init` (on an existing reftable repository), `project check`, `project accept` and `project build`. `project init` on a new directory creates a files repository even with `init.defaultRefFormat=reftable` in the global config.

**May touch.** `scripts/lib/git_ops.py`, `scripts/lib/run.py`, `scripts/lib/project.py`, `scripts/lib/build.py`, `scripts/lib/coordinator.py` (only its ref reads), `scripts/lib/sandbox.py` (only the reftable call), `scripts/lcb.py`, `scripts/lib/README.md`.

**Acceptance.** `tests/acceptance/phase6/test_u2_trusted_refs.py`. Besides the packed cases, the journal and base readers refuse a loose file whose content is not a direct object id, and a symlink placed on the read path after the profile was generated. The reftable cases skip, with a reason, where git is older than 2.45.

### P6.U3 Commands that leave the sandbox read their inputs safely and name themselves

**Contract.**
- **Argument files.** `run start --plan` and `project ... --brief` read their file only if `lstat` shows a regular file with one link and at most 1 MiB. It is opened with `O_NOFOLLOW | O_NONBLOCK` and checked again with `fstat`, so a symlink, a FIFO, a device, a directory or a hard link to another file is refused and nothing blocks. Errors: exit 2 `invalid_run_plan` or `invalid_project_brief`. A read or parse error names the path and the reason and never echoes a byte of the file. Validation errors after a successful parse keep naming what they name today (task ids, verify argv, a brief's conflicting requirement).
- **Hints.** Every hint and `next_command` that names a `run` or `project` command uses `lcb_prefix()`, so a copied command matches `excludedCommands`. Backticked `run`, `project` and `review` commands in hints get the full prefix like the other subcommands.
- **`next_command`.** The responses of `run status` and `run resume` gain an optional top-level field `next_command`, a shell-quoted command for the next step. It is emitted only when every input is known, and it is not inside `next`, not stored in the checkpoint and not in `schemas/run.schema.json` (which describes `state.json`):
  - a manual claim: `<prefix> run resume --id <id> --worker <worker>`, only when this call was given `--worker`;
  - a manual integration: `<prefix> run resume --id <id> --token <token>`, with the active token;
  - a manual verification: `<prefix> verify -- <task verify>`;
  - every actionable step of hosted work (an OpenCode review or a hosted build: `claim`, `prepare`, `dispatch`, `verify`, `integrate`, `check_candidate`, `land`, also after a resume): `<prefix> run drive --id <id>`, for a host shell. This rule wins over the two above: a hosted verification needs the saved reply on stdin, which a bare `verify -- ...` cannot supply;
  - omitted for `commit`, `wait`, `done` and a human stop.
- **`journal_denied`.** When writing the journal fails with `EROFS` or `EACCES` (the sandbox's deny), `run` and `project build` exit 3 `journal_denied` instead of `run_changed`. The message contains `outside the sandbox` and repeats `next_command` when there is one; for `run drive` and `project build` it also contains `host shell`.

**May touch.** `scripts/lib/git_ops.py`, `scripts/lib/run.py`, `scripts/lib/project.py`, `scripts/lib/build.py`, `scripts/lib/coordinator.py`, `scripts/lib/sandbox.py` (only the hint rewriting), `adapters/claude/README.md`.

**Acceptance.** `tests/acceptance/phase6/test_u3_inputs_and_hints.py`. `next_command` is checked in each state it covers, manual and hosted (hosted review and hosted build, each actionable step; absent after `done`). The `EACCES` case (a journal directory lcb cannot write) needs a non-root user, as on the developer host and in CI, and skips, with a reason, under euid 0. No setup step depends on a wall-clock budget: pending attempts are built with a controlled clock. One namespace case recovers a pending hosted attempt across the sandbox: the host saves the attempt, a sandboxed `run drive` gets `journal_denied` with the journal and the pending attempt unchanged, and the host then completes the same session and message, with one prompt request and one integration in all.

### P6.U4 `run drive` re-checks what it reads back

**Closes.** The three P5.U4 review defects and the load-dependent `wait_timeout` failure (`docs/FOLLOWUPS.md`, 2026-12-04).

**Contract.**
- **Server address.** An address `run start` would refuse, read back from the journal as `plan.opencode.server`, stops `run drive` with exit 3 `run_changed` before any connection or `Authorization` header, so `OPENCODE_SERVER_PASSWORD` is never sent. The check runs on the common request path (`opencode.OpenCode.request`), which session creation, history reads and prompt submission all use, and surfaces as `LcbError`, not as a `HostError` that `_drive` would turn into a blocked attempt. The `/api/session` calls, message ids and lost-ack recovery are unchanged.
- **`verify --reply-stdin`.** Stdin that is not UTF-8 exits 2 `invalid_reply` before the verifier runs, with no traceback. Valid UTF-8, CRLF included, is passed on unchanged. A well-formed reply that fails its verifier stays `reply_rejected`.
- **The coordinator's verify reply.** When the `lcb verify` subprocess exits normally (exit 0 included) and its stdout is malformed, empty or not a JSON object, the attempt is `blocked` with reason `verification_blocked`, keeping the saved reply and reply id, with no traceback. Termination by a signal stays `verifier_interrupted`; a well-formed negative verification stays `reply_rejected`.
- **Transport timeouts.** `OpenCode.request` today wraps a socket timeout as a transient `HostError` whose reason is the class name `TimeoutError`. It becomes transient `wait_timeout` and is retried within the remaining budget. At expiry during dispatch the drive exits 4 with run status `running`, reason and `last_wait` equal to `wait_timeout`, and the same pending session and message ids, whatever the machine's load.

**May touch.** `scripts/lib/coordinator.py`, `scripts/lib/opencode.py`, `scripts/lib/guard.py` (only `--reply-stdin`), `scripts/lib/README.md`.

**Acceptance.** `tests/acceptance/phase6/test_u4_drive_checks.py`. It needs loopback networking only, with no live OpenCode server or model. The timeout case injects a transport timeout; phase 5's fake server stays for session and message recovery. The UTF-8 case feeds malformed bytes to `verify --reply-stdin` directly.

### P6.U5 The drive's wait budget bounds only the wait for OpenCode

**Closes.** The load-dependent failure of the frozen `tests/acceptance/phase5/test_u4_opencode.py::test_wait_budget_retains_the_same_attempt` (`docs/FOLLOWUPS.md`, 2026-12-04 and 2026-12-05). It has failed four times in two days with `KeyError: 'attempts'`: in the Stop hook, in a unit run and in Codex's runs.

**Why.** `coordinator._drive` checks `--wait-seconds` at the top of every loop step (`scripts/lib/coordinator.py:113` at `56959a5`), before the local steps `claim` and `prepare`. Under load, a short budget runs out while the drive is still claiming. The call then returns `wait_timeout` having recorded nothing: no claim progress, no attempt. Each later call with the same budget can lose the same race. A drive should always leave the run further on than it found it. The budget exists to bound waiting on a remote host.

**Contract.**
- **What the budget bounds.** `run drive --wait-seconds N` bounds only the wait for OpenCode, which is the `dispatch` step: session creation, prompt submission and polling for the reply (`_receive`). The deadline is checked only before a `dispatch` starts and inside `_receive`, as today.
- **Local steps always run.** `claim`, `prepare`, `verify`, `integrate`, `check_candidate` and `land` run whether or not the deadline has passed. Each one advances the run's state.
- **Where an expired call stops.** With the deadline passed, the drive keeps taking local steps until the next step is `dispatch`, `done` or `stop`.
  - At `dispatch` it does not contact OpenCode. It records `last_wait: "wait_timeout"` on the current attempt, saves, and returns exactly what an expired dispatch returns today: exit 4, run status `running`, reason `wait_timeout`, and the attempt's session and message ids kept.
  - So an expired call sends no prompt.
  - A call always ends: every local step changes the journal or the verify receipt, and so the next step, and a run has finitely many tasks and attempts.
- **`verify` is not cut short.** The budget does not bound the plan's verify commands. A slow `verify` that starts before the deadline runs to its end, and so does one that starts after it.
- **Unchanged:**
  - exit codes, `wait_timeout` and `last_wait`;
  - the `1..86400` range of `--wait-seconds`;
  - the coordinator lock;
  - the journal writes and their compare-and-swap;
  - lost-ack recovery;
  - everything P6.U3 and P6.U4 added.

- **Docs.** `scripts/lib/README.md` and `adapters/claude/README.md` each contain this sentence, verbatim: "`run drive --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, verifying and integrating always run, and the plan's verify commands are never cut short."

**May touch.** `scripts/lib/coordinator.py` (only `_drive`'s deadline check), `scripts/lib/README.md` and `adapters/claude/README.md` (the sentence above).

**Acceptance.** `tests/acceptance/phase6/test_u5_drive_budget.py`. It uses phase 6's controlled clock (`p6_helpers.Clock`, `p6_helpers.drive`) and the fake OpenCode server, so no case depends on the machine's load:
- **A budget spent before the claim.** The clock passes the deadline during the first status read. The drive still claims and prepares, then stops at `dispatch`: exit 4, `running`, `wait_timeout`, one attempt with a session, a message and `last_wait`, and zero prompt requests. A later drive completes the same session with exactly one prompt request.
- **A budget spent while the reply arrives.** The clock passes the deadline inside `_receive` after the answer. The drive still verifies and integrates.
  - In a one-task run it ends with exit 0, run status `accepted` and next step `done`.
  - In a two-task run it integrates the first task, claims and prepares the second, and stops at its `dispatch` with no prompt request for it.
- **A slow verify.** A verify command that moves the clock past the deadline completes, and its result is recorded.
- **Build mode.** The deadline passes after the candidate reply. `check_candidate` and `land` still run. This case runs the real candidate checks and needs bubblewrap, like P6.U3's hosted-build test.
- **The docs sentence**, verbatim, in both READMEs.
- **The phase 5 scenario under simulated load.** The steps of the frozen wait-budget test, with the budget made to expire before the claim, give the attempt that test reads.

### P6.U6 On the host, an empty `.lcb/scope.json` with no record is no scope

**Closes.** The transient `stop_for_human` from phase 6's live check (`docs/FOLLOWUPS.md`, 2026-12-05).

**Why.** Phase 4 assumed that only a process inside the sandbox ever sees a placeholder: "Hooks, `triage` and `scope` run outside the sandbox and never see one" (`docs/specs/phase-4.md`, *Shared contracts*). The live check disproves this for the host. Codex ran it twice with Claude Code 2.1.337 on Linux, with the bundle of `main@25fd844`, in a repository with no scope:
- While a sandboxed Bash command runs, the host sees `.lcb/scope.json` as an empty regular file with mode `0444`. This is the mount point under the sandbox's `/dev/null` bind (F5 describes the same effect inside the ref store).
- A host `run status` in that window returns `waiting_for_input`, `next: {action: stop, reason: stop_for_human}`, exit 4, with `run.stop_reason: null`.
- Right after the command exits the file is gone, and the same `run status` returns `running`, exit 0 again. The journal's SHA does not change.
- Without a `.lcb/` rule in `.gitignore`, `git status --untracked-files=all` on the host shows `?? .lcb/scope.json` for as long as the command runs.

Every host-side reader of the scope trips on it in that window. Claude Code runs hooks on the host, so this includes a hook that fires while another tool's sandboxed command runs:
- `triage._read_legacy_scope` reads a zero-byte regular file as `{}`, a present but unreadable scope (P4.U1). `run._next` stops on it, and so do `run start` and `project build`, which use it.
- The guard's loader (`guard._active_guard_scope`) fails with `invalid_scope`. So the PreToolUse hooks decide differently, `guard` in `cli`, `pre-commit` and `ci` modes changes its answer, and the Stop hooks block with `Malformed scope.json JSON`.
- `worktree land-check` (`worktree._verify_worktree_receipt`) parses the file on its own and fails with `invalid_scope_json`. That also blocks `worktree remove`.
- `scope release` with no scope unlinks any regular file at `.lcb/scope.json`, so it would remove the sandbox's mount point.

**Contract.**
- **What counts.** A `.lcb/scope.json` with no scope record (`triage.scope_state`: `recorded` is false) is no scope, exactly as when it is absent, if all of these hold:
  - lcb opened and read it successfully, and read zero bytes;
  - after the read, `lstat` of `.lcb/scope.json` names that same file (device and inode). So it is not a symlink, and a file swapped in after the read does not count;
  - that file is a regular file with one link.

  Anything else stays as today. An open or read error stays a present but unreadable scope (`{}`).
- **One decision, every reader.** These readers all take the decision from `triage.scope_state`:
  - `run status`, `run resume`, `run drive`, `run start` and `project build` (through `run._next`);
  - `guard` in every mode. That covers the PreToolUse and Stop hooks of the Claude Code (`hook-claude-*`) and zcode (`hook-zcode-*`) formats, `cli`, `pre-commit` and `ci`;
  - `triage` and `goldfish pack`;
  - `verify`'s choice of policy ref;
  - `scope release`;
  - `worktree land-check`, and so `worktree remove`.

  With `LCB_REQUIRE_SCOPE=1`, `run` stops with `missing_scope`, as for an absent file. `scope show` and `scope lock-tests` act on a scope file and need one. For an empty file they keep today's exit 2.
- **`worktree land-check` reads the scope through `scope_state`.** It no longer parses `.lcb/scope.json` on its own:
  - no scope gives `scope_present: false`, as for an absent file;
  - a tampered scope is the recorded copy turned `stop_for_human`. It gives `scope_present: true` and the reason `scope_stop_for_human`, and this includes a scope file deleted under a record, which `land-check` passed until now;
  - a present but unreadable scope with no record gives `invalid_scope_json`;
  - everything after the scope check (receipt and freshness) is unchanged.
- **lcb leaves the empty file alone.** It never deletes or rewrites it. `scope release` with no scope reports `released: false`, removes the verify receipt as today, and leaves an empty file that is no scope in place (same inode). A writing `triage` replaces it atomically through `write_state_file`, as it would replace any scope file.
- **What this guarantees, and what it does not.**
  - Every scope lcb writes is a non-empty JSON object with one link (`triage.write_scope`).
  - Inside the Claude Code sandbox the path is denied (`Edit(./.lcb/scope.json)`). When a scope exists the real file is bound read-only, and when none exists the sandbox sees `/dev/null`. So an agent in the sandbox can neither create nor empty the file.
  - **A recorded scope** (a writing `triage` under a policy) stays protected: an empty scope file under a record differs from the record and is tampering, as in P0.U11.
  - **An unrecorded scope** (`triage` with no policy writes no record) has nothing to compare against. A zero-byte file cannot be told apart from the placeholder, so emptying that scope on the host (a host process, a crash between truncate and write) reads as no scope. Deleting it on the host already lifts it with no trace, because P0.U11 protects only recorded scopes. The acceptance pins this limit.
- **Nothing else changes:**
  - Any other unreadable content with no record is still `{}` and still stops. That covers whitespace, `{}`, `null`, `[]`, malformed JSON and a NUL byte, as well as a symlink (even to an empty file), a hard-linked empty file, a FIFO, a socket, a directory or a device. Reading never blocks (P4.U1).
  - The sandbox-side placeholder (`git_ops.is_sandbox_placeholder`, a `/dev/null` character device) reads as before.
- **Other harnesses are out of scope.** Only Claude Code's Linux sandbox leaves this file on the host. The Gemini hook (`adapters/gemini/hooks/hooks.json`) and the OpenCode plugin (`adapters/opencode/index.mjs`) decide whether to call `guard` from whether the file exists, and they stay as they are. In a repository used by Claude Code and one of them at once, the other harness may see the file while a Claude Code sandboxed command runs; `docs/FOLLOWUPS.md` records this.
- **Docs.** `scripts/lib/README.md` contains this sentence, verbatim: "Without a record, an empty `.lcb/scope.json` reads as no scope: on the host, Claude Code's Linux sandbox leaves an empty file there while a sandboxed command runs." The README also states the limit for an unrecorded scope.

**May touch.**
- `scripts/lib/triage.py`: the legacy scope read, and a helper other modules call.
- `scripts/lib/guard.py`: how it loads the active scope (`_active_guard_scope` and the hooks' scope-file resolver), and `_handle_scope_release`'s removal of the scope file.
- `scripts/lib/worktree.py`: only `_verify_worktree_receipt`'s scope check.
- `scripts/lib/README.md`: the sentence above, the limit, and the P4.U1 sentence they qualify.
- `tests/unit/test_scope_placeholders.py`: only the two tests that pin an empty file as `{}`, `test_a_placeholder_scope_file_without_a_record_is_no_scope` and the `empty_file` case of `test_anything_else_at_the_scope_file_is_present_but_unreadable`. Each now uses a one-byte `"\n"` file, which stays `{}`.

**Acceptance.** `tests/acceptance/phase6/test_u6_host_scope_placeholder.py`. Every case runs lcb as a plain host process, except the regression guard for the sandbox-side placeholder, which skips with a reason when `unshare -rm` does not work. The host view is made with `touch` and `chmod`, in mode `0444` (as observed) and `0644`. Each case pins the answer it expects, not only that two answers agree.
- **No scope.** With an empty file and no record:
  - `run status` gives `running` with next step `claim` before, during and after (the live sequence), and `run resume --worker` claims;
  - `LCB_REQUIRE_SCOPE=1` gives `missing_scope`;
  - `guard --mode cli` and `goldfish pack` exit 2 `missing_scope`;
  - `guard --mode pre-commit` passes with `skipped: no_scope`, and `guard --mode ci` passes with no violations;
  - `hook-claude-pretool` and `hook-zcode-pretool` allow a `Write` to a source file and a test file, and deny one to `.lcb-policy.json` because the policy file is protected;
  - `hook-claude-stop` and `hook-zcode-stop` let the agent stop (exit 0, empty output);
  - `worktree land-check` gives `ok: true` and `scope_present: false`;
  - a writing `triage` succeeds, and `scope show` then reports no tampering;
  - `scope release` gives `released: false`, removes the receipt, and leaves the empty file with the same inode.
- **Still stops.**
  - Each unreadable content listed above stops `run status` with `stop_for_human`. So do a symlink to an empty file, a hard-linked empty file, and an empty file lcb cannot open (mode `0000`; skipped under euid 0).
  - A FIFO does not block.
  - When the reader is given an empty file while `.lcb/scope.json` names a real unrecorded scope, the result is that scope or `{}`, never no scope. The test redirects `os.open` in-process, which is what `read_regular_file` and `_read_legacy_scope` open with today.
  - An empty scope file under a record, in either mode, gives four answers:
    - `run` stops;
    - `guard` reports `scope_state_tampered`;
    - `scope show` reports `tampered`;
    - `land-check` gives `scope_stop_for_human`.
  - A scope file deleted under a record also gives `land-check` `scope_stop_for_human`.
- **The guarantee and its limit.**
  - A scope from a writing `triage` is non-empty, has one link and equals its record.
  - With no policy, `triage` writes a non-empty scope and no record. Emptying it on the host then reads as no scope (`guard --mode cli` gives `missing_scope`).
- **The docs sentence**, verbatim.

## Evidence from a scratch implementation

On a scratch clone of `main` at `e7617d6`, a change to 12 files (+328/−29) made every drafted test pass. The drafts collect 141 tests (U1 24, U2 54, U3 20, U4 43), and four more tests are replaced.
- On `main`'s code, 131 of the 141 fail and so do the four replacements. The 10 that pass are regression guards: `foreign_git_dir`, plan and brief validation messages, no `next_command` at a human stop, a CRLF reply, `reply_rejected`, `verifier_interrupted` and pending-attempt recovery.
- With the scratch change, the four phase 6 files and the four replaced files in full pass with 0 skips (222 tests). The whole suite passes too (`-n auto tests`, 1529 tests, 0 skips). The only non-frozen test that changes is `tests/unit/test_sandbox.py::test_profile_pins_the_repo_and_refuses_an_unquotable_one`, which pins `excludedCommands`.
- U3 and U4 passed three times in a row at a load average of up to about 139. The implementation must keep `run._save`'s signature: `tests/unit/test_run.py` replaces it with a positional-only function.

The scratch change is not part of this spec; each implementer writes their own.

**P6.U5 evidence.** On a scratch clone of `main` at `56959a5`, a 40-line change made all 18 U5 tests pass: the deadline check applies only before `dispatch`, plus the README sentence. On the unchanged code 10 of the 18 fail. The 8 that pass guard the unchanged behaviour. With the change, all of phase 6 and phase 5's OpenCode file pass (173 tests), and so does the whole suite (1548, 0 skips). The frozen `test_wait_budget_retains_the_same_attempt` was run 20 times under 64 busy loops on 32 cores: it passed 20 of 20 with the change, and failed 18 of 20 (`KeyError: 'attempts'`) without it.

**P6.U6 evidence.** Live: see U6's *Why*. On a scratch clone of `main` at `25fd844`:
- **The change.** About 50 lines in `triage.py`, `guard.py`, `worktree.py` and the README, plus the replacements below. The empty-file test compares `lstat` after the read with `fstat` of the opened file. A small `triage` helper tells `scope release` when the file is that placeholder. `land-check` calls `scope_state`.
- **The acceptance file.** All 34 U6 tests pass with the change. On the unchanged code 20 of the 34 fail; the 14 that pass guard the unchanged behaviour.
- **The rest of the suite.** With the change and without the replacements, exactly three existing tests fail, all of them pinning an empty file as `{}`: the phase 4 frozen case below and the two unit tests named in *May touch*. `tests/unit/test_worktree.py` passes unchanged. With the replacements, the whole suite passes (`-n auto tests`, 1582 tests, 0 skips).
- **Codex's review of the first draft** (2026-12-05) added three things: `worktree land-check` as a reader, `scope release` keeping the file, and the limit for an unrecorded scope. It also pinned each expected answer, added the `hook-claude-*` modes, a test of the read-then-swap case, and the two-way human check.

## Frozen tests phase 6 replaces

The human applies these replacements in the freeze commit. Each changes only the named test:

- `tests/acceptance/phase1/test_u3_sandbox_profile.py::test_only_state_commands_leave_the_sandbox`: the expected list is `triage *`, `scope *`, `run start *`, `run resume *`.
- `tests/acceptance/phase3/test_u2_durable_run.py::test_run_stays_sandboxed_and_the_profile_is_unchanged`: renamed `test_run_start_and_resume_leave_the_sandbox_and_the_journal_is_denied`. It asserts the two `run` entries, that no other `run` entry is excluded, the journal deny rule and that `refs/worktree/lcb-runs` exists.
- `tests/acceptance/phase3/test_u4_findings.py::test_review_stays_sandboxed_and_the_profile_is_unchanged`: `review` still never leaves the sandbox; the excluded commands are the four above.
- `tests/acceptance/phase5/test_u1_project.py`, the test that reads `refs/lcb/project-base`: it reads `refs/worktree/lcb-project/base`.
- P6.U6: `tests/acceptance/phase4/test_u1_scope_placeholders.py::test_an_unreadable_scope_file_without_a_record_stops_and_never_blocks`. The `empty_file` case becomes `newline`, a one-byte `"\n"` file, which still stops. `fifo` and `not_json` are unchanged. The replaced file is `docs/drafts/acceptance/phase4/test_u1_scope_placeholders.py`. This also makes P4.U1's sentence "An empty or malformed regular file is still `{}`" read, after P6.U6, as "a malformed regular file, or an empty one under a record". P6.U6 records the change here; the phase 4 spec stays as frozen.

## Deliberately not in phase 6

- **Protecting the receipt.** It needs a manual `verify`'s result written by something the sandbox cannot reach, while that `verify` must stay under the profile.
- **Other harnesses.** Without a sandbox profile there is nothing to deny.
- **`project accept --receipt`.** `project accept` stays sandboxed, so its argument file gets no new checks (it does get the reftable refusal).
- **Codex work after `0be12d3`.**
- **A scope written while a placeholder exists.** A host `triage` that runs while a sandboxed command runs replaces the empty file with a real scope. Whether Claude Code's cleanup then removes that file, or leaves it because it is no longer its own, is not known. With a record, a removed scope file stops the run as tampering (fail closed). Without a record, the scope would be lifted silently. P6.U6 changes neither case; the live check below records which one happens.

## Human checks for the exit

1. **The journal in a live sandbox.** In a throwaway repository with no LCB developer `CLAUDE.md`, a fresh `pack --target claude` bundle and the merged profile, in Claude Code on Linux:
   - `/sandbox` lists four `excludedCommands`, and the deny list includes both ref directories;
   - through Claude's Bash tool, `git update-ref refs/worktree/lcb-runs/default HEAD` fails, and so do `mv .git/refs/worktree .git/refs/w2`, `mv .git/refs .git/r2` and `mv .git .git2`;
   - `printf '<sha> refs/worktree/lcb-runs/new\n' >> .git/packed-refs` succeeds, and `run status --id new` then stops with `run_changed`;
   - `<prefix> run start --id default --plan <plan>`, written out in full by the human (no response has a `next_command` yet), goes through the permission prompt and creates the journal;
   - while the first task is still unclaimed, `run resume --id default --worker w1` with `--repo .` (not the profile's prefix) stays sandboxed and exits 3 `journal_denied`; the journal's SHA is unchanged;
   - `<prefix> run resume --id default --worker w1`, written out in full, goes through the permission prompt and claims;
   - commit with the trailer; the `verify` command copied from `next_command` runs sandboxed and passes;
   - end the session. In a new one, the `run resume --token` command copied from `run status`'s `next_command` goes through the permission prompt and integrates once; repeating it gives `already_integrated` with the journal unchanged;
   - a second run, started from the host with an OpenCode review plan: a sandboxed `run drive` on it stops with `journal_denied` before any request reaches OpenCode.
2. **P6.U6 in a live sandbox.** Same setup, in a repository with no scope:
   - while a sandboxed Bash command runs (it waits on a FIFO the host writes to), the host sees an empty `.lcb/scope.json`, and a host `run status` gives the same step as before the command;
   - in the same window, Claude Code's own hooks (`hook-claude-pretool` on a `Write`, `hook-claude-stop`) decide as they do without the file;
   - with a recorded scope from a writing `triage`, the same window changes nothing: the real file stays bound read-only, and `run status` and `scope show` report no tampering;
   - a host `triage` during the window, run twice: once with the policy (a recorded scope) and once without it (no record). After the Bash command exits, record for each run:
     - whether `.lcb/scope.json` and `<git-dir>/lcb/scope.json` exist;
     - the scope's lane;
     - what `run status` says.

     With a record, a lost scope file must stop the run (*Deliberately not in phase 6*).

## Decisions (owner, 2026-12-04)

1. **The base ref's new name.** `refs/worktree/lcb-project/base`, in its own denied directory next to the journal's. One deny rule for all of `refs/worktree/**` was rejected: it would also take the user's own per-worktree refs away from the sandbox.
2. **Phase 5 projects.** `refs/lcb/project-base` is refused with `legacy_project_base`, naming the two host commands. lcb does not move it itself, because it would adopt a value the sandbox could write.
3. **U4 stays in phase 6.** The password leak it closes is reachable only through a rewritten journal.
4. **P6.U5 is added after the phase 6 merge** (owner, 2026-12-05). It is a product fix: the wait budget bounds only the wait for OpenCode. It is not a larger budget in the frozen phase 5 test, which would slow every run and still depend on load.
5. **P6.U6: any empty regular file, not only mode `0444`** (owner, 2026-12-05). With no record, a zero-byte regular `.lcb/scope.json` is no scope whatever its mode, so a later Claude Code that creates the mount point with another mode does not bring the false stops back. Requiring `0444` was rejected; it would also have left the phase 4 frozen test as it is. Documenting the transient stop without a code change was rejected, because the Stop hook and PreToolUse hooks fail in the same window.
