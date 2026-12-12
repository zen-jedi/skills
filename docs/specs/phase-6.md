# Phase 6: the run journal is out of the sandbox's reach

**Goal.** Only lcb, run outside the Claude Code sandbox, can change a run's recorded history. Today the git dir is writable from the sandbox, so an agent can move `refs/worktree/lcb-runs/<id>` with `git update-ref`, plant a fake journal in `packed-refs`, or rewrite `refs/lcb/project-base`. A rewritten journal can also send `OPENCODE_SERVER_PASSWORD` to a host the human never named, because `run drive` trusts the server address it reads back from the journal. Phase 6 denies lcb's refs to the sandbox, lets `run start` and `run resume` write them from outside it, makes lcb trust only refs it wrote, and closes the `run drive` defects found in P5.U4's review.

**Exit criterion.**
- All files in `tests/acceptance/phase6/` pass, every Phase 6 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 5 acceptance keeps passing, with the replaced frozen tests (*Frozen tests phase 6 replaces*: four from U1–U4, one each from U6 and U7).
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
- **`verify` is not cut short by the wait budget.** `--wait-seconds` does not bound the plan's verify commands. A slow `verify` that starts before the deadline runs to its end, and so does one that starts after it. `--verify-seconds` (TD-28, default 900) bounds each verification the coordinator runs itself, including the second host checker; a deliberate expiry is a `verification_timeout` that cannot integrate.
- **Unchanged:**
  - exit codes, `wait_timeout` and `last_wait`;
  - the `1..86400` range of `--wait-seconds`;
  - the coordinator lock;
  - the journal writes and their compare-and-swap;
  - lost-ack recovery;
  - everything P6.U3 and P6.U4 added.

- **Docs.** `README.md` (the drive recovery paragraph), `scripts/lib/README.md` and `adapters/claude/README.md` each contain this sentence, verbatim: "`run drive --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, verifying and integrating always run. `--verify-seconds` (TD-28, default 900) bounds each verification the coordinator runs itself, including the second host checker; a deliberate expiry is a `verification_timeout` that cannot integrate."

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

### P6.U7 On the host, the sandbox's other mount points are neither a record nor a change

**Closes.** Human check 2's failure on P6.U6 (`5e0602f`, 2026-12-05).

**Why.** Codex ran human check 2 with Claude Code 2.1.337 on Linux on the bundle of `5e0602f` (evidence on the Codex host under `/var/tmp/lcb-p6-u6-live-*`). U6 worked: `.lcb/scope.json` no longer stopped anything. But in both fresh repositories a host `run status` during a sandboxed Bash command still exited 4 `stop_for_human`, and a run with a scope written beforehand exited 4 `working_tree_changed`. The journal's SHA never changed. The sandbox leaves two more kinds of mount point on the host:
- **`<git-dir>/lcb`.** The profile denies it (P0.U11). In a repository where it does not exist yet, because no scope was ever recorded and `lcb worktree create` never ran, the host sees an empty regular file with mode `0444` there. `triage._read_record` reads any non-directory there as an unusable record, so the scope is tampered. As a result:
  - `run status` stops with `stop_for_human`;
  - `triage` exits 3 `scope_locked`;
  - `hook-claude-pretool` denies a `Write`, and `hook-claude-stop` blocks.
- **The paths Claude Code protects.** Claude Code denies its own list of paths in its working directory and in each directory above it. The list in its 2.1.337 bundle has 23 entries, given below. The ones that do not exist are empty files on the host while the command runs, and `git status` shows them as untracked. lcb counts them as working-tree changes:
  - `run status` stops with `working_tree_changed`;
  - guard reports each one `out_of_scope` and counts it against `nontest_file_cap_exceeded`, so the Stop hooks block;
  - `triage` without a policy picks `stop_for_human` (`mixed_tidy_and_fix`).

