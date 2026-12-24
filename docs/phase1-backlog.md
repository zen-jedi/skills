# Phase 1 backlog

Built from `docs/FOLLOWUPS.md` as of 2026-12-02 (55 lines), grouped by theme. Each of the 52 open lines appears
here once, except the U5 wrapped-oracle line, which is split into its code part (B4.1) and its docs part (B7.3).
The 3 lines resolved in phase 0 are listed at the end and not carried; partly resolved lines carry only their
remainder. B8.1 is new.

Columns:

- **Source**: the unit that logged it, plus the review label from FOLLOWUPS where it has one.
- **Severity**: as recorded in FOLLOWUPS. Only some review findings carry one (`high`); `—` means none was
  recorded. Nothing has been re-rated here.
- **Fails**: **open** means a bad change gets through (allowed, or a check is skipped). **closed** means a good
  change is blocked, or the tool stops with an error. "CI backstop" means CI (`guard --mode ci`) reports the
  change even though the local check misses it.

## 1. OS-level sandbox

Gaps that parsing commands or checking files cannot close, because the attacker's code runs as the same user, in
the same process or environment as lcb.

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B1.1 | Code from the change that runs in the pytest process (test module, `conftest.py`, `-p` plugin) can skip a subset of locked tests while they stay reported, monkeypatch what they test, or find lcb's probe in `sys.modules`, read its nonce and write its output; a process left running by an earlier `ci_commands` entry can read the probe file or race a repo-root module of the probe's name. Only running the base commit's tests against the change in a separate process and sandbox closes it. | P0.U7 | — | open |
| B1.2 | Code that runs during the CI install step (build/install hooks of base-listed packages) runs as the runner user, who owns `~/.gitconfig`, `.git/` and the toolcache interpreter (passwordless sudo on hosted runners), so it can alter the interpreter, stdlib, git config (`core.attributesFile` changes what `git archive` extracts) or `git` that the guard then uses. Needs an install that runs no third-party code, or a separate job for the guard. | P0.U7 (re-review C) | — | open |
| B1.3 | Approval verification resolves `git`/`ssh-keygen` from system directories, but the rest of lcb runs `git` from `PATH`, so a fake `git` earlier on `PATH` defeats every local check. CI backstop (clean environment). | P0.U6 | — | open |
| B1.4 | Commands the hook cannot see into run unchecked: a script file (`bash x.sh`, `python3 x.py`), an interpreter one-liner that builds the path, or a wrapper not in the unwrap list. | P0.U11 (review) | — | open |
| B1.5 | When `repo_root` fails for the hook's `cwd` (broken or removed `.git`), every pretool mode allows. Direct ways to break `.git` are denied under a scope, but an unseen script (B1.4) can still do it; failing closed needs state kept outside the repo. Same class as B6.17. | P0.U11 (review, pre-existing) | — | open |

## 2. Stop criteria in CI

Local stop criteria (scope lock, `out_of_scope`, caps) live in `.lcb/` and `<git-dir>/lcb/`; CI does not see
scopes. Moving these criteria into CI closes the local-state items below.

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B2.1 | Deleting both `.lcb/scope.json` and the record under `<git-dir>/lcb/` with names the hook cannot see (`python3 -c "...rmtree('.g'+'it/l'+'cb')"`, or any script file) lifts the lock: no state is left to fail closed on. Same for deleting only the record that way and then rewriting the scope file. Spec "Known limits". | P0.U11 | — | open |
| B2.2 | A scope file without a record (hand-written, or from before U11) is enforced as before rather than treated as tampered, because unit tests pin hand-written scopes under a policy. Treating "policy + scope + no record" as a stop would close only the "delete record, then rewrite scope" case of B2.1. | P0.U11 | — | open |
| B2.3 | A guarded re-triage with `--base-ref HEAD` still moves the scope's `base_ref`, hiding earlier committed non-test edits from `out_of_scope` and `nontest_file_cap_exceeded`. CI on the PR base is the backstop. | P0.U9 | — | open |
| B2.4 | Without a scope the policy comes from HEAD, and HEAD-moving git commands (`reset`, `checkout <sha>`, `switch`, committing a policy removal via `update-index`) are not denied; blocking them would block normal branch work. CI on the PR base is authoritative. | P0.U3 | — | open |
| B2.5 | With `--run-verify` and no scope, the CI cap check (`_evaluate_ci_without_scope` → `_collect_working_changes`) counts untracked files, so install leftovers that are not gitignored (`*.egg-info`) can raise a false `nontest_file_cap_exceeded`; only `_ci_changed_paths` ignores them. | P0.U7 (re-review D) | — | closed |

