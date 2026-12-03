# Phase 4: lcb reads the sandbox's placeholders as absent scope state

**Goal.** A sandboxed `run` works without a scope. Phase 3's exit check 2 found that, in a Claude Code session with no active scope, the first sandboxed `run resume --worker` stops with `stop_for_human` (`docs/FOLLOWUPS.md`, 2026-12-04). The Linux sandbox binds `/dev/null` over every denied path that does not exist, and two of those paths are lcb's own scope state. lcb reads a placeholder there as present but broken state and stops. Phase 4 makes lcb read each placeholder as what it stands for: a file or directory that is not there.

**Exit criterion.**
- All files in `tests/acceptance/phase4/` pass, every Phase 4 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 3 acceptance keeps passing.
- U1's acceptance file has been run once with **zero skips** on a host where `unshare -rm` works (the developer's Linux host). The U1 commit body records that run's collected, passed and skipped counts.
- A human has done the checks under "Human checks for the exit".

**Source.**
- Phase 3's exit check 2 and the follow-up it recorded.
- A reproduction outside Claude Code on `main` at `541bcf2`. In a repository with a committed policy, a started run and no scope, `run status` on the host gives `running` and `next: claim`. Under `bwrap --bind / / --dev /dev --dev-bind /dev/null <path>` it gives `waiting_for_input` and `stop_for_human` for each of these paths, alone or together:
  - `.lcb/scope.json`;
  - `<git-dir>/lcb`.

  With the placeholder at `<git-dir>/lcb`, `guard --mode cli` also reports `scope_state_tampered` instead of `missing_scope`, and `goldfish pack` exits 0 with a stopped copy of a scope that does not exist.
- A live probe in Claude Code 2.1.336 on Linux. The setup was a headless `claude -p` session with a fresh `pack --target claude` bundle and the merged profile, in a repository with a committed policy, a started run and no scope. Inside the sandbox, `stat` showed `character special file 1:3` for both `.lcb/scope.json` and `.git/lcb`, and `run status` gave `stop_for_human`. With the scratch change described under U1, the same session's `run status` gave `running` with `next: claim`, and `run resume --worker w1` claimed.
- P2.U3, which taught the tree hash and every untracked list to leave a placeholder out (`git_ops.is_sandbox_placeholder`). Phase 4 applies the same rule to the scope readers.

## Shared contracts

### What a placeholder is

A sandbox placeholder is exactly what `scripts/lib/git_ops.py:is_sandbox_placeholder` accepts: a path whose `lstat` is a character device with `/dev/null`'s `st_rdev`. Nothing else counts: not `/dev/zero` or another device, a FIFO, a socket, an empty regular file, or an empty directory. An unprivileged process cannot create such a device; inside the sandbox only the sandbox does, and only where the path is missing on the host. Hooks, `triage` and `scope` run outside the sandbox and never see one.

### Not overlapping with Codex

Another agent (Codex) is porting stages E to H onto phase 3 on local branches (`codex/opencode-*`, `codex/review-*`, all based on `65bf706` or later). When this spec was frozen, those branches change `run.py`, `review.py`, `findings.py`, `guard.py`, `pack.py`, `lcb.py` and `schemas/run.schema.json`, and none changes `scripts/lib/triage.py`. Phase 4 therefore changes only `triage.py`'s scope readers and documentation, so that it merges with that line without a conflict. The unit must not change `run.py`, `guard.py`, `goldfish.py`, `lcb.py`, any schema or any module Codex adds.
- Codex's older line (`lcb/stage-*`, `codex/post-h-glm`, based on `7a58142`) changes `triage.py` only in `552395e`, where `_resolve_ts_relative` accepts `root=None`. P3.U3 already ported that change, and it is far from the scope readers.
- At the freeze, this command printed nothing for each of the seven Codex branches based on `65bf706` or later (`codex/review-coverage` included). The implementer runs it again before committing and stops if it prints a path:

  ```sh
  git diff --name-only 541bcf2...<branch> -- scripts/lib/triage.py
  ```

### Exit codes

Unchanged.

## Units

### P4.U1 A sandbox placeholder is absent scope state

**Closes.** The 2026-12-04 follow-up from phase 3's exit check 2.