In two control repositories, `<git-dir>/lcb` existed and the 23 paths were in `.git/info/exclude`. Nothing stopped there. P2.U3 already leaves the sandbox-side view of such a path out of every untracked list and the tree hash; that view is a `/dev/null` character device (`git_ops.is_sandbox_placeholder`). The host-side view, an empty regular file, was not covered.

**Contract.**
- **`<git-dir>/lcb`.** An empty regular file with one link at `git_ops.git_state_dir` (by `lstat`) is no record, exactly as when the path is absent.
  - **Anything else that is not a directory is still an unusable record (tampering).** That covers a non-empty file, a symlink (even to an empty file), a hard-linked empty file, a FIFO, a socket, and a device other than the sandbox placeholder. Reading never blocks.
  - **lcb leaves the file alone.** `triage` without a policy and `scope release` (`triage.clear_scope_record`) no longer unlink it.
  - **A recording `triage` refuses.** Under a policy `triage` must record the scope. While the file is there, it exits 3 `scope_record_placeholder` before it writes anything: neither `.lcb/scope.json` nor the record. The message says to run the same `triage` again after the sandboxed command ends. Until now that `triage` stopped on the tampered record (`scope_locked`). Without that, it would have written the scope file and then failed on the record.
  - **A recorded scope keeps P0.U11's protection.** Under a record `<git-dir>/lcb` is a directory. The sandbox binds the real directory, so no mount point is ever left there.
- **The working tree.** An untracked path is a host placeholder when both of these hold:
  - its name is one of the 23 below, at the top of the repository or under any directory in it (`pkg/.vscode`);
  - `lstat` gives a regular file of zero bytes with one link. The mode does not matter.

  The 23, all relative to a directory: `.gitconfig`, `.gitmodules`, `.bashrc`, `.bash_profile`, `.zshrc`, `.zprofile`, `.profile`, `.ripgreprc`, `.mcp.json`, `.vscode`, `.idea`, and, under `.claude/`, `commands`, `agents`, `skills`, `hooks`, `settings.json`, `settings.local.json`, `launch.json`, `workflows`, `routines`, `output-styles`, `scheduled_tasks.json` and `loop.md`.
- **One decision, every reader.** Every list that leaves out a sandbox placeholder today also leaves out a host placeholder. One predicate in `git_ops` makes the decision, and these lists use it:
  - the tree hash (`git_ops.compute_tree_hash`);
  - `triage`'s two untracked lists (`_list_repo_and_untracked_files`, `_dirty_status_paths`);
  - guard's untracked list (`_git_nul_paths`, used by `_collect_working_changes`).

  So all of these see the tree without the placeholders:
  - `run._next`, and through it `run status`, `run resume`, `run drive`, `run start` and `project build`;
  - `verify`'s tree hashes and receipt freshness;
  - `goldfish pack`;
  - `worktree land-check`'s freshness check;
  - the Claude Stop record;
  - guard in every mode, the hooks included;
  - `triage`'s lane.
- **Nothing else changes:**
  - **Only untracked paths count.** A tracked file on the list that is emptied is still a change, because the sandbox binds over a file that exists.
  - **Anything else is still a change.** That covers a non-empty file, a symlink, a hard-linked empty file, and an empty file whose name is not on the list (`notes.txt`, `.claude/settings.json.bak`).
  - The sandbox-side placeholder reads as before.
  - `worktree land-check`'s dirty count (`worktree._count_dirty_excluding_lcb`) and `ground`'s untracked list do not leave out a sandbox placeholder today either, and they stay as they are (`docs/FOLLOWUPS.md`).
- **What this costs:**
  - **An empty untracked file at one of those names is invisible to lcb on the host, whoever made it.** It has no content, and inside the sandbox Claude Code denies writes to every one of those paths.
  - **The list belongs to one Claude Code version.** It is `git_ops.CLAUDE_PROTECTED_PATHS`. If a later Claude Code adds a path, the false stop comes back for that path until the list grows. The README says so.