## 3. Signed approval in CI

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B3.1 | The approval id binds only `base_ref` and targets, not the stop criteria, so one signature lifts every stop for that request, including `missing_oracle` and `mixed_tidy_and_fix`. Binding the criteria into the id would make the signature cover exactly what the human saw. | P0.U6 | — | open |
| B3.2 | A human-approved edit to a `protected_paths` file still shows as `protected_path_modified` in `guard --mode ci`. CI could accept an `lcb-approve` tag whose targets cover the change; today the human overrides at merge. | P0.U6 | — | closed |
| B3.3 | A human's own `.lcb-policy.json` change always shows as `policy_modified` and must be merged past the check (same shape as B3.2). | P0.U7 | — | closed |
| B3.4 | A stop created with `--base-ref X` (X not HEAD) cannot be lifted by `triage --approval`, since an approval applies only to a triage based on HEAD; the human must `scope release --approval` and sign a fresh request at HEAD. The stop output could say so (U8 "Next:" work). | P0.U6 | — | closed |

## 4. Test runners (uv/tox, custom test patterns)

Includes the places where lcb's static model of pytest collection disagrees with what pytest actually collects.

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B4.1 | The empty-oracle check recognizes only direct pytest argv; a wrapped command (`sh -c "pytest && ruff"`, `make test`, `uv run pytest`) records `tests_executed: null` and the check is skipped. With a policy such wrappers run only if `verify_commands` lists them (see B7.3). | P0.U5 | — | open |
| B4.2 | A wrapped runner (`uv run pytest`, `tox`) is not recognized as pytest in CI, and a locked test skipped on purpose still needs one executed test per locked file (spec), so `locked_tests_not_run` is permanent for those repos until pytest detection learns wrappers. | P0.U7 | — | closed |
| B4.3 | `locked_tests_not_run` checks only locked files named like pytest's default `python_files` (`test_*.py`, `*_test.py`) and tests named by default `python_functions`/`python_classes`; a base config with other patterns leaves those files unchecked. Reading those settings from the base commit's pytest config would close it. | P0.U7 | — | open |
| B4.4 | A locked class whose test methods are inherited from a class in another module shows as `locked_tests_not_run` even when it ran (pytest reports the base module as `file`). Same-file inheritance and tests `ast` cannot list fall back to one executed test from the file. | P0.U7 | — | closed |
| B4.5 | `_static_tests` lists tests pytest does not collect, which then show as `missing_tests`: a `Test*` class whose `__init__` is inherited from a base class, and `__test__: bool = False` written as an annotated assignment. | P0.U7 (re-review E) | — | closed |
| B4.6 | A locked `test_*.py` with no tests (empty, or helpers only) needs an executed test (literal contract), so it is `locked_tests_not_run` on every change until a human edits the policy; only a base copy with module-level `__test__ = False` is exempt. | P0.U7 (re-review 2) | — | closed |
| B4.7 | `split_node_id` cuts at the first `[`, so a locked path containing `[` (`<fixture>/tests/test_[gh].py`) never matches an executed test and is a false `locked_tests_not_run` when its tests cannot be listed. | P0.U7 (re-review 2) | — | closed |
| B4.8 | For a locked file whose tests `ast` cannot list, one executed test from the file is enough: deselecting some of them (two unittest classes not named `Test*`, `-k "not UserModelTests"`) is not detected, and with `--doctest-modules` a doctest item in the file counts. | P0.U7 (re-review 2) | — | open |
| B4.9 | A locked file that is a symlink is checked by its link text and must run a test, but the target that supplies its tests is not locked, so a change can cut the target down to one trivial test. | P0.U7 (re-review 2) | — | open |
| B4.10 | The base-copy `__test__ = False` exemption (`_sets_test_false`) matches any top-level falsy assignment, so a base file that later rebinds it (`__test__ = True`, `del __test__`, or a star import from an unlocked module that exports `__test__`) is exempt while pytest may still collect it. Exempt only when the last top-level binding is a falsy constant and no star import follows. | P0.U7 (final review L1) | — | open |
| B4.11 | pytest's `DoctestModule` ignores module `__test__`, so with `--doctest-modules` in the base `ci_commands`, doctests in a locked file exempted by its base `__test__ = False` are not checked. | P0.U7 (final review L2) | — | open |
| B4.12 | The workflow installs the base `requirements-dev.txt` from `$RUNNER_TEMP`, so nested `-r`/`-c` lines and relative entries (`-e .`, `./pkg`) resolve there and pip fails; a repo that needs its own package installed for tests has no supported way yet. | P0.U7 (re-review D) | — | closed |

