# Phase 0: close the core

**Goal.** An agent working under `lcb` cannot lift its own locks, cannot pass verification with an empty oracle, and is not blocked from the artifacts the skills ask it to write.

**Exit criterion.** All files in `tests/acceptance/phase0/` pass, the Stop hook is clean, and every line in `docs/PROGRESS.md` under Phase 0 is ticked.

**Out of scope for phase 0.** Session ledger, `wave next/close`, review skills, `lcb map`, greenfield lanes, non-Python/TS language support, `ruff format`, the Claude adapter under `adapters/claude/`, and the eval harness in `tests/scenarios/`. Ideas about them go to `docs/FOLLOWUPS.md`.

## Shared contracts

These apply to every unit. A unit implements the part it names.

### Policy file

`.lcb-policy.json` at the root of the *target* repository, committed. Schema: `schemas/policy.schema.json` (JSON Schema 2020-12, created in U3).

```json
{
  "schema_version": "1.0",
  "verify_commands": [["python3", "-m", "pytest"]],
  "ci_commands": [["python3", "-m", "pytest", "-q", "tests"]],
  "protected_paths": ["migrations/**"],
  "locked_tests": ["tests/characterization/**"],
  "approvers": ["alice@example.com ssh-ed25519 AAAA..."]
}
```

- `verify_commands`: argv **prefixes**. `verify -- <argv>` and `triage --verification-cmd` accept a command only if its argv starts with one of them.
- `ci_commands`: full argv lists that `guard --mode ci --run-verify` executes.
- `protected_paths`: globs that no agent write may touch unless a valid approval covers that path.
- `locked_tests`: globs whose content must not change relative to the base commit in CI. A locked symlink's content includes the in-repository files and directories it resolves to at the base.
- `approvers`: lines in git `allowed_signers` format.

**Where the policy is read from.** Always from git, never from the working tree: the active scope's `base_ref` when `.lcb/scope.json` exists, `HEAD` otherwise, and the `--base-ref` commit in CI mode. A repo with no policy at that ref runs in legacy mode (current behavior), except where a unit says otherwise.

### Errors and exit codes

Unchanged: errors print `{"ok": false, "error": ..., "code": ..., "exit_code": ...}`. Exit `3` = policy/verification failure, `4` = stop for human, `2` = usage. New `code` values: `scope_locked`, `scope_widening_blocked`, `approval_required`, `approval_invalid`, `release_requires_clean_tree`, `verify_command_not_allowed`, `empty_oracle`, `policy_ref_mismatch`, `invalid_policy`. New CI violation codes: `locked_test_modified` (existing), `protected_path_modified`, `policy_modified`, `verify_failed`, `locked_tests_not_run`.

### Approval

A human approval is an annotated tag whose first message line is `lcb-approve <id>`, signed with a key listed in the policy's `approvers`. Verification uses git only: write `approvers` to a temporary allowed-signers file and run `git -c gpg.ssh.allowedSignersFile=<file> verify-tag <tag>`. `<id>` comes from `approval_request.id` in triage output and depends only on the scope's `base_ref` and the sorted target list.

## Units

### P0.U1 Pin dev tooling, ruff config, repo CI

**Contract.** `requirements-dev.txt` lists `pytest`, `jsonschema`, `pyyaml` and `ruff==X.Y.Z`. The ruff configuration lives in the repo (`pyproject.toml [tool.ruff]` or `ruff.toml`). `ruff check scripts tests` passes. A workflow in `.github/workflows/` installs `requirements-dev.txt` and runs ruff, pytest and `validate --strict`.

**May touch.** `requirements-dev.txt`, `pyproject.toml` or `ruff.toml`, `.github/workflows/*`, lint-only fixes in `scripts/` and `tests/unit/`, `tests/scenarios/run_eval.py`.

**Acceptance.** `tests/acceptance/phase0/test_u1_tooling.py`.

**Notes.** Pick a rule set the code can meet with lint-only fixes; this unit changes no behavior. If the chosen rules flag `tests/acceptance/`, add a per-file ignore in the config rather than touching those files.

### P0.U2 Work with `.lcb/` ignored by git

**Contract.** `triage`, `verify` and `guard --mode cli` work when `.lcb/` is listed in `.gitignore` or `.git/info/exclude`. Today `compute_tree_hash` fails because `git add -A -- . :!.lcb` errors on an ignored pathspec.

**May touch.** `scripts/lib/git_ops.py`, `scripts/lib/guard.py`, tests in `tests/unit/`.

**Acceptance.** `test_u2_gitignored_state.py`.

### P0.U3 Policy file read from git

