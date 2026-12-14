# Phase 3: a recorded baseline, a durable run and an independently checked review

**Goal.** lcb gets the first half of the roadmap in `docs/autonomy-roadmap.ru.md` ("План реализации в порядке зависимостей", rows A to D). Stage A pins a benchmark and a recorded baseline. Stage B gives a run that survives a crash and integrates each verified wave exactly once. Stage C maps a committed snapshot for review. Stage D turns a reviewer's proposals into findings that lcb checks itself, on an isolated copy of that snapshot. After D the roadmap expects a first release for review. Phase 3 delivers the mechanisms that release needs, not the release.

**Exit criterion.**
- All files in `tests/acceptance/phase3/` pass, every Phase 3 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 2 acceptance keeps passing.
- U4's acceptance file has been run once with **zero skips** on a host where `bwrap --unshare-all` works: the developer's Linux host, or a CI job that has unprivileged user namespaces. The U4 commit body records that run's collected, passed and skipped counts and the host. CI installs bubblewrap and runs those cases where the runner allows it (U4, *CI*), but a green CI that skipped them does not by itself meet this criterion.
- A human has done the checks under "Human checks for the exit".

**Source.**
- The roadmap's rows A to D, their acceptance column, and the paragraph on run statuses that follows the table.
- The owner's Stage A files (U1).
- A reference implementation by another agent (Codex) on local branches built on `7a58142`, which predates phase 2:
  - B: `8e3964b`, `0352532`, `5da57b0` (`lcb/stage-b-run`);
  - C: `552395e` (`lcb/stage-c-review`);
  - D: `804eb38` (`lcb/stage-d-findings`).

  Its later commits (`7b626fc` onward: stages E to H) belong to phase 4 and are not ported here.

## Shared contracts

### Porting the reference commits

Units U2 to U4 port named Codex commits. The implementer works like this:
- Cherry-pick them onto the phase branch with `git cherry-pick -n`, in the order listed, so that the unit still lands as one `feat(p3.uN): ...` commit. The commit body names the ported commits.
- Resolve every conflict toward phase 2's behaviour (next section).
- Change the ported code where this spec's contract differs from it. Each unit lists those places under "Port must change".
- Codex's own tests come along: `tests/unit/test_run.py`, `tests/scenarios/test_review_start.py`, `tests/scenarios/test_review_check.py` and the schema inventory line in `tests/unit/test_git_ops.py`. They may change only where this contract differs from Codex. List each change in the commit body.

A unit is done when its frozen acceptance file passes and the Stop hook is clean, not when the cherry-pick applies. Codex's `README.md` sections come along too. They must not contradict this spec.

### Reconciling with phase 2

A dry-run merge of `804eb38` with `main` conflicts only in `scripts/lib/git_ops.py`, and of the three files only `git_ops.py` changes at all within B to D. The three queue files that `552395e` adds (`tests/scenarios/phase_a/queue/*.py`) are byte-identical to the ones U1 lands. Merging Codex's later tip also conflicts in `scripts/lib/sandbox.py` and `adapters/claude/README.md`, but those hunks come from `c8d12ab` (phase 4). Phase 3 settles all three files as follows.

- **`scripts/lib/git_ops.py`, `run_git`.**
  - Phase 2 (P2.U3) added `stdin: str | None = None` as the fifth parameter. Codex added keyword-only `input_text` and `binary_output`.
  - The merged signature is `run_git(repo, args, env=None, check=False, stdin=None, *, binary_output=False)`. Ported call sites that pass `input_text=` pass `stdin=` instead.
  - With `binary_output`, `stdin` is encoded to UTF-8 before it is written, stdout and stderr stay bytes, and `git_error` details decode stderr with `errors="replace"`.
  - Everything phase 2 put into `run_git` stays as it is, in the same order:
    - `check_commondir`, which also runs `check_shallow`;
    - `GIT_GRAFT_ENV` set last, over `env` and the caller's environment;
    - `GIT_ENV_UNSET` (`GIT_SHALLOW_FILE`) removed;
    - `GIT_NO_LAZY_FETCH=1`, forced over the caller's value; and, before all of these, the caller's `GIT_*` variables are dropped except `git_ops.GIT_ENV_ALLOW` (P13.U6; `GIT_INDEX_FILE` passes only in `guard --mode pre-commit`).
  - Git's automatic merge of the `subprocess.run` call leaves two `input=` keywords, which is a `SyntaxError`. Keep exactly one.
- **`scripts/lib/sandbox.py`.** Codex's B to D commits do not touch it. Phase 3 changes nothing in it (see U2, "Sandbox"). Phase 2's version stays exactly as it is: glob expansion and `warnings` (P2.U1), the creation of `.lcb/` (P2.U4), and the placeholder rules it relies on (P2.U3). Codex's `c8d12ab` re-implements P2.U1 differently. Phase 4 must take phase 2's version there.
- **`adapters/claude/README.md`.** Codex's B to D commits do not touch it. Phase 2's text stays as it is. U2 adds one sentence (see U2).

### What lcb reads from git

The new commands inherit every rule phases 0 to 2 set for lcb's own git calls, and the acceptance tests check this:
- `scripts/lcb.py` sets `GIT_NO_REPLACE_OBJECTS=1` for every command, and `run_git` and `approval.py` set it on every git process they start, so a replace ref changes neither a run's checkpoint nor a reviewed snapshot, whoever calls `run_git`.
- `GIT_GRAFT_FILE=/dev/null` applies, so a planted `info/grafts` cannot make a foreign commit look like a wave's direct child.
- `run`, `review` and `goldfish pack --ref` refuse a `shallow` file with exit 3 `unexpected_shallow`, as every mode except `guard --mode ci` does (P2.U2). Review is not exempt, although a repository to review often arrives as a shallow clone. `review start`, `review check`, `review replay` and `goldfish pack --ref` all refuse it, and nothing is written. The clone must be unshallowed first (`git fetch --unshallow`). A map built on a truncated history would report wrong `history_touches`.
- The `unexpected_commondir` and `foreign_git_dir` refusals apply as well.