- **Docs.** `scripts/lib/README.md` contains this sentence, verbatim: "Claude Code's Linux sandbox also leaves an empty `<git-dir>/lcb` and an empty file at each path it protects in the working tree while a sandboxed command runs; lcb reads them as absent." It also names the list's Claude Code version.

**May touch.**
- `scripts/lib/git_ops.py`: the list, the predicate, and the placeholder exclusion in `compute_tree_hash`.
- `scripts/lib/triage.py`: `_read_record`, `write_scope`, `clear_scope_record`, and the two untracked lists.
- `scripts/lib/guard.py`: only the placeholder test in `_git_nul_paths`, and its import.
- `scripts/lib/README.md`: the sentence and the version note.
- Two unit tests that pin an empty file as something else, and nothing more in them:
  - `tests/unit/test_sandbox_placeholders.py::test_a_real_untracked_file_is_still_listed`: its "real" `.bash_profile` gets content;
  - `tests/unit/test_scope_placeholders.py::test_a_placeholder_record_is_no_record`: its non-directory record is a one-byte `"\n"` file.

**Acceptance.** `tests/acceptance/phase6/test_u7_host_placeholders.py`. Every case runs lcb as a plain host process. The host view is made with `touch` and `chmod`, in mode `0444` (as observed) and `0644`. Each case pins the answer it expects.
- **`<git-dir>/lcb` is no record.** With an empty file there:
  - `run status` gives `running` with next step `claim`, and `run resume --worker` claims;
  - `guard --mode cli` exits 2 `missing_scope`;
  - `hook-claude-pretool` and `hook-zcode-pretool` allow a `Write` to a source file and a test file, and deny one to `.lcb-policy.json`;
  - `hook-claude-stop` and `hook-zcode-stop` let the agent stop (exit 0, empty output);
  - with a policy, `triage` exits 3 `scope_record_placeholder`, writes no scope file and leaves the empty file with the same inode. Once the file is gone, the same `triage` records a scope equal to its file;
  - without a policy, `triage` writes its scope and leaves the empty file with the same inode;
  - `scope release` gives `released: false` and leaves the empty file with the same inode.
- **`<git-dir>/lcb` is still tampering** when it holds one byte, is a symlink to an empty file, is a hard-linked empty file, or is a FIFO. `run status` stops with `stop_for_human` without blocking, and `guard` reports `scope_state_tampered`. An emptied record file under a real record directory is tampering too.
- **The 23 paths are not changes.** With an empty file at each:
  - `run status` gives `claim`;
  - with a recorded scope and a fresh receipt, `run status` gives `claim`, `guard --mode cli` and `--mode ci` exit 0 with no violations, and `scope show` reports no tampering;
  - `hook-claude-stop` and `hook-zcode-stop` let the agent stop;
  - `triage` picks `direct`, with and without a policy;
  - the same 23 under `pkg/` leave `run status` at `claim`.
- **The fresh repository seen live.** With all three kinds at once (`<git-dir>/lcb`, `.lcb/scope.json` and the 23):
  - `run status` gives `claim`;
  - `hook-claude-pretool` allows a source `Write`;
  - `hook-claude-stop` lets the agent stop.

  Once all of them are gone, `run status` still gives `claim`.
- **Still changes.** `run status` stops with `working_tree_changed` for each of these:
  - a one-byte `.bashrc`;
  - a `.bashrc` symlink to an empty tracked file;
  - a hard-linked empty `.bashrc`;
  - an empty `notes.txt`;
  - an empty `.claude/settings.json.bak`;
  - an emptied tracked `.gitmodules`.

  A real untracked `.claude/settings.local.json` is `out_of_scope` for guard.
- **The docs sentence**, verbatim.

### P6.U8 On the host, the mount points of the paths lcb's profile denies are not changes

**Closes.** Human check 2's failure on P6.U7 (`1e28296`, 2026-12-05).