**Contract.** The policy file and schema from *Shared contracts*. When a policy exists at the applicable ref:
- every PreToolUse hook mode denies writes (tool or shell) to `protected_paths`, with or without an active scope, and the deny reason contains the word `protected`;
- every hook mode denies writes to `.lcb-policy.json` itself;
- editing the policy in the working tree changes nothing.

Without a policy, hook behavior is unchanged.

**May touch.** `schemas/policy.schema.json`, a new `scripts/lib/policy.py`, `scripts/lib/guard.py`, `scripts/lib/triage.py`, `scripts/lib/__init__.py`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `test_u3_policy.py`.

### P0.U4 Triage cannot widen or lift an active scope

**Contract.**
- With an active scope in lane `stop_for_human`, a writing `triage` exits 3 with `scope_locked` and leaves `.lcb/scope.json` byte-identical. `--dry-run` is always allowed and still reports `approval_request`.
- With an active scope in another lane, a writing `triage` whose `allowed_paths` are not a subset of the current ones exits 3 with `scope_widening_blocked`. A new pattern is allowed only if it equals a current pattern, or it has no glob characters and names an existing file or target that a current pattern matches. Anything else is widening, including a glob that matches no file today. Narrowing succeeds and rewrites the scope.
- New `scope release`: in `stop_for_human` it exits 3 or 4 with `approval_required` unless given `--approval <tag>` (validated per U6). In other lanes it exits 3 with `release_requires_clean_tree` if tracked files outside `.lcb/` differ from `HEAD`; otherwise it deletes `.lcb/scope.json` and `.lcb/verify_receipt.json` and exits 0.
- Shell removal of `.lcb/` state stays denied.

**May touch.** `scripts/lib/triage.py`, `scripts/lib/guard.py`, `schemas/scope.schema.json`, `schemas/triage_result.schema.json`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `test_u4_scope_lock.py`. (`scope release --approval` is exercised in U6.)

### P0.U9 Re-triage and lock-tests cannot loosen other scope fields

**Contract.** Applies when a policy exists and a scope is active in a lane other than `stop_for_human`.
- A writing `triage` carries over every field not given on the command line (`locked_test_paths`, `max_nontest_files`, `verification_cmd`).
- The effective `verification_cmd` is fixed at scope creation. A writing re-triage of the active scope exits 3 with `scope_widening_blocked`, leaving `.lcb/scope.json` byte-identical, if it would drop any locked test path, raise `max_nontest_files`, or change the effective `verification_cmd` in any direction, including from null to a command; adding locked paths or lowering the cap is allowed. Policy validation of the command (`verify_commands`) still applies to whatever triage sets. A null `verification_cmd` is the built-in oracle: it requires executed tests covering every statically listed test of the tracked locked test files, subject to the normal runner rules (`tests_executed` for runners lcb recognizes). To change the command, the operator releases the scope normally (`scope release`, clean tree, `--approval <tag>` where the lane requires it) and runs a new triage that sets the new runner.
- `scope lock-tests` may add paths. It may move `locked_tests_base_ref` to a new ref only if every currently locked file is byte-identical between the old base and the new ref; otherwise it exits 3 with `scope_widening_blocked` and leaves the scope unchanged.

**May touch.** `scripts/lib/triage.py`, `scripts/lib/guard.py`, `schemas/scope.schema.json`, `scripts/lib/README.md`, `docs/FOLLOWUPS.md` (remove the two lines this unit resolves), `tests/unit/`.

**Acceptance.** `test_u9_scope_fields.py`.

### P0.U5 Oracle comes from policy and must execute tests

**Contract.**
- With a policy: `verify` refuses argv outside `verify_commands` (exit 3, `verify_command_not_allowed`, no passing receipt written), and `triage --verification-cmd` does the same.
- With or without a policy, `verify` records `tests_executed` in its receipt. For pytest (`pytest`, `py.test`, or `<python> -m pytest`), the count comes from the JUnit report specified in P0.U10.
- For `<python> -m unittest`, including discovery, `verify` and `guard --mode ci --run-verify` use the same best-effort count across stdout and stderr. Take the smallest reported `Ran N tests` count, subtract the largest reported `skipped` and `expected failures` counts, and floor the result at zero. For example, five tests with two skips and one expected failure count as two. A missing summary gives `null`. This evidence depends on output controlled by the test process.
- If a recognized runner exits 0 with zero executed tests or no usable count, `verify` exits 3 with `empty_oracle` and records `passed: false`. CI reports `verify_failed` for that command. A nonzero runner exit is already a failure, including when discovery found no tests.
- For runners `lcb` does not recognize, `tests_executed` is `null` and the empty-oracle check does not apply.