## 5. Local proof that locked tests ran

`verify` runs locally and writes the receipt the Stop hook trusts; these are ways its result can differ from what
the tree's tests really do.

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B5.1 | `tests_executed` comes from a JUnit report lcb owns, but code in the pytest process can rewrite it at exit (`atexit`, `pytest_sessionfinish`) with `tests="1" skipped="0"`, since its path is in `sys.argv`. Deleting or corrupting it fails closed. Protecting `**/conftest.py` would not close it; counting tests in CI from the base commit's test files would. | P0.U5/U10 | — | open |
| B5.2 | The policy matches argv tokens, not the resolved executable or import path, so `PATH` (a fake `python3`), `PYTHONPATH`, or a repo-root `pytest.py` shadowing `-m pytest` can change what `verify` runs; only `PYTEST_ADDOPTS`/`PYTEST_PLUGINS` are dropped. CI backstops `PATH`/`PYTHONPATH` but not a repo-root `pytest.py`, which can write both lcb's JUnit report and the probe output. `python3 -P -m pytest` closes only the repo-root route (not `pythonpath` in the change's pytest config); `-I` makes U7's probe unloadable, so CI fails closed. | P0.U5 | — | open |
| B5.3 | `verify` trusts bytecode already in the tree: a `__pycache__/*.pyc` compiled from old code, with the source's mtime and size copied into its header, runs instead of the edited source, so a broken change can pass locally. A planted `.ruff_cache`/`.mypy_cache` entry can likewise suppress a finding. CI starts from a clean checkout. Fix: `PYTHONPYCACHEPREFIX=<fresh temp dir>` and `--no-cache` for ruff/mypy. | P0.U8 | — | open |

## 6. Shell-parsing gaps

The pretool hooks decide from the command text. Most of these are now handled in `_check_run_command` and its
helpers in `scripts/lib/guard.py`; see B8.1.

