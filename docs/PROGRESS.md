# Progress

Tick a line in the same commit that completes the unit. The Stop hook runs the acceptance file of every unit ever ticked here.

## Phase 0 (docs/specs/phase-0.md)

- [x] P0.U1 Pin dev tooling, ruff config, repo CI
- [x] P0.U2 Work with `.lcb/` ignored by git
- [x] P0.U3 Policy file read from git
- [x] P0.U4 Triage cannot widen or lift an active scope (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U9 Re-triage and lock-tests cannot loosen other scope fields (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U5 Oracle comes from policy and must execute tests (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U10 Count executed tests from a JUnit report (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U6 Human approval replaces `--allow-public-api` (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U7 CI mode enforces the policy (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U8 No false blocks; every deny says what to do next (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P0.U11 Scope state survives deletion and replacement (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 1 (docs/specs/phase-1.md)

- [x] P1.U1 Move shell-command analysis out of guard.py
- [x] P1.U2 A working Claude Code plugin adapter
- [x] P1.U3 Sandbox profile for Claude Code (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P1.U4 verify runs only freshly compiled bytecode (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P1.U5 uv run wrappers and base test patterns
- [x] P1.U6 Signed approval in CI; approval ids bind stop criteria (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P1.U7 Fail closed on a bad hook environment; docs

## Phase 2 (docs/specs/phase-2.md)

- [x] P2.U1 Sandbox profile expands policy globs to tracked files
- [x] P2.U2 Grafts never change what lcb reads; shallow repositories are refused outside CI
- [x] P2.U3 Only sandbox placeholders leave the tree hash (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P2.U4 sandbox-profile creates .lcb/
- [x] P2.U5 verify gives linters fresh caches (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 3 (docs/specs/phase-3.md)

- [x] P3.U1 Stage A: two benchmark tasks, an external judge and a recorded baseline
- [x] P3.U2 run start/status/resume keep a crash-safe record of verified waves (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P3.U3 review start --ref maps one committed snapshot (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P3.U4 Findings are checked independently on an isolated copy of the snapshot (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 4 (docs/specs/phase-4.md)

- [x] P4.U1 A sandbox placeholder is absent scope state

## Phase 5 (docs/specs/phase-5.md)

- [x] P5.U1 Records project: `project init` and `project check`
- [x] P5.U2 Review discovery, report and `project accept` (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P5.U3 Review packets: `review packet` and `review expand` (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P5.U4 OpenCode drive and `project build` (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P5.U5 The final qualification record

## Phase 6 (docs/specs/phase-6.md)

- [x] P6.U1 The profile denies lcb's refs; `run start` and `run resume` leave the sandbox (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P6.U2 lcb trusts only refs it wrote
- [x] P6.U3 Commands that leave the sandbox read their inputs safely and name themselves (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P6.U4 `run drive` re-checks what it reads back (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P6.U5 The drive's wait budget bounds only the wait for OpenCode (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P6.U6 On the host, an empty `.lcb/scope.json` with no record is no scope
- [x] P6.U7 On the host, the sandbox's other mount points are neither a record nor a change
- [x] P6.U8 On the host, the mount points of the paths lcb's profile denies are not changes

## Phase 7 (docs/specs/phase-7.md)

- [x] P7.U1 `worktree land-check`, `worktree status` and `ground --diff` leave out the sandbox's mount points (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P7.U2 One read of the policy per untracked listing
- [x] P7.U3 The Gemini hook and the OpenCode plugin let `guard` decide whether a scope is active
- [x] P7.U4 Text that is not valid Unicode gives one JSON answer with a code
- [x] P7.U5 A config read that fails is not a ref storage
- [x] P7.U6 `scripts/lib/README.md` describes next commands, denied journal writes and argument files (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 8 (docs/specs/phase-8.md)

- [x] P8.U1 A run checkpoint that does not match its schema is refused cleanly
- [x] P8.U2 Integration trusts only a receipt the host produced (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P8.U3 A change that weakens an unlocked test is blocked (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P8.U4 CI applies the non-test file cap per wave (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P8.U5 Removing a worktree waits until its sandbox mount points are gone (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 9 (docs/specs/phase-9.md)

- [x] P9.U1 Recheck both project writers under the target lock
- [x] P9.U2 Validate the agent draft and verify the owner's approval
- [x] P9.U3 Observe the behavior of a pinned CLI
- [x] P9.U4 Publish a signed project baseline with a positive RED for every claim
- [x] P9.U5 Compile approved waves into an ordinary manual run (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P9.U6 Replay release behavior against the approved base
- [x] P9.U7 Make the guard recursion refusal contractual (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 10 (docs/specs/phase-10.md)

- [x] P10.U1 Deterministic doc-drift sensor, `scripts/lib/README.md` no-growth budget, and CI ratchet parity
- [x] P10.U2 Specify `Lane: Plan` in `triage` and `lcb-triage-gate` (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P10.U3 Phase 9 CLI, approval, seed, and release hardening
- [x] P10.U4 `weakened_tests.py` precision and pure-AST assumption footprint (`#print axioms`) (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P10.U5 Operationalize `goldfish` and driver-agnostic Statement Alignment verification (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P10.U6 Independent host `review check` replay and atomic review publication (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P10.U7 Epistemic provenance on `review_packet` `extra` findings and release receipts (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 11 (docs/specs/phase-11.md)

- [x] P11.U1 Active-scope invariant, CI conftest partial-skip closure, and `compute_tree_hash` for tracked-then-ignored `.lcb/` (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P11.U2 Literal `[id]` globs, polyglot `is_test_path`, single-package fan-in with `door_kind`, and `ground` link and re-export gaps
- [x] P11.U3 Brownfield test-strength proof (`lcb.py prove-test`) (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P11.U4 First-class Antigravity, Claude and headless OpenCode 2.4 conformance and an honest `pack.py`
- [x] P11.U5 Seven orthogonal canonical skills and an honest `run_eval.py`
- [x] P11.U6 Multi-driver worktree coordinator, stall detector, `max_open_waves`, and per-wave `readonly_paths` (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P11.U7 Clean-room `http-sqlite-v1` and `queue-worker-v1` profiles

## Phase 12 (docs/specs/phase-12.md)

- [x] P12.U1 F5 skill-frontmatter YAML-subset conformance table
- [x] P12.U2 F11 conformance `record` and `show` (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P12.U3 F2 shard graph and bounded total read budget (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P12.U4 F1 explicit rootless-OCI isolation backend (`scripts/lib/isolation.py`; live control `tests/oci_isolation_live_check.py`)
- [x] P12.U5 F7/F8/F4 trusted operator project root, mandatory committed policy, bounded ordinary guard decisions (external control: phase12-host-guard family unit tests)
- [x] P12.U6 F3 host-specific evidence on actually supported callbacks (external control: `docs/F3-INTEGRATION.md` live evidence)
- [x] P12.U7 F12 versioned profile specs, 2.0 frozen / 2.1 additive
- [x] P12.U8 F6 deployment qualification on real observable identity and committed pins (measured boundary in `docs/specs/phase-12.md`) (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 13 (docs/specs/phase-13.md)

- [x] P13.U1 F11 conformance preregistration and adjudication (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P13.U3 F11 directional scoped R1-R4 conformance gates and small-sample uncertainty (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 13 debt (docs/specs/phase-13-debt.md)

- [x] P13.U4 One supported way to install the change's own package in CI (FOLLOWUPS 24)
- [x] P13.U5 `sandbox-profile` refuses an interpreter the agent can edit (FOLLOWUPS 68)
- [x] P13.U6 lcb's git processes start from an allowlisted `GIT_*` environment (FOLLOWUPS 120)
- [x] P13.U7 A locked test that is a symlink also locks the file it points to (FOLLOWUPS 28)
- [x] P13.U8 Local `guard` checks locked-test coverage per test, not per file (FOLLOWUPS 245) (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))
- [x] P13.U9 A file path triage writes into `allowed_paths` admits that file only (FOLLOWUPS 252)
- [x] P13.U10 A planted `pyvenv.cfg` no longer hides a path from `verify`'s tree walks (FOLLOWUPS 123) (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 13 shell tokenizer (docs/specs/phase-13-shell-tokenizer.md)

- [x] P13.U25 Shared shell token stream and compound write checks (W18–W23)

## Phase 13 PATH entries (docs/specs/phase-13-path-entries.md)

- [x] P13.U13 The interpreter check refuses an empty or relative `PATH` entry (FOLLOWUPS 324)

## Phase 13 venv link skip (docs/specs/phase-13-venv-link-skip.md)

- [x] P13.U14 The venv-skip test runs on the repository path where the walk meets the directory (FOLLOWUPS 325)

## Phase 13 pretool closure denial (docs/specs/phase-13-pretool-closure-denial.md)

- [x] P13.U16 The pretool hooks deny writes to locked-link closure paths (FOLLOWUPS 330)

## Phase 13 probe crash-hook environment (docs/specs/phase-13-probe-crash-hook-env.md)

- [x] P13.U17 The interpreter probe runs without the crash-hook variables; the sourceless-bytecode sentence is reworded (FOLLOWUPS 332, 338)

## Phase 13 pack CI hookup (docs/specs/phase-13-pack-ci-hookup.md)

- [x] P13.U19 Every `pack` bundle ships the Tier 0 git hooks and the CI workflow (roadmap G, failure item 1)

## Phase 13 literal targets (docs/specs/phase-13-literal-targets.md)

- [x] P13.U15 Declare literal file targets without changing existing glob semantics

## Phase 13 assisted metrics (docs/specs/phase-13-assisted-metrics.md)

- [x] P13.U20 Separate assisted attempts and measure repeat success and reviewer costs (removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 13 hermetic controls (docs/specs/phase-13-hermetic-controls.md)

- [x] P13.U21 Bind recovery and refusal controls to one offline R3 observation (partly removed on 2027-01-01, see [ADR 0004](adr/0004-what-stays.md))

## Phase 13 gemini pretool (docs/specs/phase-13-gemini-pretool.md)

- [x] P13.U24 Check proposed Gemini tool calls in an additive BeforeTool hook

## Phase 13 Antigravity Stop (docs/specs/phase-13-agy-stop.md)

- [x] P13.U11 Release a confirmed repeated Stop only when the guard did not answer

## Phase 13 Bash reader options (docs/specs/phase-13-bash-reader-options.md)

- [x] P13.U18 Check one literal read under two exact Bash option sequences

## Generated files

The [scope][output:.lcb/scope.json] schema describes this worktree output.

[output:.lcb/scope.json]: ../schemas/scope.schema.json