**May touch.** `scripts/lib/guard.py`, `scripts/lib/triage.py`, `scripts/lib/policy.py`, `schemas/verify_receipt.schema.json`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `test_u5_oracle.py`.

### P0.U10 Count executed tests from a JUnit report

**Contract.** Replaces the stdout parsing from U5 for pytest commands, because test code controls stdout (`-s -p no:terminal` plus a printed summary line fakes the count).
- `verify` appends `--junitxml=<path>` with a fresh temporary file outside the repository and computes `tests_executed` from that report: test cases that were neither skipped nor xfail-not-run, summed over all suites (`tests - skipped` per suite). Stdout is not used for the count.
- If the report is missing or cannot be parsed, the run fails closed: exit 3, receipt `passed: false` (`empty_oracle` when the command itself exited 0).
- `guard --mode ci --run-verify` counts the same way, and `locked_tests_not_run` (U7) uses the same report.

**May touch.** `scripts/lib/guard.py`, `scripts/lib/policy.py`, a new `scripts/lib/junit.py`, `schemas/verify_receipt.schema.json`, `scripts/lib/README.md`, `docs/FOLLOWUPS.md` (update the entries this unit resolves), `tests/unit/`.

**Acceptance.** `test_u10_junit_count.py`.

### P0.U6 Human approval replaces `--allow-public-api`

**Contract.**
- When a policy exists, `--allow-public-api` no longer lifts any stop criterion (keep the flag for legacy repos without a policy).
- A stop result includes `"approval_request": {"id": "<hex, >=16 chars>", "message": "lcb-approve <id>"}`.
- `triage --approval <tag>` and `scope release --approval <tag>` accept only a tag that verifies against the policy's `approvers` and whose message's first line is `lcb-approve <id>` for the current request; anything else exits 3 with `approval_invalid` and leaves the scope unchanged.
- A valid approval lifts `stop_for_human` and lets hooks write the approved targets even when they match `protected_paths`. Hooks re-verify the tag on every such decision, so a deleted or moved tag revokes the permission.

**May touch.** `scripts/lib/triage.py`, `scripts/lib/guard.py`, `scripts/lib/policy.py`, a new `scripts/lib/approval.py`, schemas, `skills/lcb-triage-gate/SKILL.md`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `test_u6_approval.py`.

### P0.U7 CI mode enforces the policy

**Contract.** `guard --mode ci --base-ref <sha> [--run-verify]` reads the policy from `<sha>` and reports violations for the diff `<sha>..HEAD`:
- `locked_test_modified` for changed files matching base `locked_tests`, or reached at the base through a symlink that matches them (`via` names the link);
- `protected_path_modified` for changed files matching base `protected_paths`;
- `policy_modified` when `.lcb-policy.json` changed;
- `verify_failed` when `--run-verify` is given and any `ci_commands` entry exits non-zero or is an empty oracle per U5.
- `locked_tests_not_run` when `--run-verify` is given and some file matching base `locked_tests` has no executed (non-skipped) test case in the pytest runs of `ci_commands`, for example because a `conftest.py` hook or `-k` deselected it. Collect results with pytest's `--junitxml` and parse them with the stdlib. If `locked_tests` is non-empty and no `ci_commands` entry runs pytest, report it as well.

Any violation exits 3. With `--run-verify`, a `ci_commands` entry that installs packages (pip `install`/`download`/`wheel`, `uv pip install|sync`, `uv sync`, `uv add`) must be the self-install `<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e] <dir in the checkout>`; otherwise no entry runs and each offending entry is reported as `ci_install_not_isolated` (P13.U4). The shipped workflow `adapters/github-actions/lcb-guard.yml` passes `--run-verify` and no longer passes `--no-require-verify`.

**May touch.** `scripts/lib/guard.py`, `scripts/lib/policy.py`, `scripts/lib/junit.py`, `adapters/github-actions/lcb-guard.yml`, `schemas/guard_result.schema.json`, `scripts/lib/README.md`, `SUPPORT.md`, `tests/unit/`.

**Acceptance.** `test_u7_ci.py`.