### Write-target and wrapper parsing

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B6.1 | `cp -t` / `install -t` / `--target-directory` targets are not parsed (`_extract_shell_write_targets` and the recursive-copy branch take the last positional), so `cp -t .l?b /tmp/f/scope.json` plus the same into `.g?t/l?b` writes a forged matching pair that `scope_state` accepts as a widened scope. | P0.U11 (review of bd13643) | high | open |
| B6.2 | `_archive_destination` checks only the extraction directory, so `tar -xPf` (absolute members, or `--transform`) and GNU `cpio -i` without `--no-absolute-filenames` can write both scope copies from a `-C /tmp` extraction. Deny `-P`/`--absolute-names`/`--transform` and cpio without `--no-absolute-filenames` under a scope. Not reproduced (fixture repo is under `/tmp`). | P0.U11 (review of bd13643) | high | open |
| B6.3 | Wrapper unwrapping misses shell options with values (`bash -o pipefail -c '...'`, `-O extglob`, `+o posix` read as a script file), non-shell `busybox` applets (`busybox rm -rf .l?b .g?t/l?b`), and wrappers under `xargs` (`xargs env rm -rf`, `xargs sh -c 'rm -rf "$@"' _`, since `_xargs_command` returns the wrapper name). Each is one allowed call that deletes both state copies. | P0.U11 (review of bd13643) | high | open |
| B6.4 | `env -C <dir>`/`--chdir` and `sudo -D <dir>` change the inner command's directory, but it is checked against the outer cwd, so `env -C .g?t rm -rf [sl][rc][cb]` (with `src/**` allowed) deletes `<git-dir>/lcb`. | P0.U11 (review of bd13643) | high | open |
| B6.5 | `time -o FILE` writes FILE unchecked (`_PREFIX_CMDS["time"]` skips `-o` as an option value), so `/usr/bin/time -o migrations/001.sql true` changes a protected file. Aimed at state files it is caught as tampering. | P0.U11 (review of bd13643) | — | open (protected paths); closed (state files) |
| B6.6 | The `git config core.bare/core.worktree` deny matches only the key on the command line; `git config include.path <file>` or `GIT_EDITOR=... git config --edit` can still set it, and a broken repo then makes every hook allow (B1.5). | P0.U11 (review of bd13643) | — | open |
| B6.7 | `_REDIRECT_RE` stops at whitespace, so after `mkdir 'QUIRKS.md '`, `echo x >> 'QUIRKS.md /../migrations/001.sql'` is checked as `QUIRKS.md` but writes the protected file; quoted redirect targets need shell-aware parsing. | P0.U8 (review) | — | open |
| B6.8 | Brace ranges (`{1..3}`) are not expanded; `{a,b}` lists are (`_brace_expand`, U11). | P0.U8 (review) | — | open |
| B6.9 | `find ... -delete/-exec rm` start points are checked only against LCB state (and the scope's stop lane), not against `allowed_paths`/protected paths, so `find migrations -delete` under a wide scope is allowed. CI backstop. | P0.U11 | — | open |
| B6.10 | Without an active scope, a write after a dynamic `cd $X` is denied only when its relative target matches part of a tracked protected file; creating a new file there (`cd "$X" && touch 002.sql`) is not caught. CI backstop. | P0.U3 | — | open |
| B6.11 | Shell directory targets are expanded to their tracked files for protected checks, so `cp x .` is denied in a repo whose root holds `.lcb-policy.json`; needs per-command target kinds (copy-into-dir vs delete-dir). | P0.U3 | — | closed |
| B6.12 | An approved protected target can be written by Write/Edit and shell redirects, but an inline script (`python -c "open('migrations/001.sql','w')"`) is still denied, because `inline_write_regex` cannot tell which path a script writes. | P0.U6 | — | closed |
| B6.13 | Under an active scope, a command that names `.lcb` or the git dir plus `lcb` must only read; `ls $(git rev-parse --git-dir)/lcb` or `cat .lcb/scope.json \| python3 -m json.tool` is denied. Also denied under any scope, some falsely: `xargs`/`parallel` with `rm/mv/ln/cp/rsync/tar/find`, every `git clean`, `git stash -u/-a`, `git worktree remove/move`, `git init`, `git config core.bare/core.worktree`, archive extraction or recursive copy into a directory above the state, destructive `find -L`, removal operands with `$`/`` ` ``/`~`, and writes inside the git dir. | P0.U11 | — | closed |

### Path resolution and hook input

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B6.14 | Write checks resolve symlinks but not hard links. `ln`'s destination is now a write target (U11), but a Write to a file that already has another link (`st_nlink > 1`) is not refused, so a protected file hard-linked earlier can be changed through an allowed path. CI reports the protected change. | P0.U8 (partly resolved in U11) | — | open |
| B6.15 | On a case-insensitive filesystem a Write to `QUIRKS.md` edits an existing `Quirks.md` even when that is out of scope or protected (glob matching is case-sensitive); same for any allowed path. Stop hook and CI flag it. | P0.U8 (review) | — | open |
| B6.16 | `goldfish pack` replaces a symlink at its output rather than refusing it like the other state writers (`git_ops.write_state_file`, U11). It does not write through the link, so nothing is overwritten; the behaviour is just inconsistent. | P0.U8 (remainder after U11) | — | neither |
| B6.17 | A hook payload whose `cwd` is not inside a git repository (deleted or misspelled directory) gets `allow` from every pretool mode. Falling back to `--repo` when `cwd` does not exist would close it. | P0.U8 | — | open |

## 7. Docs

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B7.1 | README "System Verification" should start with `python3 -m pip install -r requirements-dev.txt`. | P0.U1 | — | n/a |
| B7.2 | `adapters/README.md` still says the workflow runs `guard --mode ci --no-require-verify`. | P0.U7 | — | n/a |
| B7.3 | Skills that tell agents to combine tests and lint in one `verify` should say a wrapped command must be listed in `verify_commands` and skips the empty-oracle check (B4.1). | P0.U5 | — | n/a |

## 8. Other

### Refactoring

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B8.1 | Split the shell-command analysis out of `scripts/lib/guard.py` (3437 lines) into its own module under `scripts/lib/`. Candidates: `_GIT_VALUE_OPTS` through `_check_run_command` (about lines 1693–2566: git invocation parsing, `_extract_shell_write_targets`, `_strip_env_prefix`, `_brace_expand`, `find`/`xargs`/archive/copy handling, `_command_is_read_only`, `_unwrap_command`, the LCB-state and git-state denials), plus `_SHELL_SPLIT_RE`, `_REDIRECT_RE` and `_INLINE_LCB_WRITE_RE`. Behaviour must not change; the module stays stdlib-only. Unit tests reach this code through the CLI, not by importing it, so they should not need changes. Do it before section 6, since most of those items land in this code. | phase 1 (new) | — | n/a |

### Adapters and scope workflow

| ID | Item | Source | Severity | Fails |
|---|---|---|---|---|
| B8.2 | `adapters/zcode/hooks/hooks.json` matcher lacks `MultiEdit`, so Claude Code never sends MultiEdit to the hook that checks it. | P0.U3 | — | open |
| B8.3 | `adapters/opencode/index.mjs` runs the guard only when `.lcb/scope.json` or triage's record under `<git-dir>/lcb/` exists, so OpenCode never enforces a committed policy without a scope (U3 behaviour in the other harnesses). | P0.U8 (updated U11) | — | open |
| B8.4 | A re-triage that adds locked test paths keeps the old `locked_tests_base_ref`, so a test committed after it shows as `locked_test_modified` until `scope lock-tests --ref HEAD` re-pins. Re-pinning when the old locked files are unchanged would avoid the step. | P0.U9 | — | closed |
| B8.5 | `goldfish pack` needs an active scope (bundle `base_ref` and `scope` come from it), so `lcb-state-audit`, which can run without a scope, gets `missing_scope` and reports `GOLDFISH_UNAVAILABLE`; candidate chains go to the verifier separately. | P0.U8 | — | closed |

## Resolved in phase 0 (not carried)

- P0.U10: `junit.py` exposed only a total count; resolved in P0.U7 (`executed_cases`, probe plugin for node ids).
- P0.U8 (review, high): `ln -sf nothing .lcb/scope.json` / `find .lcb -name scope.json -delete` lifted the lock;
  resolved in P0.U11 (`ln`, `find -delete/-exec`, `unlink`, `git clean` parsed; record under `<git-dir>/lcb/`).
  Remaining unseen-deletion case is B2.1.
- P0.U11: `verify --receipt <path>` could write any repo path; resolved in the U11 review fix (state files only
  under `.lcb/`).
- P0.U8 symlinked receipt/scope writes: resolved in P0.U11 for `verify`, `triage`, `scope lock-tests`; the
  `goldfish pack` remainder is B6.16.

## Counts

| Theme | Items | Fail open | Fail closed | Other |
|---|---|---|---|---|
| 1. OS-level sandbox | 5 | 5 | 0 | 0 |
| 2. Stop criteria in CI | 5 | 4 | 1 | 0 |
| 3. Signed approval in CI | 4 | 1 | 3 | 0 |
| 4. Test runners | 12 | 6 | 6 | 0 |
| 5. Local proof that locked tests ran | 3 | 3 | 0 | 0 |
| 6. Shell-parsing gaps | 17 | 12 | 3 | 2 (B6.5 both, B6.16 neither) |
| 7. Docs | 3 | 0 | 0 | 3 |
| 8. Other | 5 | 2 | 2 | 1 (B8.1) |
| **Total** | **54** | **33** | **15** | **6** |

## Generated files

The [scope][output:.lcb/scope.json] schema describes this worktree output.

[output:.lcb/scope.json]: ../schemas/scope.schema.json