**Why.** Codex ran human check 2 for U6 and U7 with Claude Code 2.1.337 on Linux on the bundle of `1e28296` (evidence on the Codex host under `/var/tmp/lcb-p6-u7-live-*`). With the policy, and with a scope recorded beforehand, nothing stopped. In the repository with no policy at `HEAD`, a host `run status` during a sandboxed Bash command went from exit 0 `claim` to exit 4 `working_tree_changed`, and back once the command exited. The only added path was an empty untracked `.lcb-policy.json`: mode `0444`, one link, with `/dev/null` bound on it in the mount table. The profile denies that path whether or not it exists (`Edit(./.lcb-policy.json)`). A writing `triage` in the same window picked `stop_for_human` (`mixed_tidy_and_fix`). The journal's SHA never changed.

Claude Code's 2.1.337 bundle leaves such a file only at a denied path whose parent directory exists. Where the parent is missing too, it makes the topmost missing directory an empty directory instead, which git does not list. The profile also denies each exact path the policy names (P1.U3: `protected_paths` and `locked_tests`, a directory pattern by its directory). One that does not exist yet, such as a declared `deploy/`, leaves the same empty file in a repository that has a policy. That case was not seen live; human check 2 records it.

**Contract.**
- **The paths.** `sandbox.profile_denied_paths(root)` returns the work-tree paths the profile denies by exact path, relative to the top of the repository:
  - `.lcb-policy.json`;
  - each entry of `protected_paths` and `locked_tests` in the policy at `HEAD` that is not a glob (`sandbox.is_policy_glob`), normalized as the profile normalizes it. `dir/` and `dir/**` give `dir`; `**` gives nothing;
  - nothing for a glob entry: the profile denies a glob only by the tracked files it matches, which exist.

  With no policy at `HEAD`, or one lcb cannot read, the set is `.lcb-policy.json` alone. The policy at `HEAD` when lcb looks decides, not the one the profile was printed from.
- **The predicate.** An untracked path is also a host placeholder when both of these hold:
  - it is exactly one of those paths. Not below one (`migrations/002.sql`), not beside one (`deploy.txt`, `config/secret.json.bak`) and not in a subdirectory (`src/.lcb-policy.json`);
  - `lstat` gives a regular file of zero bytes with one link. The mode does not matter.

  It is U7's predicate (`git_ops.is_sandbox_placeholder` for an untracked path), so every reader U7 lists sees the tree without these files: the tree hash, `triage`'s two untracked lists and guard's untracked list, and through them `run`, `verify` and its receipts, guard in every mode with the hooks, `goldfish pack`, `worktree land-check`'s freshness check and `triage`'s lane.
- **Nothing else changes:**
  - **Only untracked paths count.** An emptied tracked file at a policy path is still a change.
  - **A glob match is still a change.** With `config/*.json` protected, an empty untracked `config/secret.json` counts.
  - **Anything else is still a change.** That covers a non-empty file, a symlink and a hard-linked empty file.
  - **A write there is still denied.** The file is left out as a change, not as a protected path: `hook-claude-pretool` still denies a `Write` to it.
  - **A real file there is still reported.** `guard` still reports a non-empty file at a policy path.
  - The profile `sandbox-profile` prints is unchanged.
- **What this costs.** An empty untracked file at one of those paths is invisible to lcb on the host, whoever made it. Inside the sandbox the profile denies writes to every one of them; a host process can make one, and it has no content.
- **Docs.** `scripts/lib/README.md` contains this sentence, verbatim: "The same holds for an empty untracked file at `.lcb-policy.json` or at a path the policy at `HEAD` protects or locks by exact path, which the profile denies; lcb reads it as absent."

**May touch.**
- `scripts/lib/sandbox.py`: the new `profile_denied_paths`, which may share code with `_policy_rules`.
- `scripts/lib/git_ops.py`: the predicate. `sandbox` imports `git_ops`, so the predicate may import `sandbox` inside the function.
- `scripts/lib/README.md`: the sentence.