**Amendment (TD-06, 2026-12-12).** In the no-scope CI fallback (`_evaluate_ci_without_scope`), the non-test
file cap does not count untracked generated setuptools metadata: a regular file directly inside a named
`<pkg>.egg-info/` directory (root or `src/` layout) whose sibling set is exactly `egg_info`'s conventional
writers (`PKG-INFO` present, all names from `PKG-INFO`, `SOURCES.txt`, `dependency_links.txt`,
`eager_resources.txt`, `entry_points.txt`, `namespace_packages.txt`, `requires.txt`, `top_level.txt`,
`zip-safe`, `not-zip-safe`). A `pip install -e .` step leaves such directories untracked and unignored, so
counting them tripped the cap without any project change (docs/FOLLOWUPS.md, P0.U7 re-review D). Only git's
untracked list is consulted, and only a path with no committed, staged or unstaged change is exempt (a
staged `git rm --cached` also leaves the path untracked, yet still counts): nested paths, symlinks,
arbitrary untracked `.py` files, every other untracked file and any tracked change to an identically
named path still count. The raw change
inventory is unchanged: `changed_files`, `nontest_files`, `nontest_count`, the tree hash and the receipt
freshness checks still see the metadata, and every mode with a scope, and every other guard mode, is
unchanged.

### P0.U8 No false blocks; every deny says what to do next

**Contract.**
- `QUIRKS.md` at the repo root is writable while a scope is active (unless the lane is `stop_for_human`).
- New `goldfish pack` writes `.lcb/goldfish_bundle.json`, valid against new `schemas/goldfish_bundle.schema.json`, whose `required` includes `schema_version`, `base_ref`, `diff_paths`, `scope`. `diff_paths` lists files changed relative to the scope's `base_ref`, including uncommitted ones. The bundle holds no conversation text.
- Every skill that mentions `goldfish_bundle` tells the agent to run `goldfish pack` instead of writing the file.
- `verify` does not count untracked `__pycache__/`, `.pytest_cache/`, `.ruff_cache/` or `.mypy_cache/` as tree mutation.
- Every hook deny reason contains `Next:` followed by the action that resolves it (for example: `Next: add the path with lcb.py triage --allowed-paths, or record it in docs/FOLLOWUPS.md`).
- Every shipped `adapters/*/hooks/hooks.json` matcher covers every file-editing tool the guard handles, including `MultiEdit`.

**May touch.** `scripts/lib/guard.py`, a new `scripts/lib/goldfish.py`, `adapters/*/hooks/hooks.json`, `adapters/opencode/index.mjs`, `scripts/lcb.py`, `scripts/lib/git_ops.py`, `schemas/goldfish_bundle.schema.json`, `skills/*/SKILL.md` (stay within word budgets), `scripts/lib/README.md`, `README.md`, `tests/unit/`.

**Acceptance.** `test_u8_false_blocks.py`.

### P0.U11 Scope state survives deletion and replacement

**Contract.** Applies when a policy exists, in every lane.
- A writing `triage` also records the active scope under `<git-dir>/lcb/` (`git rev-parse --absolute-git-dir`), including a copy of the scope. `scope release` (with or without `--approval`) clears that record.
- While the record exists, a missing, unreadable or replaced `.lcb/scope.json` (content differs from the recorded copy) is treated as `stop_for_human`: every PreToolUse hook mode denies writes, and every Stop hook mode blocks with a `Next:` hint that names `lcb.py scope release --approval <tag>` as the way out. Approval for that release is computed from the recorded copy.
- Every PreToolUse hook mode denies shell commands that would delete, move, truncate, overwrite or symlink anything under `.lcb/` or `<git-dir>/lcb/`, including `find ... -delete`, `find ... -exec rm`, `ln -sf`, and `git clean` that would remove `.lcb/` (denying every `git clean` while a scope is active is acceptable).
- `lcb` never follows a symlink when it writes its own state files (`.lcb/*`, `<git-dir>/lcb/*`); it refuses instead.

**May touch.** `scripts/lib/guard.py`, `scripts/lib/triage.py`, `scripts/lib/git_ops.py`, `scripts/lib/approval.py`, `adapters/opencode/index.mjs`, `scripts/lib/README.md`, `docs/FOLLOWUPS.md` (update the entries this unit resolves), `tests/unit/`.

**Acceptance.** `test_u11_scope_tamper.py`.

## Known limits of phase 0

- Local hooks are a convenience layer; `guard --mode ci` on the PR base commit is the authoritative check.
- Shell-write detection in hooks stays heuristic; a determined script can still write files. CI catches the result.
- The `spec-frozen` tag protects the spec only as far as the agent cannot move tags; `.claude/settings.json` denies `git tag` and `git update-ref`, and the human checks the tag before merging.
- The CI oracle executes code from the PR. Tampering from inside the pytest process (`conftest.py`, monkeypatching, a planted `-p` plugin) is caught only by human review of test-infrastructure changes.
- Local scope state is only as durable as `.lcb/` and `<git-dir>/lcb/`; an obfuscated shell command can still remove both. CI does not see scopes; moving stop criteria into CI is phase-1 work.
