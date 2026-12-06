# Phase 8 outline (draft, not frozen): what lcb's verdicts may trust

Status: draft for the owner, on `phase8-draft` from `main@3133bf8`. Each unit below still needs its full spec text, acceptance file and prototype, drafted on a standalone clone as for phase 7. The owner freezes it into `docs/specs/phase-8.md` and `tests/acceptance/phase8/`.

**Source.** The external plan "Phases 8–13" (block "Phase 8: two-step oracle soundness, receipt broker and multi-wave CI"), checked claim by claim against `main@3133bf8`. The plan was written at `5dd1fa5` and assumes phase 7 is still open; it is merged now (PR #18).

**Goal.** Today a green `verify` proves that a command exited 0 and ran more than zero tests. Phase 8 makes four things harder to fake or to miss: the receipt itself, a test weakened in the same change, a whole-PR file cap that punishes honest multi-wave work, and a run checkpoint edited by hand. It also lets `verify` count tests for runners that are not pytest, and records what the tests assumed (mocks, skips) without yet blocking on it.

## What the plan claims, checked

| Plan claim | At `3133bf8` | Used here |
|---|---|---|
| `.lcb/verify_receipt.json` is writable from the sandbox and trusted by integrate | True. `docs/specs/phase-6.md:30` leaves it writable on purpose; `run._receipt` (`scripts/lib/run.py:221`) reads it and `run.py:309` accepts it for integration | U2 |
| Code in the pytest process can forge the JUnit/probe report; unittest can hide its summary | True: `docs/FOLLOWUPS.md` lines 21 and 132 | U2 (out-of-process report, owner decision) |
| A loaded `state.json` is checked only for `schema_version` | True: `run.py:409`; `docs/FOLLOWUPS.md:128`; phase 7 left it out as "not small" | U1 |
| CI without a scope caps the whole PR diff at 10 non-test files | True: `guard._evaluate_ci_without_scope` (`scripts/lib/guard.py:990`). The `LCB-Wave` trailer already exists (`run.py:236`, `run.py:268`) | U6 |
| `junit.py` knows only pytest and unittest | True: `junit.is_pytest_command` (`junit.py:376`), `unittest_tests_ran` (`junit.py:415`); other runners get `tests_executed: null` (`guard.py:675-711`) | U5 |
| No inventory of mocks, skips, xfails behind a green run | True | U4 (record only) |
| Deleted asserts in unlocked tests are not caught | True: locked tests are pinned, unlocked ones are not compared | U3 |
| No secret scan, no dependency firewall | True | U7, U8 |
| `spec-frozen` is one global tag and breaks parallel sessions | The tag is global (`.claude/hooks/stop_check.py:31`). The breakage has not happened: phases run one at a time and the owner moves the tag. The fix lives in `.claude/` and `CLAUDE.md`, frozen for every unit | Owner action, not a unit |
| No hash chain of events (PROV) | Partly false: the run journal is already a chain of git commits under `refs/worktree/lcb-runs/<id>`, written only by lcb on the host since P6.U2 | Not in phase 8 |
| Gemini has no `BeforeTool` guard that reads the payload | True, and phase 7 put it under "Deliberately not" | Not in phase 8 |

## Units

**Order.** U1, U3, U5, U6, U7 are independent. U4 extends the receipt that U2 moves, so U4 lands after U2. U8 is optional.

### P8.U1 A run checkpoint that does not match its schema is refused cleanly

- **Closes.** `docs/FOLLOWUPS.md:128`.
- **Why.** `run.py:409` checks only `schema_version`, so a hand-edited `state.json` fails later with an internal error.
- **Contract sketch.** A stdlib validator for the JSON Schema keywords `schemas/run.schema.json` uses (25 keywords; counted at `3133bf8`: `type`, `$ref`, `required`, `properties`, `additionalProperties`, `items`, `prefixItems`, `anyOf`, `allOf`, `if/then/else`, `not`, `const`, `enum`, `pattern`, `minimum`/`maximum`, `minLength`/`maxLength`, `minItems`, `uniqueItems`, `propertyNames`). It is not a hand-written mirror of the 462-line schema. Every journal read validates the checkpoint; a mismatch is exit 3 `invalid_run_state` with the JSON pointer of the first failure, and nothing is written. An unknown keyword in the schema fails the self-check (`validate`), so the validator cannot silently skip one.
- **May touch.** a new `scripts/lib/schema_check.py`, `run.py` (journal read), `pack.py` (self-check), README.
- **Acceptance sketch.** Every existing journal in the test fixtures validates. One edit per schema keyword gives `invalid_run_state` with the right pointer. The validator is compared with `jsonschema` (test-only dependency) on a corpus of valid and invalid checkpoints.

### P8.U2 Integration trusts only a receipt the host produced

- **Closes.** `docs/specs/phase-6.md:30` (receipt writable from the sandbox); the integrate side of `docs/FOLLOWUPS.md` 21 and 132.
- **Why.** `run resume` integrates on the strength of `.lcb/verify_receipt.json`, a file any sandboxed command can write.
- **Contract sketch (owner decision 1 picks one).**
  - (a) *Host re-verify:* `run resume` and `run drive` run the pinned verifier on the host, with the receipt bound to the commit, before integrating; the worktree file stays a hint for humans.
  - (b) *Receipt in the journal:* the host verifier writes the receipt's digest into the journal ref (already host-only since P6.U2); integrate accepts only a receipt whose digest the journal holds.
  Either way the JUnit report goes to a directory the tests cannot write (outside the checkout, created by the host after the run starts), which closes the file-swap half of line 21. The in-process half (a `conftest.py` reading the probe nonce from `sys.modules`) stays open unless the owner wants the verifier in a separate process tree; the spec says so.
- **May touch.** `run.py` (integrate), `coordinator.py`, `guard.py` (verify's report path), `sandbox.py` (deny list if (b)), schemas, README.
- **Acceptance sketch.** A forged receipt with the right `tree_hash` and `head_sha`, written from inside a sandbox namespace, does not integrate (exit 3 with a code); an honest run integrates once, and replay is `already_integrated`. A planted JUnit swap during the run is caught.

### P8.U3 A change that weakens an unlocked test is blocked

- **Why.** Locked tests are pinned; an unlocked test in the same change can lose its asserts and still be green.
- **Contract sketch.** For each test file the change touches and that exists at the base, guard compares, per test function (AST), the number of assert statements and `pytest.raises`/`assert*` calls, and whether the function still exists. Fewer checks, a deleted test function, or a new `skip`/`xfail` marker is `weakened_test` (exit 3), listing file, function and what changed. A rename that keeps the body is not a deletion. Python tests only; other languages are listed as `not_checked`.
- **May touch.** a new `scripts/lib/test_audit.py`, `guard.py` (pre-commit, ci), README.
- **Acceptance sketch.** Planted cases: an assert removed, a test deleted, `@pytest.mark.skip` added, `assert x == 1` turned into `assert True`; each is caught with the collected test count shown (CLAUDE.md, gates). A pure addition and a rename pass.
- **Open.** "`assert True` replaces a real assert" keeps the count; catching it needs a rule for trivially true asserts. In or out (owner decision 3)?

### P8.U4 The receipt records what the tests assumed

- **Why.** A green run says nothing about mocks, monkeypatching, skips or xfails behind it (the plan's "`#print axioms` for code").
- **Contract sketch.** `verify` adds `assumptions` to the receipt: for the test files the run collected, the counts and locations of `unittest.mock` / `pytest-mock` patching, `monkeypatch`, skip/xfail markers and the xfails the JUnit report saw. Record only: no new block in phase 8. The README says these are counted from the source, not proven.
- **May touch.** `guard.py` (verify), `junit.py`, `schemas/verify_receipt.schema.json`, README.
- **Acceptance sketch.** Fixture tests with each kind give exact counts and locations; a run with none gives empty lists; the receipt still validates.

### P8.U5 `verify` counts tests for runners that write JUnit XML

- **Why.** Go, Rust, JS and JVM projects get `tests_executed: null`, so a locked test cannot be shown to have run.
- **Contract sketch.** The policy may name, per verification command, a JUnit XML report path (`report: {format: "junit", path: ...}`). `verify` reads it as it reads pytest's (no DTD, fresh path per run), so vitest/jest (`--reporter=junit`), `gotestsum --junitfile`, `cargo nextest --profile ci` and Maven/Gradle surefire count. A missing or empty report is a failed run, as for pytest today. Five gate outcomes (`pass`, `fail`, `error`, `skipped`, `unknown`) appear in the receipt; only `pass` lets a wave integrate.
- **May touch.** `junit.py`, `guard.py` (verify), `policy.py`, `schemas/policy.schema.json`, `schemas/verify_receipt.schema.json`, README.
- **Acceptance sketch.** Recorded JUnit reports from each runner (fixtures, no toolchain needed) give the right counts; a report with zero cases, a missing report and a DTD are refused.
- **Left out.** `lcb impact` (test selection by changed code): a separate unit after U5.

### P8.U6 CI applies the file cap per wave

- **Why.** Two honest waves of 6 files each pass locally and fail CI with `nontest_file_cap_exceeded` (12 > 10).
- **Contract sketch.** In `guard --mode ci` with no scope, commits between the base and `HEAD` that carry an `LCB-Wave` trailer are grouped by token; each group is capped at 10 non-test files. Commits without a trailer still count together against 10. A token reused on non-adjacent commits, or a trailer whose token does not match the journal when one is present, is refused.
- **May touch.** `guard.py` (`_evaluate_ci_without_scope`), `ci_guard.py`, README.
- **Acceptance sketch.** 3 waves × 6 files pass; one wave of 12 is blocked; 6 trailer-less files plus a wave of 6 pass; 11 trailer-less files are blocked; a forged split (one wave's files under two tokens on the same commit) is refused.

### P8.U7 Commits with a secret are blocked

- **Contract sketch.** `guard --mode pre-commit|ci` scans added lines for a short list of high-confidence patterns: PEM private-key headers, AWS access key ids, GitHub and GitLab tokens, Slack tokens, generic `-----BEGIN ... PRIVATE KEY-----`. A hit is `secret_detected` (exit 3) with file and line, never the secret. An allow-list in the policy (path and pattern id) covers test fixtures.
- **May touch.** a new `scripts/lib/secret_scan.py`, `guard.py`, policy schema, README.
- **Acceptance sketch.** One planted secret per pattern is caught; the message does not contain it; the allow-list works; binary files are skipped.

### P8.U8 (optional) Installing a package that is not declared is refused

- **Contract sketch.** `shell_guard` recognises `pip install <name>`, `npm install <name>`, `cargo add`, `go get` with explicit names, and refuses a name that is in neither the project's manifest nor its lockfile (`dependency_not_declared`). `-r requirements.txt` and a bare `npm ci` pass.
- **Open.** Owner decision 4: block, warn, or leave out. It touches every agent's shell commands, so false positives cost the most here.

## Not in phase 8

- **Per-worktree `spec-frozen`.** The Stop hook and CLAUDE.md are frozen for units. If the owner wants it, the owner changes `.claude/hooks/stop_check.py` and CLAUDE.md themselves.
- **`lcb oracle request/approve` (`ORACLE_CHANGE`).** A new state machine across triage, scope and run; a phase of its own, after U3 shows how often tests change legitimately.
- **Non-vacuity witness ("the test runs the target symbol").** Needs coverage tracing inside the test process. After U2 settles where the verifier runs.
- **Statement alignment by a fresh critic.** Model judgement, not a deterministic gate; it belongs with the greenfield work (plan phase 9).
- **Three trust zones in `lcb-guard.yml`.** A workflow change that needs a live CI check; can follow U2.
- **Periphery completeness (G5).** Not specified enough to test.
- **Event log with `prev_digest`.** The journal ref is already a commit chain.
- **Gemini payload-reading hook.** Left out in phase 7 for the same reason (no recorded `BeforeTool` payloads).
- The plan's phases 9–13 (greenfield beyond `records-cli-v1`, polyglot review, multi-driver pool, skills v2, pilot). Each needs its own scope decision.

## Owner decisions needed

1. U2: host re-verify (a) or receipt digest in the journal (b)? Re-verify costs one more test run per wave; (b) needs the verifier to run on the host already, which today is true only for `run drive`.
2. U2: should the verifier run in a separate process tree so `conftest.py` cannot read the probe nonce? It closes `FOLLOWUPS:21` fully but changes how every verification command starts.
3. U3: also catch trivially true asserts (`assert True`, `assert x == x`)?
4. U8: block, warn, or leave out?
5. Scope: all eight units, or a first cut (suggested: U1, U2, U3, U6) with U4, U5, U7, U8 next?

## Owner answers (2026-12-06)

1. U2: (a), the host re-runs the pinned verifier before it integrates.
2. U2: no separate process tree for the verifier yet; the spec states the in-process half of `FOLLOWUPS:21` stays open.
3. U3: trivially true asserts are caught too.
4. U8: not now.
5. Phase 8 is U1, U2, U3 and U6. U4, U5 and U7 go to a later phase.