**Acceptance.** `tests/acceptance/phase6/test_u8_profile_placeholders.py`. Every case runs lcb as a plain host process. The host view is made with `touch` and `chmod`, in mode `0444` (as observed) and `0644`, and only where the parent directory exists. The fixture's policy protects `migrations/**` (which exists), `config/secret.json`, `LICENSE`, `deploy/` and `vendor/**`, and locks `tests/test_app.py` (which exists) and `tests/test_later.py`. Each case pins the answer it expects.
- **No policy at `HEAD`: an empty `.lcb-policy.json` is not a change.**
  - `run status` gives `running` with next step `claim`, and `run resume --worker` claims;
  - `triage` picks `direct`, writes its scope and leaves the empty file with the same inode;
  - with a scope and a fresh receipt, `run status` gives `claim` and `guard --mode cli` and `--mode ci` exit 0 with no violations;
  - `hook-claude-stop` and `hook-zcode-stop` let the agent stop;
  - **the fresh repository seen live.** With `.lcb-policy.json`, `.lcb/scope.json`, `<git-dir>/lcb` and the 22 paths of Claude Code's list at once, `run status` gives `claim`, `hook-claude-pretool` allows a source `Write` and `hook-claude-stop` lets the agent stop. Once all of them are gone, `run status` still gives `claim`.
- **With the policy: an empty file at each of its five missing exact paths is not a change.**
  - `run status` gives `claim`;
  - with a recorded scope and a fresh receipt, `run status` gives `claim`, `guard --mode cli` and `--mode ci` exit 0 with no violations, and `scope show` reports no tampering;
  - `hook-claude-stop` and `hook-zcode-stop` let the agent stop;
  - `triage` picks `direct`;
  - `hook-claude-pretool` still denies a `Write` to `config/secret.json`.
- **Still changes.** `run status` stops with `working_tree_changed` for each of these:
  - with no policy, a one-byte `.lcb-policy.json`, a symlink to an empty tracked file, a hard-linked empty file, and an empty `src/.lcb-policy.json`;
  - with the policy, an empty `migrations/002.sql`, `deploy.txt`, `config/secret.json.bak` and `tests/test_other.py`;
  - with `config/*.json` as the only protected path, an empty `config/secret.json`;
  - an empty `LICENSE` after a later commit drops it from the policy;
  - an emptied tracked `tests/test_app.py`.

  A real `config/secret.json` is still a violation for `guard --mode cli`.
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

**P6.U7 evidence.** Live: see U7's *Why*. Claude Code's list was read from its 2.1.337 bundle: one function lists the dotfiles, `.vscode` and `.idea`, and two more list the `.claude/` entries. The 22 that did not exist in Codex's fixture are exactly the 22 the host saw. On a scratch clone of `phase6-u6-draft` at `da618e7`:
- **The change.** About 55 lines in `git_ops.py`, `triage.py`, `guard.py` and the README, plus the replacements below. The predicate is one `lstat` and a name check. `compute_tree_hash`, `triage` and guard call it where they call `is_sandbox_placeholder` today. `_read_record`, `write_scope` and `clear_scope_record` test `<git-dir>/lcb` with the same `lstat` check.
- **The acceptance file.** All 32 U7 tests pass with the change. On the unchanged code 20 of the 32 fail; the 12 that pass guard the unchanged behaviour.
- **The rest of the suite.** With the change and without the replacements, exactly three existing tests fail, all of them pinning an empty file as something else: the phase 4 frozen case below and the two unit tests named in *May touch*. With the replacements, the whole suite passes in a standalone clone (`-n auto tests`, 1614 tests, 0 skips). Ruff and `validate --strict` are clean.
- In a linked worktree four more tests fail, with or without the change, because lcb refuses a worktree it did not create (`foreign_git_dir`). That is why the clone is standalone.