**Contract.**
- **The record.** In `triage.scope_state` (through `_read_record`), a placeholder at `<git-dir>/lcb` means no scope is recorded, exactly as when that path does not exist. Any other non-directory there (`/dev/zero`, a FIFO, a regular file, a symlink) is still an unusable record (`tampered`), and an empty directory is still a record directory without its file (`tampered`), as in P0.U11.
- **The scope file, with no record.** A placeholder at `.lcb/scope.json` means no scope (`read_active_scope` returns `None`), exactly as when the file does not exist.
- **The scope file, with a record.** Unchanged: a placeholder at `.lcb/scope.json` while a record exists differs from the record, so the scope is the stopped copy (`tampered`). The sandbox only places it where the host has no scope file, so the host's state is the same: a missing scope file under a record.
- **Never blocks, never fails open.** Without a record, a `.lcb/scope.json` that is neither a regular file nor a placeholder (another device, a FIFO, a socket) is a present but unreadable scope, `{}`, so `run` stops with `stop_for_human` and `guard` reports what it reports today for an unreadable scope. lcb finds this out from `lstat` before it opens the path, so a FIFO or `/dev/zero` never blocks or exhausts memory. An empty or malformed regular file is still `{}`.
- **What follows for the commands that run inside the sandbox.** With no scope and placeholders at either or both paths, every command behaves as on the host with neither path present:
  - `run status` and `run resume` give the same `status`, `reason` and `next` as on the host. `resume --worker` claims. `LCB_REQUIRE_SCOPE=1` gives `missing_scope`, not `stop_for_human`;
  - `guard --mode cli` exits 2 with `missing_scope`;
  - `goldfish pack` exits 2 with `missing_scope`.
- Everything else stays as it is: the hooks, `triage`, `scope`, `verify`, the sandbox profile (`excludedCommands` and the deny list), and every P0.U11 tamper case on the host.

**May touch.** `scripts/lib/triage.py` (only `_read_record`, `_read_legacy_scope` and `scope_state`), `scripts/lib/README.md` (the P0.U11 paragraph: one sentence on placeholders), `adapters/claude/README.md` (one sentence: `run` works in the sandbox without a scope), `tests/unit/` (new `test_scope_placeholders.py`).

**Acceptance.** `tests/acceptance/phase4/test_u1_scope_placeholders.py`. Its namespace cases skip, with a reason, where `unshare -rm` cannot run; the exit criterion requires one recorded run with no skips. The cases with a regular file or a FIFO at the scope file need no namespace and run everywhere.

**Evidence from a scratch implementation.** On a scratch copy of `541bcf2` the acceptance file collects 16 tests.
- Before the change, 9 fail and 7 pass. The 9 are every placeholder case of `run`, `LCB_REQUIRE_SCOPE`, `guard` and `goldfish` with the record placeholder, and the FIFO case, which times out. The 7 pin what must not change.
- A 12-line change to `_read_record` and `_read_legacy_scope` makes all 16 pass with no skips. It checks for the placeholder first, then calls `stat` and opens only a regular file.
- With that change, phase 0 to 3 acceptance passes (289 tests), and so does the rest of the suite (`tests --ignore=tests/acceptance`, 1018 tests).

The scratch change is not part of this spec; the implementer writes their own.

## Deliberately not in phase 4

- **Stages E to H** (`project`, waves, `project accept`, release) and **protecting the run journal**. The frozen phase 3 spec calls them phase 4. Codex is building them now, and they touch `run.py`. They are phase 5 and wait until Codex's line has a reference SHA to port.
- **Other placeholders.** `.lcb-policy.json` and the git dir's `config`, `config.worktree`, `hooks/**`, `commondir` and `gitdir` are read through git or exist whenever they matter. No case is known where their placeholders change a decision.
- **A hard-linked legacy scope file.** A hard link to `.lcb/scope.json` without a record keeps today's behaviour. Only the record path refuses hard links (P0.U11).

## Human checks for the exit

1. **Run in the sandbox without a scope.** In a new throwaway repository with no LCB developer `CLAUDE.md`, a fresh `pack --target claude` bundle, a committed policy and the merged profile, and with **no `triage`**:
   - before the session, record on the host that neither `.lcb/scope.json` nor `<git-dir>/lcb` exists;
   - inside a Claude Code session, through Claude's Bash tool, record `stat -c '%F %t:%T' .lcb/scope.json .git/lcb`. Expect `character special file 1:3` for each, which confirms the model above;
   - `run start` a two-task build run, then a sandboxed `run resume --worker w1`. It must claim (`event: claimed`), not stop;
   - as in phase 3's check 2, commit with the trailer, `verify`, end the session, and in a new one confirm a single `integrate` that happens once.

## Decisions (owner, 2026-12-04)

1. **Numbering.** This unit is phase 4, and the port of stages E to H becomes phase 5.
   - The Stop hook accepts only integer phase numbers (`P(\d+)\.U(\d+)` in `.claude/hooks/stop_check.py`), and the roadmap does not number phases.
   - Where the frozen phase 3 spec says "phase 4" for the E to H port, `project accept` or protecting the run journal, read "phase 5". That spec stays as it is.
2. **The record placeholder.** The live probe (*Source*) shows `/dev/null` at `<git-dir>/lcb` as well as at `.lcb/scope.json`. Only that placeholder counts as no record. An empty directory there stays tampering, as P0.U11 requires.
