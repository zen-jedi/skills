# Phase 5: port Codex's OpenCode line onto main

**Goal.** Bring the records project, independent review report, review packets, OpenCode drive and build, and their final qualification record from Codex's line onto `main`, unit by unit, through the usual process.

**Exit criterion.**
- Every file in `tests/acceptance/phase5/` passes, every Phase 5 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green. Phase 0 to 4 acceptance keeps passing.
- After U5, `git diff 0be12d3 HEAD -- <ported paths>` is empty, apart from the adaptations listed under *Ported paths*. The U5 commit body shows that command and its output.
- A human has done the checks under "Human checks for the exit".

**Source.**
- **Reference.** Commit `0be12d3` on Codex's local branch `codex/review-stable` (owner, 2026-12-04). Codex no longer changes that branch. Later Codex work goes to a new branch and a later phase. The branch is not on `origin`.
- **Results at the reference.** On OpenCode 2.4.3 with self-hosted `glm-5.3`, the final 63-cell matrix gave:
  - blind review: 40/40 required behaviours on 3/3 repositories;
  - named-case review: 3/3;
  - builds: 14/15, with no false acceptance and no repeated integration;
  - checks: 1,356 tests and strict validation pass.
- **Qualified candidate.** The matrix qualified candidate `77f9d5a`; the three later commits up to `0be12d3` add only results and docs. `git diff 77f9d5a 0be12d3 -- scripts schemas profiles adapters skills` prints nothing, so phase 5 ports exactly the product code that was qualified.
- **Merge base and overlap.** `0be12d3` branches from `65bf706` (PR #5). Since then `main` (at `a8ef9c9`) has the phase 3 exit, phase 4, the Node 24 CI change (PR #9), `receipt_id` in verify receipts (PR #10) and the repeat-Stop fix for `project_not_a_repo` (PR #11); the reference has 50 commits. The two lines share two changed files, `scripts/lib/README.md` and `scripts/lib/guard.py`. `git merge-tree --write-tree a8ef9c9 0be12d3` reports no conflict, and on that trial merge the U1–U4 acceptance drafts pass (45 tests). On the trial merge with `eb208dc` (before PR #11) `main`'s receipt tests passed too (`test_run.py`, `test_verify_guard.py`, 40 tests). The reference does not change `triage.py`.
- **Its tests run offline.** On a clean checkout of `0be12d3` the seven scenario files it adds pass with no skips in about 70 s. None needs a model or a network: the OpenCode tests use a local fake server. Six of them become phase 5 acceptance, 59 tests in all: `test_project_init` (7), `test_review_discover` (2), `test_review_report` (2), `test_review_packet` (20), `test_opencode_build` (6) and `test_opencode_delivery` (8). The seventh, `test_release_matrix_evidence` (4), reads directories phase 5 does not port and is not ported.
- **A per-unit port works.** The six acceptance drafts were run against `main` with each unit's files ported cumulatively from `0be12d3`, later registrations left out. Each unit's file passed at its own unit, with `opencode.py` moved to U3 as below. After U4 everything under `scripts`, `schemas` and `profiles` equals `0be12d3`, apart from what `main` added since `65bf706` (`triage.py` from P4.U1, `receipt_id` in `guard.py` and `verify_receipt.schema.json` from PR #10, the repeat-Stop change in `guard.py` and `sandbox.py` from PR #11) and the merged `scripts/lib/README.md`.

## Shared contracts

### Ported paths

A unit "ports" a path by making it equal to that path at `0be12d3`: `git checkout 0be12d3 -- <path>`, or by hand. The implementer reads every line it ports. The only allowed differences, each named in the commit body, are:

- **Registration lines.** At `0be12d3`, `project.py` registers `project accept` and `project build`, and `review.py` registers `review packet`, `review expand`, `review discover`, `review check` and `review report`. These registrations are lazy imports, so a unit that ports `project.py` or `review.py` before the module it imports leaves out the registration of commands that are not ported yet. The unit that ports that module adds the line back. After U4 both files equal the reference.
- **`scripts/lib/README.md`.** This file is merged, not ported: `main`'s P4.U1 sentence stays, and the reference's paragraphs are added by the unit that ports their module.
- **`scripts/lib/guard.py`.** Merged, not ported: `main`'s changes since `65bf706` stay (`receipt_id`, PR #10; the repeat Stop on `project_not_a_repo`, PR #11), and U4 adds the reference's `verify --reply-stdin` hunks.
- **`SUPPORT.md` and `README.md`.** U5 adapts them as described there.
- **Tests.** The seven scenario files are not ported into `tests/scenarios/`. Their tests live in `tests/acceptance/phase5/` (frozen, see each unit's *Acceptance*). The scenario drivers and the matrix tooling are ported by U5.

Product code follows `main`'s rules: `scripts/**` stays stdlib-only, `validate --strict --require-skills --builtin-collisions` stays clean, and every hint names commands with `lcb_prefix()`.

### Not overlapping with Codex

The reference is frozen, so phase 5 ports a fixed target. Before committing, each implementer checks that the branch has not moved and stops if it has:

```sh
git rev-parse codex/review-stable   # must print 0be12d3...
```

### Exit codes

Unchanged.

## Units

### P5.U1 Records project: `project init` and `project check`

**Ports.**
- `scripts/lib/project.py`, without the `accept` and `build` registrations;
- `profiles/records-cli-v1/` (all seven files) and `profiles/python-public-api/pytest_probe.py`;
- the `pack.py` hunk that ships both profiles;
- the `scripts/lcb.py` registration of `project`.

**Contract.** The behaviour at `0be12d3`:
- `project init --brief FILE` initialises an empty directory as a records CLI project, commits the profile baseline, and records its first behavioural check against the shared ref `refs/lcb/project-base`.
- `project check [--ref REF] [--seed S] [--brief FILE]` runs the trusted profile against a committed snapshot.
- Both refuse what the reference refuses: a non-empty or foreign directory, a gitfile, and a branch that moved.
- A bundle built by `pack` contains both profiles.

**Acceptance.** `tests/acceptance/phase5/test_u1_project.py`: the seven tests of `0be12d3:tests/scenarios/test_project_init.py`, unchanged apart from imports, which go through `p5_helpers.py`.

### P5.U2 Review discovery, report and `project accept`

**Ports.**
- `scripts/lib/discovery.py`, `scripts/lib/example_probe.py`, `scripts/lib/release.py`;
- the reference's changes to `scripts/lib/findings.py` and `scripts/lib/review.py`, with the `discover`, `check` and `report` registrations;
- the `project accept` registration in `project.py`;
- `schemas/release_receipt.schema.json` and the one-line change to `tests/unit/test_git_ops.py` that lists it.

**Contract.** The behaviour at `0be12d3`:
- `review discover` finds documented Python behaviour across packages and replays it in the same bubblewrap isolation as `review check`. It pins hash order and bounds native thread pools.
- `review report` issues a final verdict on the owner's review contract, replaying external verdicts independently. It never accepts a model's claim without its own replay.
- `project accept` independently accepts a committed records CLI release and writes a receipt that validates against `release_receipt.schema.json`.

  Where nested bubblewrap is unavailable these commands give `isolation_unavailable`, as P3.U4 does.

**Acceptance.** `tests/acceptance/phase5/test_u2_review_report.py`: the four tests of `test_review_discover.py` and `test_review_report.py` at `0be12d3`, unchanged apart from imports.

### P5.U3 Review packets: `review packet` and `review expand`

**Ports.**
- `scripts/lib/review_packet.py`, `scripts/lib/boundary_probe.py` and `scripts/lib/opencode.py` (stdlib only; one packet test checks that a requested variant matches the OpenCode session and assistant);
- the `packet`/`expand` registration in `review.py`.

**Contract.** The behaviour at `0be12d3`:
- `review packet` prepares a single-turn functional review at a commit: an immutable packet bound to the commit, with a stable packet ID and prompt digest for the same SHA and inputs.
- `review expand` resolves review votes only against the packet used for the model turn.
- The boundary probes, as the reference has them:
  - algebraic controls;
  - callback probes;
  - converter and generated-name collisions;
  - graph contracts.

**Acceptance.** `tests/acceptance/phase5/test_u3_review_packet.py`: the twenty tests of `test_review_packet.py` at `0be12d3`, unchanged apart from imports.

### P5.U4 OpenCode drive and `project build`

**Ports.**
- `scripts/lib/coordinator.py` and `scripts/lib/build.py` (`opencode.py` arrived with U3);
- the reference's changes to `scripts/lib/run.py` (`run drive`) and `schemas/run.schema.json`;
- the `verify --reply-stdin` change to `scripts/lib/guard.py`, merged next to `main`'s `receipt_id`;
- the `project build` registration in `project.py`;
- the reference's two `scripts/lib/README.md` paragraphs on OpenCode reviews and builds.

**Contract.** The behaviour at `0be12d3`:
- `run drive` keeps its outbox in the per-worktree journal. It saves the session ID, message ID and full prompt before contacting the OpenCode 2.4 API, recovers from the original user turn, the terminal session outcome and the assistant reply, and keeps every attempt plus the accepted reply ID. A POSIX lock serialises drivers that share a worktree's receipt.
- `verify --reply-stdin` passes the reply on stdin, binds its SHA-256 to the receipt (`stdin_sha256`), and removes `OPENCODE_SERVER_PASSWORD` from the verified command's environment.
- `project build` drives a records CLI build wave by wave through the same journal. A reply replaces only the current wave's declared files, and each candidate is built in a private index and checked on an isolated snapshot. The verified candidate stays reachable before the fast-forward, and the final proof carries the replayable `project accept` receipt.
- Run states written by any of these validate against `schemas/run.schema.json`.

  Everything P3.U2 and P4.U1 pin about `run start/status/resume` keeps passing.

**Acceptance.** `tests/acceptance/phase5/test_u4_opencode.py`: the fourteen tests of `test_opencode_build.py` and `test_opencode_delivery.py` at `0be12d3`, unchanged apart from imports. The delivery cases and the client calls they need (`CLI`, `CASES`, `call`, `api`, `exercise`) are copied into `p5_helpers.py`. The fake OpenCode server stays a fixture in the test file, as at the reference.

### P5.U5 The final qualification record

**Ports.**
- `tests/scenarios/release_matrix/` (tooling, `protocol.json`, `caller.json` and the other pinned inputs);
- `tests/scenarios/run_opencode_build.py` and `tests/scenarios/run_opencode_delivery.py`;
- `tests/scenarios/results/release_matrix_caller/` (the final 63 cells, the same-SHA and witness replays, the decisions);
- `tests/scenarios/results/opencode_build.json` and `opencode_delivery.json`, which the reference's `README.md` links to;
- the reference's `README.md` changes.

  It does **not** port the eight other `results/release_matrix*` directories (nine exist at `0be12d3`) or `test_release_matrix_evidence.py`, which reads two of them (owner, 2026-12-04: final matrix only).

**`SUPPORT.md`.** Its top section is exactly `docs/specs/phase-5-support.md`, "GLM-5.3 same-SHA review qualification · 4 December 2026". Codex prepared it from the reference's top section: every link points into the final directory or the ported tooling, and every claim that rests on a directory phase 5 does not port names its evidence as text ("Earlier matrices: commit `0be12d3`, `codex/review-stable`"). The reference's sections about earlier matrices are not ported. The tier tables `main` already has stay below it.

**Contract.**
- `SUPPORT.md` contains `docs/specs/phase-5-support.md` verbatim, before the tier tables.
- Every relative link in `SUPPORT.md` and `README.md` resolves to a path in the tree (a file or a directory).
- `release_matrix_caller/runs.jsonl` has 63 cells. `summary.json` gives 40/40 blind behaviours, 3/3 blind repositories, 3/3 named and 14/15 builds.
- `caller.json` has SHA-256 `b2d6b553ec04a8779f97df926389fe9ebbbbe4fc6cb26d318baacc27e0295f04` (frozen with this spec), it pins the SHA-256 of `protocol.json`, and the final results match its candidate (`77f9d5a`), its 63 fresh cells and its blind variant.
- Each of the 40 blind labels in the candidate's three blind cells has `final` equal to `truth` (20 defects, 20 working controls), and `summary.json` agrees.
- The NetworkX same-SHA record has one record each for `live matrix, cold`, `independent cold` and `publish seal`, and each names packet ID `05ae712be26a53fd` at the snapshot `protocol.json` names for NetworkX.

**Acceptance.** `tests/acceptance/phase5/test_u5_qualification_record.py`, new for phase 5. It checks exactly the contract above, reading only ported files.

## Deliberately not in phase 5

- **The eight intermediate result directories** and `test_release_matrix_evidence.py`. They stay at `0be12d3`.
- **Protecting the run journal** (planned for phase 5 in the first draft; owner, 2026-12-04: phase 6). A prototype and draft tests exist; its design changes are recorded in `docs/FOLLOWUPS.md` (2026-12-04, phase 6 candidate). Phase 6 gets its own spec.
- **Protecting the receipt.** It needs `verify`'s result written by something the sandbox cannot reach.
- **Work Codex does after `0be12d3`.** That is a later phase, with a new reference.
- **Publishing `codex/review-stable` to `origin`.** This is the owner's decision (see *Open questions*).

## Human checks for the exit

1. **The ported line works from a bundle of `main`.** After U5, on a bundle built from `main`, Codex runs four cells with the frozen protocol (OpenCode 2.4.3, `glm-5.3`, the same limits):
   - three blind review cells, one each for NetworkX, Boltons and more-itertools;
   - one build cell, JSONL seed 613, the only build the qualified candidate failed.

   Each blind cell must pass. NetworkX must pass its review score and give packet ID `05ae712be26a53fd`. The build cell's outcome is recorded either way, with no false acceptance and no repeated integration.

## Open questions for the owner

1. **Archive the reference?** `SUPPORT.md` will cite `0be12d3` as text for the earlier matrices, and the commit exists only locally. Pushing `codex/review-stable`, or a tag on `0be12d3`, would make that citation checkable.

## Decisions (owner, 2026-12-04)

1. **Reference.** `0be12d3` on `codex/review-stable`; later Codex work is a later phase.
2. **Port method.** Units by module group, each with frozen acceptance taken from Codex's own tests and a reviewer, not one merge.
3. **Results.** Only the final matrix (`release_matrix_caller`) lands on `main`; `SUPPORT.md`'s top section is the text Codex prepared (`docs/specs/phase-5-support.md`).
4. **Journal protection** moves to phase 6, so the port does not wait for its redesign.