**P6.U8 evidence.** Live: see U8's *Why*. In the 2.1.337 bundle, the code that places a deny path's mount point binds `/dev/null` on an empty file when the path's parent exists, and an empty directory on its topmost missing ancestor when it does not. On a scratch clone of `phase6-u7-draft` at `7d8a145`:
- **The change.** 26 lines in `sandbox.py`, `git_ops.py` and the README. `profile_denied_paths` reads the policy at `HEAD` with `read_policy_at` and keeps its literal entries. The predicate checks the new set after U7's list fails, so it reads the policy only for an empty single-link untracked file.
- **The acceptance file.** All 27 U8 tests pass with the change. On the unchanged code 14 of the 27 fail; the 13 that pass guard the unchanged behaviour.
- **The rest of the suite.** No existing test changes and none is replaced. The whole suite passes in a standalone clone (`-n auto tests`, 1641 tests, 0 skips). Ruff and `validate --strict` are clean.

## Frozen tests phase 6 replaces

The human applies these replacements in the freeze commit. Each changes only the named test:

- `tests/acceptance/phase1/test_u3_sandbox_profile.py::test_only_state_commands_leave_the_sandbox`: the expected list is `triage *`, `scope *`, `run start *`, `run resume *`.
- `tests/acceptance/phase3/test_u2_durable_run.py::test_run_stays_sandboxed_and_the_profile_is_unchanged`: renamed `test_run_start_and_resume_leave_the_sandbox_and_the_journal_is_denied`. It asserts the two `run` entries, that no other `run` entry is excluded, the journal deny rule and that `refs/worktree/lcb-runs` exists.
- `tests/acceptance/phase3/test_u4_findings.py::test_review_stays_sandboxed_and_the_profile_is_unchanged`: `review` still never leaves the sandbox; the excluded commands are the four above.
- `tests/acceptance/phase5/test_u1_project.py`, the test that reads `refs/lcb/project-base`: it reads `refs/worktree/lcb-project/base`.
- P6.U6: `tests/acceptance/phase4/test_u1_scope_placeholders.py::test_an_unreadable_scope_file_without_a_record_stops_and_never_blocks`. The `empty_file` case becomes `newline`, a one-byte `"\n"` file, which still stops. `fifo` and `not_json` are unchanged. The replaced file is `docs/drafts/acceptance/phase4/test_u1_scope_placeholders.py`. This also makes P4.U1's sentence "An empty or malformed regular file is still `{}`" read, after P6.U6, as "a malformed regular file, or an empty one under a record". P6.U6 records the change here; the phase 4 spec stays as frozen.
- P6.U7: `tests/acceptance/phase4/test_u1_scope_placeholders.py::test_anything_else_at_the_record_is_still_tampering`. The `regular_file` case (an empty file made with `touch`) becomes `newline`, a one-byte `"\n"` file, which is still tampering. `dev_zero` and `empty_directory` are unchanged. The replaced file is `docs/drafts/acceptance/phase4/test_u1_scope_placeholders.py`, which also keeps U6's `newline` case.

## Deliberately not in phase 6

