# Phase 6 addendum: P6.U5 (draft)

At the freeze, the human appends the section below to `docs/specs/phase-6.md` before *Frozen tests phase 6 replaces*. The decision goes at the end of its *Decisions* list. The unit's line goes into `docs/PROGRESS.md`. No frozen test is replaced.

---

### P6.U5 The drive's wait budget bounds only the wait for OpenCode

**Closes.** The load-dependent failure of the frozen `tests/acceptance/phase5/test_u4_opencode.py::test_wait_budget_retains_the_same_attempt` (`docs/FOLLOWUPS.md`, 2026-12-04 and 2026-12-05). It has failed four times in two days with `KeyError: 'attempts'`: in the Stop hook, in a unit run and in Codex's runs.

**Why.** `coordinator._drive` checks `--wait-seconds` at the top of every loop step (`scripts/lib/coordinator.py:113` at `56959a5`), before the local steps `claim` and `prepare`. Under load, a short budget runs out while the drive is still claiming. The call then returns `wait_timeout` having recorded nothing: no claim progress, no attempt. Each later call with the same budget can lose the same race. A drive should always leave the run further on than it found it. The budget exists to bound waiting on a remote host.

**Contract.**
- **What the budget bounds.** `run drive --wait-seconds N` bounds only the wait for OpenCode, which is the `dispatch` step: session creation, prompt submission and polling for the reply (`_receive`). The deadline is checked only before a `dispatch` starts and inside `_receive`, as today.
- **Local steps always run.** `claim`, `prepare`, `verify`, `integrate`, `check_candidate` and `land` run whether or not the deadline has passed. Each one advances the run's state.
- **Where an expired call stops.** With the deadline passed, the drive keeps taking local steps until the next step is `dispatch`, `done` or `stop`.
  - At `dispatch` it does not contact OpenCode. It records `last_wait: "wait_timeout"` on the current attempt, saves, and returns exactly what an expired dispatch returns today: exit 4, run status `running`, reason `wait_timeout`, and the attempt's session and message ids kept.
  - So an expired call sends no prompt.
  - A call always ends: every local step changes the state, and a run has finitely many tasks and attempts.
- **`verify` is not cut short.** The budget does not bound the plan's verify commands. A slow `verify` that starts before the deadline runs to its end, and so does one that starts after it. The README says so next to `--wait-seconds`.
- **Unchanged:**
  - exit codes, `wait_timeout` and `last_wait`;
  - the `1..86400` range of `--wait-seconds`;
  - the coordinator lock;
  - the journal writes and their compare-and-swap;
  - lost-ack recovery;
  - everything P6.U3 and P6.U4 added.

**May touch.** `scripts/lib/coordinator.py` (only `_drive`'s deadline check), `scripts/lib/README.md` and `adapters/claude/README.md` (one sentence each on what `--wait-seconds` bounds).

**Acceptance.** `tests/acceptance/phase6/test_u5_drive_budget.py`. It uses phase 6's controlled clock (`p6_helpers.Clock`, `p6_helpers.drive`) and the fake OpenCode server, so no case depends on the machine's load:
- **A budget spent before the claim.** The clock passes the deadline during the first status read. The drive still claims and prepares, then stops at `dispatch`: exit 4, `running`, `wait_timeout`, one attempt with a session, a message and `last_wait`, and zero prompt requests. A later drive completes the same session with exactly one prompt request.
- **A budget spent while the reply arrives.** The clock passes the deadline inside `_receive` after the answer. The drive still verifies and integrates.
  - In a one-task run it ends `done`.
  - In a two-task run it integrates the first task, claims and prepares the second, and stops at its `dispatch` with no prompt request for it.
- **A slow verify.** A verify command that moves the clock past the deadline completes, and its result is recorded.
- **Build mode.** The deadline passes after the candidate reply. `check_candidate` and `land` still run.
- **The phase 5 scenario under simulated load.** The steps of the frozen wait-budget test, with the budget made to expire before the claim, give the attempt that test reads.

## Decision to append

4. **P6.U5 is added after the phase 6 merge** (owner, 2026-12-05). It is a product fix: the wait budget bounds only the wait for OpenCode. It is not a larger budget in the frozen phase 5 test, which would slow every run and still depend on load.