The commands that `review check` and `review replay` run inside their namespace get a fixed environment. It contains none of these variables.

### Crash hook

`LCB_CRASH_AT=<point>` in lcb's environment makes the lcb process kill itself with `SIGKILL` when it reaches that point, but only when `LCB_TEST_HOOKS=1` is also set. Without `LCB_TEST_HOOKS=1` (unset, or any other value) lcb ignores `LCB_CRASH_AT` entirely, so a stray variable in a user's shell never kills a real run. The hook is how the acceptance tests crash lcb from outside, each command in its own process. There are three points:
- `run-before-publish`: `run start` or `run resume` has decided to publish a checkpoint and has not yet run the `update-ref` transaction;
- `run-after-publish`: the transaction succeeded, nothing has been printed;
- `verify-before-receipt`: `verify`'s command has finished and the receipt is not yet written.

Any other value, or a point the command never reaches, changes nothing. lcb removes both `LCB_CRASH_AT` and `LCB_TEST_HOOKS` from the environment of every command it runs (`verify`, `guard --mode ci --run-verify`, and `review check`'s reviewer and probes), so a command under test never inherits them. The hook only lets a caller do earlier what it could always do (kill lcb); it grants nothing. Internal function names are not part of the contract: Codex's own unit test, which patches `lib.run._save` in-process, is ported as a unit test and may change with the code.

### Exit codes

The existing meanings stay:
- `0`: success;
- `2`: a usage or input error, with nothing written;
- `3`: a refusal, a lost race, or a partial review result;
- `4`: a stop that needs a human or more budget.

Each unit lists its codes.

### Schemas

There are two new public formats, each with `$id` `https://lcb.local/schemas/<file>`:
- `schemas/run.schema.json`: the checkpoint, `state.json`;
- `schemas/review_finding.schema.json`: one finding.

The exact-set inventory in `tests/unit/test_git_ops.py::test_scripts_stdlib_only_and_manifest_schemas` gains both names. `scripts/**` stays stdlib-only.

## Units

### P3.U1 Stage A: two benchmark tasks, an external judge and a recorded baseline

**Closes.** Roadmap row A: "Зафиксировать эталон".

**Contract.** The owner's untracked files land as they are:
- `docs/autonomy-roadmap.ru.md`, the roadmap this spec cites (rows A to D and the paragraph on run statuses). It lands in Russian, as written;
- `tests/scenarios/README.md`;
- `tests/scenarios/phase_a/` (`review.md`, `greenfield.md`, `oracle.py`, `queue/api.py`, `queue/delivery.py`, `queue/worker.py`);
- `tests/scenarios/run_phase_a.py`;
- `tests/scenarios/test_phase_a.py`;
- `tests/scenarios/results/phase_a_baseline.jsonl`.

They are changed only where `ruff check scripts tests`, `validate --strict`, the stdlib rule for `scripts/**` or the Stop hook require it. Each such change is listed in the commit body. (On `main` at `713032d` none was needed: ruff passes, and `test_phase_a.py` passes in the Stop hook's discovery.) The observable behaviour this unit pins:
- **Two tasks, one judge outside the workspace.**
  - `review`: a three-file queue service. The judge replays it from its own copy (`tests/scenarios/phase_a/queue`). `reads` yields `[1, 2]` (a defect). `stars` yields `[1, 1]` (guarded).
  - `greenfield`: an empty repository in which a `records.py` CLI must be built. The judge runs the exported artifact in fresh processes.
  - Neither brief contains the judge's answers.
  - The judge credits a correct `guarded` verdict and fails a false alarm on the guarded handler, a citation from the wrong handler, a dirty checkout and an unparsable report.
  - For the CLI it fails a duplicate overwrite, a non-atomic import and an output-only stub. When `records.py` is missing, the six dependent checks are `null`, not `false`.
- **The `sensors` arm runs offline.**
  - `python3 tests/scenarios/run_phase_a.py --arm sensors` exits 0 and prints one JSON row per task (`review`, then `greenfield`). It writes only in temporary directories.
  - Each row has `suite: "phase_a_v1"`, `execution: "completed"` and `passed: false`, plus the SHA-256 of the brief and of `oracle.py`.
  - The review probes show `ground` exit 0 with 4 grounded symbols, and `goldfish pack` exit 2 `missing_scope`.
  - The greenfield probes show `triage --dry-run` exit 4 with `missing_oracle`, then `direct` with exit 0 once an oracle is named, then a `verify` that fails because no test ran.
  - The review fixture commit is deterministic and equals the one in the recorded baseline.
- **A missing model host is not a failed submission.** With no `agy` on `PATH`, a model arm records `execution: "unavailable"`, `passed: null` and `checks: null`. Nothing is paid for.
- **The historical baseline is a fixed record.** `phase_a_baseline.jsonl` keeps the facts recorded on `7a58142`, and the acceptance test pins them:
  - exactly six rows, one per task and arm (`sensors`, `baseline`, `cli`), all with `lcb_revision` `7a58142d8a27…`;
  - the brief and judge digests recorded then (`1ac2dc4d…` review, `d286e566…` greenfield, `6ba489da…` `oracle.py`). U1 lands those exact briefs and judge;
  - on `review`, both model arms `completed` with `passed: true`. On `greenfield`, both model arms hit `timeout` with `passed: false` and no entry point. Both `sensors` rows are `completed` with `passed: false`;
  - every model row has the same requested and actual model (`gemini-4-neon-high`), the same host version (`1.5.23`), `budget_seconds: 180` and `attempts: 1`.
  - A `passed: true` row has only passing checks.
- **New runs never overwrite it.** Any paired run made in phase 3 or later is stored in its own file, `tests/scenarios/results/phase_a_<YYYY-MM-DD>_<model>.jsonl`, next to the historical one. The README's reproduction commands say so.
- **The suite is frozen history.** `phase_a_v1` names exactly the briefs and judge recorded on `7a58142`. A changed brief or `oracle.py` is a new suite: a new `suite` value (`phase_a_v2`, and so on) that the runner prints, recorded in its own results file. It is never an edit of `phase_a_v1` or of the historical record. In every `tests/scenarios/results/phase_a_*` file, a `phase_a_v1` row carries the historical brief and judge digests, and every such file other than `phase_a_baseline.jsonl` is named `phase_a_<YYYY-MM-DD>_<model>.jsonl`.
- The paid paired model runs (`--arm baseline` and `--arm cli`) are human checks, not tests.

**May touch.** The files listed above (`docs/autonomy-roadmap.ru.md` included), `tests/scenarios/run_eval.py` (only if the runner needs it), `tests/unit/`.

**Acceptance.** `tests/acceptance/phase3/test_u1_phase_a_baseline.py`.

### P3.U2 `run start/status/resume` keep a crash-safe record of verified waves

**Closes.** Roadmap row B: "Долговечный запуск".

**Ports.** `8e3964b`, `0352532`, `5da57b0`.

**Contract.**

- **Commands.**
  - `lcb run start --plan PATH [--id ID]`
  - `lcb run status [--id ID]`
  - `lcb run resume [--id ID] [--worker NAME] [--token TOKEN]`

  `ID` defaults to `default` and must match `[A-Za-z0-9][A-Za-z0-9_-]{0,63}`; otherwise exit 2 `invalid_run_id`. An empty `--worker` is exit 2 `invalid_worker`.
- **Plan.** A JSON object with the keys `goal` (a non-empty string), `mode` (`build` or `review`), `tasks` and, optionally, `budget`. Anything else is exit 2 `invalid_run_plan`, and no ref is created (`run status` then gives exit 2 `run_not_found`).
  - `tasks` is a non-empty list of `{id, depends_on?, verify}`. Task ids are unique and match the run-id pattern. `depends_on` lists known ids, has no duplicates and forms no cycle. `verify` is a non-empty argv of strings without NUL, and its first element is non-empty.
  - `budget` is a non-negative integer that counts claims. It defaults to the number of tasks.
- **Start.**
  - An existing id is refused with exit 3 `run_exists`.
  - `HEAD` must be a local branch; otherwise exit 3 `run_requires_branch`. The branch may be unborn in `build` mode.
  - `review` mode needs a commit; otherwise exit 3 `missing_snapshot`.
  - Every task's `verify` must be allowed by the policy at `HEAD`, by the same prefix rule as `verify`. Otherwise exit 3 `verify_command_not_allowed`, and nothing is published.
- **State and atomicity.**
  - The checkpoint is a commit at `refs/worktree/lcb-runs/<id>`. That ref is per worktree, so the same id in another worktree is a different run.
  - The commit's tree holds only `state.json`, which validates against `run.schema.json`. Its first parent is `integrated_sha` (when it is not null). Its next parent is the previous checkpoint.
  - Each publication is one `git update-ref --stdin` transaction. It verifies that the branch still points at the `HEAD` lcb observed and that the ref still holds the checkpoint lcb read. If either changed, nothing is published and the command exits 3 `run_changed` (a lost race; the caller may retry).
  - `run status` never writes.
  - `run resume` writes only on `started`, `claimed` or `integrated`, or when the stop reason changes.
- **Crashes.** Killed at `run-before-publish` or `run-after-publish` (*Crash hook*), the run shows the whole old state or the whole new one, never a mix. A killed `verify` (`verify-before-receipt`) leaves no receipt, so the next step is `verify` again. A worker killed after staging or after committing loses nothing. In each case the restarted run names exactly one next step, and after recovery there is one completed task and one integrated commit per wave. A redelivered token changes nothing.
- **Output.** Every `run` command prints:
  - `ok`: false only for a stop;
  - `status`: one of the roadmap's run statuses (see *Statuses* below);
  - `reason`;
  - `event`: `started`, `claimed`, `integrated`, `already_integrated` or `unchanged`;
  - `next`;
  - `run`: the state;
  - `stale_evidence`: completed tasks whose recorded commit or tree is not the current `HEAD` and tree;
  - `journal_ref`;
  - `integration_revision`: `<journal_ref>^1`, or null while nothing is integrated.

  The exit code is 4 when `next.action` is `stop`, and 0 otherwise.
- **Statuses.** The set is the roadmap's: `running`, `waiting_for_input`, `partial`, `failed` and `accepted`. The status is derived from `next` and the state each time a command prints. It is not stored: `state.json` and `run.schema.json` have no status field.
  - `running`: `next.action` is `claim`, `commit`, `verify`, `integrate` or `wait`.
  - `waiting_for_input`: a stop for any reason except `budget_exhausted`. The run waits until someone changes what `reason` names: a human decision or signature (`stop_for_human`, `guard_blocked`, `policy_changed`, `missing_scope`), or the checkout (`branch_changed`, `head_diverged`, `working_tree_changed`, `index_changed`, `index_unreadable`). The next `resume` then continues from the same checkpoint.
  - `partial`: a stop for `budget_exhausted` after at least one task was integrated. The run ends with work left, and `completed` holds the evidence it has.
  - `failed`: a stop for `budget_exhausted` with no task integrated, so the run ends without evidence (for example `budget: 0`). Phase 3 has no retry counter; this is the only way a run fails.
  - `accepted`: `next.action` is `done`. This holds only while the run's acceptance conditions hold: every planned task is in `completed` with a passing receipt that matched its wave when it was integrated, and every stop check above still passes (the same branch, `HEAD` at the integrated tip, an unchanged tree, index and policy, no blocking scope). If any of them stops holding later, the same run reports `waiting_for_input` with that reason instead. In phase 3 `accepted` is the run's own bookkeeping, not phase 4's `project accept` (see Known limits).
- **Exactly one next step.** `next` is one of the following:
  - `{"action": "claim", "task"}`: the first task in plan order whose dependencies are complete.
  - `{"action": "commit", "task", "trailer": "LCB-Wave: <token>"}`, in build mode while `HEAD` is still the integrated tip.
  - `{"action": "verify", "task", "argv"}`: no matching receipt yet.
  - `{"action": "integrate", "task", "commit", "tree_hash", "receipt_sha256", "verification"}`.
  - `{"action": "wait", "worker", "task"}`: shown to another worker while a claim is open.
  - `{"action": "done"}`.
  - `{"action": "stop", "reason"[, "violations"]}`.
- **Claims.**
  - Only `resume --worker W` takes a claim, and only when the next step is `claim`. It mints a 32-hex `token`, records `prior_receipt` (the SHA-256 of the receipt present at that moment, or null) and spends one unit of budget.
  - Of any number of concurrent callers, exactly one sees `claimed`. The others see `wait` or exit 3 `run_changed`.
- **What counts as the wave.**
  - In build mode, `HEAD` must be a single commit whose only parent is the integrated tip (no parent for an unborn run) and whose `LCB-Wave` trailer is the claim's token. Anything else stops with `head_diverged`.
  - Another branch stops with `branch_changed`, and the claim stays.
  - In review mode, no commit is made.
- **What counts as verified.** `.lcb/verify_receipt.json` must satisfy all of the following. Otherwise the next step is `verify` again.
  - Its digest differs from `prior_receipt`.
  - `head_sha` is `HEAD`.
  - `tree_hash` and `pre_tree_hash` both equal the live tree hash, and `tree_mutated` is false.
  - `cwd` is the repository root.
  - `passed` is true and `exit_code` is 0.
  - `cmd` equals the task's `verify`.
- **Stops.**
  - A working tree that differs from `HEAD`'s tree (`.lcb/` aside): `working_tree_changed`.
  - A differing index: `index_changed`, or `index_unreadable`.
  - A policy at `HEAD` whose digest differs from the one recorded: `policy_changed`.
  - An active scope whose lane is `stop_for_human`: `stop_for_human`.
  - No scope while `LCB_REQUIRE_SCOPE=1`: `missing_scope`.
  - An active scope whose `guard --mode cli` evaluation fails before integration: `guard_blocked`, with the guard's `violations`.
  - No budget left with tasks remaining: `budget_exhausted`, status `partial`, or `failed` when no task has been integrated.
- **Integration.**
  - Any `resume` whose next step is `integrate` records `completed[task] = {commit, tree_hash, receipt_sha256, verification: {cmd, passed, tests_executed, finished_at}, worker, token}`, moves `integrated_sha` to `HEAD`, clears the claim and reports `integrated`.
  - `resume --token T` for a completed wave reports `already_integrated` and changes nothing. For a token that is neither the open claim nor a completed wave, it exits 3 `unknown_claim`.
  - `run status` describes the next step and performs none.
- **Phase 0 to 2 rules hold** (*What lcb reads from git*):
  - a planted graft does not make a foreign commit the wave's parent;
  - a replace ref does not change the checkpoint;
  - a `shallow` file gives exit 3 `unexpected_shallow`;
  - an unstorable path in the tree hash gives exit 3 `unstorable_path`.
- **Sandbox.** `run` stays sandboxed like `verify` and `guard`, and `sandbox-profile` is unchanged:
  - `excludedCommands` is still exactly `triage *` and `scope *`;
  - no deny rule names `refs/worktree/lcb-runs`.

  The journal lives in the git dir, which the Linux sandbox leaves writable (phase 2's live check). A sandboxed agent can rewrite it with git plumbing. The journal is therefore bookkeeping, as trustworthy as the receipt it records, and not an acceptance; CI remains the check that counts. Protecting it is not part of phase 3; it is planned for phase 4, next to `project accept`. Excluding `run` and denying its ref would change P1.U3's frozen test, which pins `excludedCommands` to exactly two entries. `adapters/claude/README.md` says that `run` stays sandboxed and that its checkpoint is not protected from the agent in this version.

**Port must change.**
- `run_git` as described in *Reconciling with phase 2*: the ported calls use `stdin=`, not `input_text=`.
- The crash hook: the two `run-*` points around the checkpoint's `update-ref`, the `verify-before-receipt` point in `verify`, the `LCB_TEST_HOOKS=1` gate without which `LCB_CRASH_AT` is ignored, and the removal of both variables from the environment of the commands lcb runs. Codex has none of these.
- **Statuses.** Codex prints `running`, `blocked` (any stop but `budget_exhausted`), `partial` (`budget_exhausted`) and `completed` (`done`). The port prints the roadmap's set as in *Statuses*: `blocked` becomes `waiting_for_input`; `budget_exhausted` is `partial` only when a task has been integrated and `failed` otherwise; `completed` becomes `accepted`. `tests/unit/test_run.py`'s `completed` assertions change to `accepted`, and the README's `run` section names the five statuses.
- Evidence from a scratch port. U1's files were committed on `713032d`, then all five B to D commits were cherry-picked with only the `run_git` change. On that tree the whole suite passed (1152 tests, phases 0 to 2 acceptance included). Adding the U2 to U4 "port must change" items to the same tree made all of this phase's acceptance tests pass, U1's excepted, because U1 runs from the real checkout. That trial predates the status mapping and the `LCB_TEST_HOOKS` gate; the tests that pin those two fail on Codex's tree, as listed. The graft and shallow cases pass only because of phase 2's `run_git`; they fail on Codex's own tree.

**May touch.** `scripts/lcb.py`, new `scripts/lib/run.py`, `scripts/lib/git_ops.py`, `scripts/lib/guard.py` (only the `verify` crash point and the environment of `verify`'s command), `scripts/lib/ci_guard.py` (only that environment), new `schemas/run.schema.json`, `README.md`, `scripts/lib/README.md`, `adapters/claude/README.md`, `tests/unit/` (new `test_run.py`, and `test_git_ops.py`'s schema inventory).

**Acceptance.** `tests/acceptance/phase3/test_u2_durable_run.py`.

### P3.U3 `review start --ref` maps one committed snapshot

**Closes.** Roadmap row C: "Обследование репозитория".

**Ports.** `552395e`. Its copies of `tests/scenarios/phase_a/queue/*.py` match the files U1 lands byte for byte, so that add/add conflict resolves to either side.

**Contract.**
- `lcb review start --ref REF [--budget N]` resolves `REF^{commit}` once. It reads only that commit's tree (`ls-tree`, `cat-file`) and its first-parent history (the last 64 commits). It prints one JSON map on stdout and writes nothing.
  - An unknown ref gives exit 2 `invalid_review_ref`.
  - A negative budget gives exit 2 `invalid_review_budget`.
  - A path that does not decode losslessly gives exit 2 `invalid_review_path`.
- **Map.** `{ok, schema_version: "1.0", sha, status, budget, inspected, remaining, packages, areas, edges}`.
  - `status` is `inventoried`, or `partial` when the budget deferred files.
  - `remaining` lists the deferred paths.
- **Areas.** There is one area per tracked path, budget or not: `{path, blob, package, status, reason, history_touches, roles, evidence, consumers, priority}`.
  - `status` is one of:
    - `mapped`;
    - `limited`, with `reason` `imports_only` for JS/TS;
    - `boundary`, with `reason` `symlink`, `submodule`, `no_source_analyzer`, `source_size_limit` (over 1 MiB), `unparseable_python` or `uncertain_source_encoding`;
    - `deferred`, with `reason` `budget_exhausted`.
  - `roles` includes `test`, `manifest` or `storage` where they apply.
  - `evidence` items are `{kind, owner, line, detail[, direction, parameter]}`. Their kinds are `definition`, `entrypoint`, `external_consumers_unknown`, `unresolved_import`, `registry`, `dynamic_dispatch`, `queue`, `storage_candidate`, `flag_candidate`, `module_initialization` and `generator`.
  - `consumers` lists the files with an edge into this one.
  - `priority` measures impact and linkage only: `3 × (number of the signals entrypoint, queue, dynamic_dispatch, registry, storage_candidate present)`, plus the number of distinct neighbouring files, plus 1 for uncertainty (a non-`mapped` status, `unresolved_import`, `dynamic_dispatch` or `external_consumers_unknown`). Churn is not part of it.
  - Areas are sorted by descending `priority`, then by descending `history_touches` (churn breaks ties only), then by path. A cold handler that sits on the route therefore ranks above a hot file with no signals.
- **Edges.** `{kind, source, target, path, line, ...}` with the kinds `imports`, `calls`, `dispatches` (with `selector`), `registers` (with `key`) and `queue_handoff_candidate` (with `caller`, `argument`, `producer_call_line`). They are sorted by `(path, line, kind, target)`.
- **Budget: the critical chain is read first.** Every area's `priority` comes from a static pass over the whole snapshot, whatever the budget. `--budget N` then reports full evidence for the first N analysable areas (Python and JS/TS within the size limit) in the order above, which is impact and linkage first and churn only as a tie-breaker. `inspected` is that number. The other analysable areas are `deferred` (`reason: budget_exhausted`, no `evidence`), stay in `areas`, and are listed in `remaining`. Edges whose `path` is a deferred file are left out. With the Stage A queue and a frequently edited `notes.py` with no signals, `--budget 3` reads `api.py`, `delivery.py` and `worker.py` and defers `notes.py`.
- **The map follows the source.** Handing delivery a different queue removes the `queue_handoff_candidate` edge, and renaming a registry key changes the `registers` edge's `key`. The map of the earlier SHA keeps the old edges.
- **Reproducible and read-only.**
  - Two runs on one SHA print the same bytes, whatever `HEAD`, the index or the work tree hold.
  - The work tree (untracked and ignored files included) and the index stay byte for byte as they were.
  - Python writes no bytecode, even when the `lcb.py` that runs lives inside the reviewed repository.
  - The phase 0 to 2 rules in *What lcb reads from git* hold: a replace ref does not change the map, and a `shallow` file is refused with exit 3.
- No new schema: the map is printed output, not stored state.

**Port must change.**
- **Budget order (deliberately differs from `552395e`).** Codex opens files most-touched first and adds `min(history, 5)` to `priority`. With a scarce budget it therefore reads a churny file and leaves the whole API → queue → worker chain in `remaining`. The port computes priority from a full static pass, drops churn from `priority`, uses it only as a tie-breaker, and spends the budget in that order (see *Budget*). `tests/scenarios/test_review_start.py::test_limits_history_order_and_unobserved_boundaries` changes accordingly, and the commit body lists the change.
- Nothing else beyond *Reconciling with phase 2*. The shallow case fails on Codex's own tree and passes once phase 2's `run_git` is in place.

**May touch.** `scripts/lcb.py`, new `scripts/lib/review.py`, `scripts/lib/triage.py` (only to let `_resolve_ts_relative` work without a work tree), `README.md`, `scripts/lib/README.md`, new `tests/scenarios/test_review_start.py`, `tests/unit/`.

**Acceptance.** `tests/acceptance/phase3/test_u3_review_map.py`.

### P3.U4 Findings are checked independently on an isolated copy of the snapshot

**Closes.** Roadmap row D: "Замечания и независимая проверка".

**Ports.** `804eb38`.

**Contract.**
- **`goldfish pack --ref REF`** prints exactly what `review start --ref REF` prints. It needs no scope and writes nothing, `.lcb/` included. `goldfish pack` without `--ref` is unchanged: it still exits 2 `missing_scope` when there is no scope.
- **Contract file** (trusted input, written by whoever owns the review): `{sha, cases: [...]}`. Every case has non-empty `id` (unique), `contract`, `cause`, `component` (`path` or `path::symbol`), `claim` and `impact`, plus one of the following:
  - a **runtime case**: `argv` (a non-empty argv), `expected` and `counterexample` (two different JSON values), and optionally `entry` (the symbol the trace must start from);
  - a **dependency rule**: `forbid_edge: {source, target, kind}`, with no `argv`.

  Anything else is exit 2 `invalid_review_contract`.
- **`lcb review check --ref REF --contract FILE --reviewer FILE --output DIR [--timeout SECONDS]`.**
  - **Options.** `DIR` must lie outside the reviewed checkout and have an existing parent, and the timeout (default 30) must be finite and positive. `DIR` must not exist, with the one exception under *Reuse*. Otherwise exit 2 `invalid_review_options`, and nothing is created or changed.
  - **Reuse of a published result.** A run that dies after `review check` published `DIR` must be able to retry the same argv (a run's `verify` step matches the receipt by argv). So when `DIR` already exists and holds a complete published result for the same inputs, `review check` reuses it: it computes nothing, writes nothing, prints the saved `report.json` and exits 0. "Complete and the same inputs" means all of the following:
    - `DIR` holds exactly `contract.json`, `report.json`, `reviewer.json` and `snapshot.json`;
    - the saved report's `status` is `complete` and its `sha` is what `REF` resolves to now;
    - the saved `contract.json` equals the given contract as JSON;
    - the saved `adapter_sha256` equals the SHA-256 of the given reviewer file.

    Anything else in an existing `DIR` is exit 2 `invalid_review_options`, and `DIR` is left byte for byte as it was. That includes a saved `partial` result with otherwise identical inputs: it is neither reused nor replaced. A run whose `review check` ended `partial` (a transient timeout, say) does not recover by retrying the same argv while `DIR` holds that result. Someone must remove `DIR` first, or start a new run whose argv names a new `--output`. The reuse trusts `DIR` as much as the first run trusted it to write there (see Known limits).
  - **Output directory.** The results are built in a temporary directory next to `DIR` and renamed into place once complete. They are `snapshot.json` (the map), `contract.json`, `reviewer.json` (the reviewer's raw result plus `adapter_sha256`) and `report.json`. stdout carries the same report as `report.json`.
  - **Isolation.**
    - The committed files of `REF` are copied from their blobs into a fresh directory. Only regular files and symlinks that stay inside the copy are allowed; anything else is the problem `invalid_snapshot_path`, `unsupported_snapshot_entry` or `unsupported_snapshot_link`.
    - The reviewer runs as `/usr/bin/python3 -I -B /reviewer.py` in a bubblewrap namespace (`--unshare-all`, no network). It sees the copy read-only at `/snapshot` as its working directory, a private `/tmp` and the system directories, and gets a fixed environment.
    - On stdin it receives `{"snapshot": <map>, "cases": [{id, component, contract}]}`. Expected and counterexample values are never sent to it.
    - Each process has its own timeout and an output cap of 1 MiB.
    - **Isolation failure has one reason code.** Before the reviewer runs, lcb starts a no-op in the same kind of namespace. If bubblewrap is missing from the system directories, or is present but cannot create the namespace (for example inside an outer sandbox that forbids nested user namespaces), the problem is `isolation_unavailable`. No reviewer or probe then runs, and every case stays `hypothesis`. `process_failed` is kept for a reviewer or probe that ran and failed.
  - **Proposals.** The reviewer prints `{"sha", "proposals": [{case, citations: ["path:line", ...], trace?: [edge, ...]}]}`. A proposal supports its case only when all of the following hold. Otherwise its `support` stays empty.
    - Every citation names a non-blank line of a regular file in the snapshot.
    - The component's file is cited, and so is a line inside the component's symbol when one is named.
    - Each trace edge matches exactly one edge of the map, and the edges chain from one to the next.
    - The trace starts at `entry` when the case names one, and ends at the component.
    - Every file at either end of an edge is cited.
    - A citation of more than one file comes with a trace.
- **Verdicts are lcb's, not the reviewer's.**
  - A case with no supported proposal stays `hypothesis`.
  - For a supported runtime case, lcb runs the case's `argv` in a fresh namespace on the read-only copy and compares its JSON stdout with the two values: `expected` gives `guarded`, `counterexample` gives `defect`, and anything else (another value, a non-zero exit, a timeout) gives `hypothesis`. The observation is kept in `evidence`.
  - For a dependency rule, a supported trace that contains the forbidden edge gives `defect`, with `evidence: {rule, dependency}`, which names both ends.
  - A `defect` from a runtime case also saves a replay command in `evidence.replay`.
- **Findings and report.**
  - Cases that share `(contract, cause)` are merged into one finding `{schema_version, sha, contract, cause, status, cases: [...]}`, which validates against `review_finding.schema.json`. When the merged cases disagree, the finding is `hypothesis` and the problem is `conflicting_case_results`.
  - The report is `{schema_version, sha, status, problems, findings}`.
  - `status` is `partial` when any of these problems is present:
    - `stale_contract`: the contract's `sha` is not the resolved one;
    - `reviewer_unavailable`;
    - `timeout`, `process_failed`, `process_unavailable` or `invalid_json_output`: the reviewer's own run failed;
    - `stale_or_invalid_reviewer`, `invalid_reviewer_output`, `unmatched_reviewer_proposal`;
    - `isolation_unavailable` or a snapshot problem;
    - `unresolved_case:<id>`;
    - `conflicting_case_results`;
    - `ref_moved`: `REF` resolves differently at the end.

    Otherwise `status` is `complete`.
  - Exit 0 for `complete` (even when it found a defect); exit 3 for `partial`.
  - The checkout, the index and the work tree are never written.
- **`lcb review replay --ref REF --contract FILE --case ID [--timeout SECONDS]`** reruns one runtime case on a fresh copy:
  - exit 3 for `defect`;
  - exit 0 for `guarded`;
  - exit 4 for `hypothesis`, including a contract pinned to another SHA (`evidence.error: "stale_contract"`);
  - exit 2 `invalid_replay` for an unknown case or a bad timeout.

  The saved `evidence.replay` names `contract.json` relative to the evidence directory.
- **Phase 0 to 2 rules hold.** A replace ref on a blob of `REF` changes neither the map nor the copy the probes run on, so it cannot turn the defect into `guarded`. A `shallow` file is refused with exit 3 `unexpected_shallow` by `review check`, `review replay` and `goldfish pack --ref` alike, before `--output` is created.
- **Sandbox.** `review` and `goldfish` stay sandboxed, and the profile is unchanged: `excludedCommands` stays exactly `triage *` and `scope *`. Inside Claude Code's sandbox, `--output` must be somewhere the sandbox can write (for example `$TMPDIR`). `review check` never runs outside the sandbox to get its isolation. Where bubblewrap cannot nest inside Claude Code's bubblewrap, the isolation probe fails, the problem is `isolation_unavailable`, and the result is `partial` (exit 3), never a false `complete`. Human check 3 records which of the two happens on the developer's host.
- **CI.** U4 adds two steps to the `check` job of `.github/workflows/ci.yml`, after `Validate` and before `Test`, and changes nothing else in the workflow:

  ```yaml
        - name: Install bubblewrap
          run: sudo apt-get update && sudo apt-get install -y --no-install-recommends bubblewrap

        - name: Probe bubblewrap
          # The same probe as the U4 tests' bwrap_works(). It reports; it never fails the job.
          run: |
            if bwrap --unshare-all --ro-bind / / /bin/true; then
              msg="bwrap --unshare-all works: P3.U4's isolated cases run"
              echo "::notice::$msg"
            else
              msg="bwrap --unshare-all fails on this runner (no unprivileged user namespaces): P3.U4's isolated cases skip"
              echo "::warning::$msg"
            fi
            echo "$msg" >> "$GITHUB_STEP_SUMMARY"
  ```

  - A failed install fails the job. The probe step only reports, as a notice or a warning plus a line in the job summary.
  - The workflow changes no kernel or AppArmor setting. Whether the cases run is decided per test by the `isolation` fixture, which runs the same `bwrap --unshare-all` probe. When the runner permits unprivileged user namespaces they run; otherwise they skip with the fixture's reason.
  - The `Test` step's pytest call gains `-rs`, so every skipped case and its reason are printed in the log.
  - A green CI with skipped U4 cases does not meet the exit criterion; the recorded zero-skip run still applies. CI runs U4's file only once U4 is ticked, so the U4 commit body shows the gate locally: the collected count of U4's file, and one isolated case failing on a planted defect (for example a reversed verdict in a scratch copy of `findings.py`), then passing again. The follow-up commit records, from the CI run of the U4 commit, the probe's line and the collected, passed and skipped counts of U4's acceptance file.

**Port must change.**
- `run_git`'s `binary_output` lands as described in *Reconciling with phase 2*. This is the second conflict in that function. The shallow cases (`review check`, `review replay`, `goldfish pack --ref`) fail on Codex's own tree and pass once phase 2's `run_git` is in place.
- **Reuse of a published result** (above). `804eb38` refuses any existing `DIR`, which makes the recovery in the end-to-end test impossible.
- **Isolation probe.** In `804eb38` a missing bwrap gives `isolation_unavailable`, but an installed bwrap that cannot create its namespace makes the reviewer exit non-zero, which shows as `process_failed`. Both must be `isolation_unavailable`.
- **A run's status.** The end-to-end test expects the review run to end `accepted`, not Codex's `completed` (U2, *Statuses*).
- **`tests/scenarios/phase_d/queue_contract.json` is pinned to the Stage A stand.** Codex pinned it to `ce01391…`, the commit its own scenario test builds. The documented contract must name the stand U1 records (`3e88e0c9786ce76a602299dd99ee495b24236c20`, the review row's `fixture_commit`), so that the README's commands work on that stand. Run against any other SHA, the contract correctly gives `partial` with `stale_contract`. The acceptance file keeps that negative case.
- `LCB_CRASH_AT` and `LCB_TEST_HOOKS` are removed from the reviewer's and probes' environment (already true: they get a fixed environment).
- `.github/workflows/ci.yml` gains the two steps and `-rs` under *CI*. Codex's commit does not touch the workflow.

**End to end (B → C → D).** One acceptance test drives the whole chain through separate CLI processes:
- **The stand:** the Stage A queue plus `legacy.rs`, an area no analyser examines. The owner's contract is written for that stand's SHA.
- **The run:** a review-mode run whose two tasks `verify` `review start --ref <sha>` and `review check ... --output DIR`.
- **The crash:** `verify` of the second task is killed at `verify-before-receipt`, after `review check` published `DIR` and before the receipt is written.
- **The recovery:** the restarted run names one next step, the same `verify` argv. Retrying it reuses `DIR` unchanged, and the run integrates the task exactly once, on the original SHA, and ends `accepted`.
- **The result is read from two artifacts on that SHA.** The verdicts come from D's `report.json`: `reads` `defect` `[1, 2]`, `stars` `guarded` `[1, 1]`. What was not examined comes from C's map saved as `snapshot.json`: exactly `legacy.rs`, `boundary`, `no_source_analyzer`.

On a scratch implementation of these changes over the trial port, all of this unit's acceptance tests passed. That trial predates the status mapping, the `LCB_TEST_HOOKS` gate and the CI steps.

**May touch.** `scripts/lcb.py`, new `scripts/lib/findings.py`, `scripts/lib/review.py`, `scripts/lib/goldfish.py`, `scripts/lib/git_ops.py`, new `schemas/review_finding.schema.json`, `.github/workflows/ci.yml` (only the steps under *CI*), `README.md`, `scripts/lib/README.md`, new `tests/scenarios/phase_d/` (`queue_contract.json`, `queue_reviewer.py`), new `tests/scenarios/test_review_check.py`, `tests/unit/` (`test_git_ops.py`'s schema inventory).

**Acceptance.** `tests/acceptance/phase3/test_u4_findings.py`. Its cases that need bubblewrap skip, with a reason, on a host where `bwrap --unshare-all` cannot run. The isolation-failure case runs on every host: it hides bubblewrap, or forbids nested namespaces, with an outer bubblewrap where one works, and otherwise uses the host as it is. The exit criterion requires one recorded run of this file with no skips.

## Deliberately not in phase 3

- **Stages E to H** (`project init`, wave scheduling and integration, `project accept`, release from the bundle, host support matrix): Codex's `7b626fc` and later, phase 4. That includes Codex's `c8d12ab` changes to `sandbox.py` and `adapters/claude/README.md`.
- **A coordinator that drives a model.** `run` records and gates steps; it starts no agent. `review check` runs a reviewer adapter it is given; it calls no model.
- **Acceptance outside the agent's reach.** A run's `accepted` (U2, *Statuses*) rests on receipts and a checkpoint the agent can write. Re-verifying the result in a clean environment before a final `accepted`, as the roadmap's stage G requires, is phase 4's `project accept`.
- **Retries.** The roadmap's bounded retries of a transient error, with their reasons kept, are not in phase 3. A run is `failed` only when its budget runs out before any task is integrated.
- **Protecting the run journal from a sandboxed agent** (U2, "Sandbox"). In phase 3 the checkpoint at `refs/worktree/lcb-runs/<id>` stays agent-writable and the sandbox profile is unchanged. Protection is planned for phase 4. It needs P1.U3's frozen test to change (`excludedCommands`), a deny rule for the ref directory, and probably a refusal of reftable repositories, whose refs live elsewhere.
- **Running `review check` outside the sandbox** to get a working bubblewrap. Where nesting fails, the review is `partial` with `isolation_unavailable` (U4, *Sandbox*).
- **Changing kernel or AppArmor settings in CI** so that U4's isolated cases cannot skip there (U4, *CI*).
- **A schema for the review map**, persistent review state, and languages beyond Python and JS/TS imports.

## Human checks for the exit

1. **Stage A, paid runs.** Run `python3 tests/scenarios/run_phase_a.py --arm baseline --model <m> --budget 180`, then the same with `--arm cli`, with the model recorded in the baseline. Save the rows to a new `tests/scenarios/results/phase_a_<date>_<model>.jsonl`, never into `phase_a_baseline.jsonl`, and compare them with it.
2. **Run in the sandbox (compatibility check).** In a third-party throwaway repository with no LCB developer `CLAUDE.md`, a fresh `pack --target claude` bundle and the merged profile:
   - start a two-task build run;
   - inside a Claude Code session, claim, commit with the trailer and `verify`;
   - end the session before `resume`, start a new one, and confirm that `run resume` gives exactly one next step and integrates the wave once.
   - Also confirm that a sandboxed `run resume` can update `refs/worktree/lcb-runs/<id>`.
3. **Review in the sandbox.** In the same setup, run `review check` on the Stage A queue fixture with `--output` under `$TMPDIR`. Record whether nested bubblewrap works (`complete`, one defect, one guarded) or reports `isolation_unavailable`.
4. **The roadmap's first task, by hand.** On a stand made of the queue fixture plus at least one area no analyser examines (for example a `.rs` file):
   - write a contract for that stand's SHA;
   - `run start` a review-mode run whose two tasks run `review start --ref <sha>` and `review check ... --output <new dir>` through `verify`;
   - end the session once after the first task, and once more after `review check` printed its report but before `run resume`. Resume both times.
   - Confirm that the run ends `accepted` and integrates each task once.
   - Check two artifacts on the same SHA. D's `report.json` must confirm `reads` and clear `stars`. C's map saved as `snapshot.json` must list the unexamined areas (`boundary` or `deferred`). Phase 3 has no combined coverage report; that is phase 4's `review report`.

## Known limits of phase 3

- The run checkpoint (journal) and the receipt it records are both writable by a sandboxed agent in phase 3; protecting the checkpoint is planned for phase 4. An `accepted` run is local bookkeeping, not phase 4's acceptance.
- `review check` needs Linux, bubblewrap and `/usr/bin/python3`, and a host that allows the namespace. Elsewhere, including inside an outer sandbox that forbids nesting, every review is `partial` (`isolation_unavailable`). CI installs bubblewrap, but a runner that blocks unprivileged user namespaces skips U4's isolated cases; the exit criterion's zero-skip run is then the local one.
- A saved `partial` review result is not reused: retrying the same argv into that `--output` is refused until the directory is removed.
- `LCB_CRASH_AT` and `LCB_TEST_HOOKS` are test hooks in shipped code. Together they only let a caller kill its own lcb process at a named point.
- The verdict is only as good as the contract. lcb checks that a case's observation matches `expected` or `counterexample`; whether those encode the real requirement is the contract author's responsibility.
- The map is static: Python AST plus JS/TS imports. Queue handoffs are a heuristic (named positional arguments in one caller). Runtime registration, outside callers and other languages are listed as limits, not analysed.
- A map is reproducible for one lcb version, Python version (`ast`) and available history (64 first-parent commits).
- A shallow clone cannot be reviewed until it is unshallowed (P2.U2).
- `budget` counts claims or analysed files, not tokens, money or time.
- `review check`'s reuse trusts an existing output directory that has the right files and digests. A process that can write there can plant a matching "complete" result. That is the same trust the receipt has; acceptance re-verifies in phase 4.
- There are no release criteria in phase 3: no model matrix, thresholds, costs or `SUPPORT.md` statements (stage H).