- **Protecting the receipt.** It needs a manual `verify`'s result written by something the sandbox cannot reach, while that `verify` must stay under the profile.
- **Other harnesses.** Without a sandbox profile there is nothing to deny.
- **`project accept --receipt`.** `project accept` stays sandboxed, so its argument file gets no new checks (it does get the reftable refusal).
- **Codex work after `0be12d3`.**
- **A scope written while a placeholder exists.** A host `triage` that runs while a sandboxed command runs replaces the empty file with a real scope. Whether Claude Code's cleanup then removes that file, or leaves it because it is no longer its own, is not known. With a record, a removed scope file stops the run as tampering (fail closed). Without a record, the scope would be lifted silently. P6.U6 changes neither case; the live check below records which one happens.
- **The two working-tree readers that leave out no placeholder.** `worktree land-check`'s dirty count and `ground`'s untracked list count the sandbox-side placeholder today and the host-side one after P6.U7. `land-check` then fails closed with `dirty_worktree` if it runs while a sandboxed command runs in that worktree.
- **Creating `<git-dir>/lcb` ahead of time.** A host command could make the directory before the first sandboxed command, so no mount point appears there. P6.U7 reads the mount point instead, because the directory's existence also decides whether a scope is recorded.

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
2. **P6.U6, P6.U7 and P6.U8 in a live sandbox.** Same setup, in a fresh repository with no scope, once with a policy at `HEAD` and once without one. `<git-dir>/lcb` does not exist yet, and nothing in `.git/info/exclude` names Claude Code's protected paths (the control repositories in U7's *Why* had both, which hid the failure). The policy also protects two paths that do not exist: `deploy/`, whose parent exists, and `vendor/lib/x.py`, whose parent `vendor/` does not. While a sandboxed Bash command runs (it waits on a FIFO the host writes to):
   - the host sees an empty `.lcb/scope.json`, an empty `<git-dir>/lcb` and untracked empty files at the protected paths that do not exist; without the policy also an empty `.lcb-policy.json`; with it an empty `deploy` and an empty directory `vendor/`. Record which ones;
   - a host `run status` gives the same step as before the command, with and without the policy;
   - Claude Code's own hooks (`hook-claude-pretool` on a `Write`, `hook-claude-stop`) decide as they do without those files;
   - with a recorded scope from a writing `triage` before the command, the same window changes nothing: `run status` gives the same step, and `scope show` reports no tampering;
   - a host `triage`, once with the policy and once without it:
     - with the policy, during the window it exits 3 `scope_record_placeholder` and writes nothing. After the command exits, the same `triage` records a scope;
     - without the policy, it writes its scope during the window and picks the lane it picks without the command. After the command exits, record whether `.lcb/scope.json` still exists, its lane, and what `run status` says (*Deliberately not in phase 6*).

## Decisions (owner, 2026-12-04)

1. **The base ref's new name.** `refs/worktree/lcb-project/base`, in its own denied directory next to the journal's. One deny rule for all of `refs/worktree/**` was rejected: it would also take the user's own per-worktree refs away from the sandbox.
2. **Phase 5 projects.** `refs/lcb/project-base` is refused with `legacy_project_base`, naming the two host commands. lcb does not move it itself, because it would adopt a value the sandbox could write.
3. **U4 stays in phase 6.** The password leak it closes is reachable only through a rewritten journal.
4. **P6.U5 is added after the phase 6 merge** (owner, 2026-12-05). It is a product fix: the wait budget bounds only the wait for OpenCode. It is not a larger budget in the frozen phase 5 test, which would slow every run and still depend on load.
5. **P6.U6: any empty regular file, not only mode `0444`** (owner, 2026-12-05). With no record, a zero-byte regular `.lcb/scope.json` is no scope whatever its mode, so a later Claude Code that creates the mount point with another mode does not bring the false stops back. Requiring `0444` was rejected; it would also have left the phase 4 frozen test as it is. Documenting the transient stop without a code change was rejected, because the Stop hook and PreToolUse hooks fail in the same window.
6. **P6.U7: the working-tree placeholders by a named list** (owner, 2026-12-05). An untracked empty single-link file counts as a placeholder only when its name is on Claude Code's list. Leaving out any empty `0444` untracked file was rejected: an agent could hide an empty file such as an `__init__.py` with `touch` and `chmod`. Writing the list into `.git/info/exclude` was rejected: lcb would be writing git configuration, and the list would still follow Claude Code's versions.
7. **P6.U7: `<git-dir>/lcb` by the same rule as U6** (owner, 2026-12-05). An empty single-link file there is no record. Creating the directory ahead of time was rejected (*Deliberately not in phase 6*).
8. **P6.U8: every exact path the profile denies** (owner, 2026-12-05). `.lcb-policy.json` and the policy's literal protected and locked paths, read from the policy at `HEAD`. lcb wrote that list itself, so it does not follow Claude Code's versions. Covering only `.lcb-policy.json`, the one path seen live, was rejected: a declared protected path that does not exist yet would bring the same false stop to a repository with a policy. Calling a profile with no committed policy unsupported was rejected too: `sandbox-profile` refuses to print one (`missing_policy`), but the setup arises whenever the policy is removed later, and `triage` and `run` still work there.
