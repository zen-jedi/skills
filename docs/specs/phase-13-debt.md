# Phase 13 debt — units drawn from `docs/FOLLOWUPS.md`

Status: **frozen** (2026-12-14). Seven debt units, `P13.U4` to `P13.U10`, that
close `docs/FOLLOWUPS.md` lines 24, 68, 120, 28, 245, 252 and 123 in that
order (line numbers as of `12e40f4`). They are numbered in Phase 13 because the Stop hook
and CI run only `P<n>.U<k>` units; they are not F11 work. The rules of
`docs/specs/phase-13.md` and `CLAUDE.md` apply unchanged: one unit per session;
a unit is done when its acceptance file passes and the Stop hook is clean; then
one commit `feat(p13.uN): ...` that ticks its line in `docs/PROGRESS.md` under
`## Phase 13 debt (docs/specs/phase-13-debt.md)`. The units are independent and
may land in any order (`P13.U7`, `P13.U8` and `P13.U9` share
`scripts/lib/guard.py`, in different functions).

Each section below is normative. The full draft of each unit (problem with
measurements, RED evidence, known limits, the owner's decisions of 2026-12-14)
is `docs/drafts/phase13-debt/unit-u<k>.md`. The drafts are background, not
frozen: where a draft and this file differ, this file decides, and an
implementing session never edits the drafts. Sentences of earlier frozen specs that a unit
changes were amended by the freeze commit and carry the unit id. [P13.U11](phase-13-agy-stop.md) was frozen separately after the live Stop check.

## Units

### P13.U4 — One supported way to install the change's own package in CI

**Closes.** `docs/FOLLOWUPS.md` line 24 (P0.U7 re-review D).

**Contract.**

- **Supported self-install entry.** A base-policy `ci_commands` entry of
  exactly `<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e | --editable] <dir>`
  runs in its place in the order like any other entry (unchanged behaviour).
  `<python>` is any executable whose basename matches `_PYTHON_EXE_RE`
  (`python`, `python3`, `python3.12`, an absolute path to one); `-I` must be
  among the interpreter options before `-m pip` (other interpreter options are
  allowed, parsed as `junit._python_m_pytest_args` parses them; `-P` does not
  replace `-I`). All three of `--no-deps`, `--no-index`, `--no-build-isolation`
  are present. Allowed extra options, each at most once: `-e`/`--editable`,
  `-q`/`--quiet`, `-v`/`--verbose`, `--no-input`,
  `--disable-pip-version-check`, `--no-cache-dir`. Nothing else (`-r`, `-c`,
  `-f`/`--find-links`, `-i`/`--index-url`, `--extra-index-url`, `--pre`,
  `--target`, `--prefix`, `--root`, `--user`, `--config-settings`, `--`, ...).
  Exactly one target `<dir>`: `.` or a relative path of plain components (no
  `..`, not absolute, no `[extras]`, no `@`, no `://`, no `==`/version
  specifier, no `file:`) naming a directory inside the checkout; whether it
  exists is not checked (pip then fails the entry).
- **Installer entries (owner amendment, 2026-12-21).** With `--run-verify`
  and a base policy, check every `ci_commands` entry before the first one runs.
  Recognize `install`, `download`, `wheel` and `lock` as pip subcommands through
  the existing pip executables and Python modules, plus `-m pip.__pip-runner__`
  and `-m runpy pip`. Recognize `uv pip install`, `uv pip sync`, `uv sync`
  and `uv add` through the uv executable and `python -m uv`. Parse module
  and interpreter options at their real argument boundaries. An explicit
  installer inside a recognized `uv run` uses the same check, including
  module mode. Ordinary `uv run` and implicit environment synchronization
  stay unchanged. Unknown uv options remain outside this grammar.
  None of the additional forms qualifies for the self-install exception.
  Preserve direct isolated `-m pip` and its existing `pip.__main__` spelling.
  Regression coverage lives in `tests/unit/test_ci_installer_modules.py`.
- **Refusal.** If any installer entry is not the supported shape: no
  `ci_commands` entry runs (not even the ones before it); one violation per
  offending entry, in policy order,
  `{"code": "ci_install_not_isolated", "message": ..., "path": null, "cmd": <the entry>, "reason": <"not_isolated_mode" | "missing_flags" | "option_not_allowed" | "target_not_in_checkout" | "not_a_directory_target" | "not_pip">, "missing_flags": [...]}`;
  the message names the entry and ends with
  ``Next: a human replaces it in a reviewed commit with `<python> -I -m pip install --no-deps --no-index --no-build-isolation -e .` and lists the dependencies in requirements-dev.txt at the base.``;
  `ci_commands` in the output is `{"skipped": "ci_install_not_isolated"}` and
  `tests_executed` is absent; exit `3`. Path violations computed before
  (`protected_path_modified`, `policy_modified`, approvals) are reported as
  today.
- **New reason code** `ci_install_not_isolated`. In
  `schemas/guard_result.schema.json` the `skipped` const becomes
  `enum: ["no_policy", "ci_install_not_isolated"]` (additive).
- **Unchanged.** The workflow keeps installing the base `requirements-dev.txt`
  from the real base tree (its `run:` blocks byte-identical; its comment gains
  one line pointing at the supported entry). Non-installer entries
  (`pip --version`, `pip list`, `pip check`, pytest, unittest, `uv run`) run
  as today; local `verify` is unchanged; without `--run-verify` or without a
  base policy nothing is checked. A base `requirements-dev.txt` `-e .` still
  installs the base copy; `adapters/README.md` documents it and points at the
  self-install entry (no warning, no refusal).

**Compatibility.** Byte-identical: every CI run whose base policy has no
installer entry (no frozen acceptance `ci_commands` has one), every other mode,
the workflow's install step. A base policy that already runs `pip install -e .`
or any other installer entry in `ci_commands` is refused from the first CI run
after the upgrade until a human rewrites it: the intended narrowing. Amends
`docs/specs/phase-0.md` P0.U7 and `docs/specs/phase-1.md` "Deliberately not in
phase 1" (CI install-step code). No existing unit test changes
(`tests/unit/test_ci_base_install.py` and `tests/unit/test_ci_workflow.py` stay
as they are).

**May touch.** `scripts/lib/ci_guard.py` (only `_run_ci_commands`'s preflight,
the `skipped` handling in `_evaluate_ci_policy` and their imports; net `<= +12`
lines, and the file stays `<= 1030` lines), new `scripts/lib/ci_install.py`
(stdlib only, `<= 200` lines; it exposes `ci_install_violations(policy, root)`
and `installer_problem(argv, root)` and holds every helper of the installer
check), `scripts/lib/junit.py`
(only to export the existing `_python_m_pytest_args`/`uv_run_command` helpers,
no behaviour change), `schemas/guard_result.schema.json` (the `skipped` enum),
`adapters/github-actions/lcb-guard.yml` (comment only), `adapters/README.md`
and `SUPPORT.md` (one paragraph), `scripts/lib/README.md` (CI bullet,
word-neutral within its frozen pin), `docs/FOLLOWUPS.md` (resolve line 24),
`docs/PROGRESS.md`, new `tests/unit/test_ci_installer_entries.py`. Not touched:
`scripts/lib/policy.py`, the workflow's `run:` blocks.

**Acceptance.** `tests/acceptance/phase13/test_u4_ci_self_install.py` (26 tests)
and `tests/acceptance/phase13/test_u4_ci_install_module.py` (8 tests: the module,
its two entry points, `ci_guard.py` delegating to it, and both line caps).
Amended on the owner's decision of 2026-12-15 (the first implementation needed
net +271 lines in `ci_guard.py`); full detail:
`docs/drafts/phase13-debt/unit-u4-amendment.md`.

Full detail: `docs/drafts/phase13-debt/unit-u4.md`.

### P13.U5 — `sandbox-profile` refuses an interpreter the agent can edit

**Closes.** `docs/FOLLOWUPS.md` line 68 (P1.U3 security), and the interpreter
half of `docs/specs/phase-2.md` "Interpreter and environment outside the repo".

**Contract.** `sandbox-profile --harness claude` adds one check after the
existing `lcb_inside_repo`, `unsafe_lcb_path`, `unsafe_repo_path` and
`missing_policy` refusals and before it creates `.lcb/`, `<git-dir>/hooks` or
lcb's ref directories, so a refusal leaves the repository untouched. Paths are
compared after `os.path.realpath` on both sides; "inside" means equal to the
repository root or below it. The check uses the environment `sandbox-profile`
itself runs in. In order, the first hit refuses:

1. `PYTHONHOME` set, non-empty and inside the repository: source `pythonhome`.
2. `PYTHONPATH` set and non-empty, and any `os.pathsep`-separated entry is
   empty, relative, or inside the repository: source `pythonpath`.
3. `PATH` set and non-empty, and any of its `os.pathsep`-separated entries
   empty or relative: source `path_relative` (P13.U13; the session resolves
   commands against its own working directory, which lcb cannot know — the same
   rule as a relative `PYTHONPATH` entry). Then `python3` resolved with
   `shutil.which("python3")`. Not found: no further
   interpreter check (the profile is printed as today). Found: the found path
   (unresolved, absolute) inside the repository: source `path`; its realpath
   inside: source `realpath`. lcb never starts an interpreter that fails these
   two checks.
4. Otherwise lcb probes it once: `<python3> -S -c <fixed code>`, 10 s timeout,
   the caller's environment minus `git_ops.CRASH_HOOK_ENV` (P13.U17; the crash-hook
   variables are lcb's own test hook and no business of the probed interpreter),
   working directory `/`. The code imports only `sys`
   and `site` and prints a Python literal of `sys.prefix`, `sys.exec_prefix`,
   `site.getsitepackages()` and `site.getusersitepackages()`, read with
   `ast.literal_eval`. Non-zero exit, timeout or unreadable output: source
   `probe_failed` (fail closed). Then: `sys.prefix` or `sys.exec_prefix` inside:
   `prefix`; a site-packages dir inside: `site_packages`; the user site dir
   inside, existing or not: `user_site`; in each existing site dir
   (site-packages and user site), each `*.pth` file in sorted order, each line
   that is not blank, not a `#` comment and does not start with `import`
   followed by a space or tab, joined to the site dir (as `site.addpackage`
   does) and inside, existing or not: `pth`.

A refusal is exit `3`,
`{"ok": false, "code": "interpreter_inside_repo", "exit_code": 3, "error": <message>, "details": {"source": <source>, "path": <offending path or entry>, "python3": <found path or null>, "repo_root": <abs root>}}`.
The message names what was found and ends with `Next:` "start Claude Code (and
run `sandbox-profile`) with a `PATH` whose `python3` is outside the repository
(for example `/usr/bin` first, or deactivate the in-repo virtualenv), and with
no `PYTHONPATH`, `PYTHONHOME`, `PYTHONUSERBASE` or `.pth` entry inside it; then
run `sandbox-profile --harness claude` again." New reason code
`interpreter_inside_repo`; `lcb_inside_repo` keeps its meaning. When the check
passes, the profile is byte-identical to today's; `excludedCommands` keeps
`python3 <lcb> --repo <root>` (naming an absolute interpreter is left to a
later phase).

**Compatibility.** Byte-identical: every successful `sandbox-profile` output,
every existing refusal and its order, every hint prefix (`lcb_prefix`),
`excludedCommands`. No frozen test is expected to change; running the suite
with an in-repo `PYTHONPATH` (for example `PYTHONPATH=.`) makes the
`sandbox-profile` tests refuse, which is the refused environment. Amends
`docs/specs/phase-1.md` P1.U3 Contract and "Known limits of phase 1", and
`docs/specs/phase-2.md` "Interpreter and environment outside the repo". No
existing unit test changes (`tests/unit/test_sandbox.py` stays green because
the probe runs from `/`).

**May touch.** `scripts/lib/sandbox.py` (`build_profile_and_warnings`: one
call), new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,
`<= 150` after P13.U13 and P13.U17),
`adapters/claude/README.md` (one paragraph), `scripts/lib/README.md` (one
sentence on the sandbox bullet, word-neutral within its frozen pin),
`SUPPORT.md` (the known limit), `docs/FOLLOWUPS.md` (resolve line 68),
`docs/PROGRESS.md`, new `tests/unit/test_interpreter_check.py`. Not touched:
`lcb_prefix`, `EXCLUDED_SUBCOMMANDS`, any hook mode.

**Acceptance.** `tests/acceptance/phase13/test_u5_profile_interpreter.py` (10 tests).

Full detail: `docs/drafts/phase13-debt/unit-u5.md`.

### P13.U6 — lcb's git processes start from an allowlisted `GIT_*` environment

**Closes.** `docs/FOLLOWUPS.md` line 120 (P2.U2 review of 9567cbb), and line
119 (`GIT_NO_LAZY_FETCH` set with `setdefault`) as a side effect.

**Contract.**

- **`run_git`** builds the child environment in this order: (1) every
  `os.environ` variable whose name does not start with `GIT_`, unchanged;
  (2) from `os.environ`, only the `GIT_*` variables in `git_ops.GIT_ENV_ALLOW`:
  `GIT_CONFIG_GLOBAL`, `GIT_CONFIG_SYSTEM`, `GIT_CONFIG_NOSYSTEM`,
  `GIT_CEILING_DIRECTORIES`, `GIT_TRACE`, `GIT_AUTHOR_NAME`,
  `GIT_AUTHOR_EMAIL`, `GIT_AUTHOR_DATE`, `GIT_COMMITTER_NAME`,
  `GIT_COMMITTER_EMAIL`, `GIT_COMMITTER_DATE`; (3) `GIT_INDEX_FILE` from
  `os.environ` only in `guard --mode pre-commit`; (4) lcb's own values over
  everything above: `GIT_DIR`, `GIT_COMMON_DIR`, `GIT_WORK_TREE` from
  `git_dirs` (unless `env` names `GIT_DIR`, as today), `GIT_NO_LAZY_FETCH=1`
  (forced, no longer `setdefault`), `GIT_NO_REPLACE_OBJECTS=1` (now set by
  `run_git` itself); (5) the caller's explicit `env=` argument; (6)
  `GIT_GRAFT_ENV` set last and `GIT_ENV_UNSET` removed, exactly as today.
- **`approval.py:_verify_signature`** builds its `git verify-tag` environment
  the same way with its stricter allowlist: no `GIT_CONFIG_*` at all, no
  `GIT_INDEX_FILE` exception; it keeps `GIT_TRACE` and
  `GIT_CEILING_DIRECTORIES`, then forces `GIT_NO_LAZY_FETCH=1`,
  `GIT_NO_REPLACE_OBJECTS=1` and `GIT_GRAFT_ENV` as today.
  `project_spec.valid_ref` (`env={"LC_ALL": "C"}`) is unchanged.
- **Observable result.** The verdict of every `guard` mode, `triage`,
  `scope`, `verify`, `sandbox-profile` and `ci` with any non-allowlisted
  `GIT_*` variable in lcb's environment equals the verdict without it. No new
  reason code, exit code or output field.
- **`pre-commit` keeps git's hook contract.** In `guard --mode pre-commit`
  only, the caller's `GIT_INDEX_FILE` (any value) is passed to every `run_git`
  call; a relative value resolves against the repository top level.
- **Unchanged.** The environments of commands lcb runs for the human
  (`verify_commands`, `ci_commands`, `prove-test` commands, `run drive`
  verifiers); `scripts/lcb.py:main` and `guard._handle_guard` still put
  `GIT_NO_REPLACE_OBJECTS=1` into `os.environ`; `GIT_SAFETY_ARGS`,
  `check_commondir`, `check_shallow`, the `system_binary` lookup,
  `unsafe_git_config` and its allowlist; the signature of `run_git`.
  FOLLOWUPS line 118 stays open.

**Compatibility.** Byte-identical: every JSON output, exit code and reason code
when no non-allowlisted `GIT_*` variable is set; `GIT_GRAFT_ENV` and
`GIT_ENV_UNSET`; every frozen acceptance test (none sets a non-allowlisted
`GIT_*` variable for an lcb process). Amends two sentences of
`docs/specs/phase-3.md` ("Reconciling with phase 2" `run_git` list, "What lcb
reads from git") and one of `docs/specs/phase-2.md` ("Deliberately not in
phase 2"). Existing unit tests gain new cases only
(`tests/unit/test_git_ops.py`, `tests/unit/test_approval.py`).

**May touch.** `scripts/lib/git_ops.py` (`run_git`, new `GIT_ENV_ALLOW` and one
helper that builds the base environment; net `<= +25` lines),
`scripts/lib/approval.py` (`_verify_signature`, `_GIT_ENV_DROP`),
`scripts/lib/guard.py` (`_handle_guard`: the `pre-commit` index exception
only), `scripts/lib/README.md` (one sentence in the git-safety bullet,
word-neutral within its frozen pin), `docs/FOLLOWUPS.md` (resolve lines 119
and 120), `docs/PROGRESS.md`, `tests/unit/test_git_ops.py`,
`tests/unit/test_approval.py` (new cases only), new
`tests/unit/test_git_env_allowlist.py`. Not touched: `scripts/lcb.py`,
`ci_guard.py`, `prove_test.py`, `sandbox.py`.

**Acceptance.** `tests/acceptance/phase13/test_u6_git_env_allowlist.py` (7 tests).

Full detail: `docs/drafts/phase13-debt/unit-u6.md`.

### P13.U7 — A locked test that is a symlink also locks the file it points to

**Closes.** `docs/FOLLOWUPS.md` line 28 (P0.U7 re-review 2).

**Contract.**

- **Link closure.** For a commit `B` and a list of locked patterns, the link
  closure maps each repository path reached through a locked symlink to the
  locked link that reaches it. Start from each tree entry of `B`
  (`git ls-tree -r -z B`) with mode `120000` that matches a locked pattern
  (`triage._matches_glob`, unchanged). Resolve its link text as the OS would in
  a checkout of `B`: relative to the link's directory, `..` and `.` handled
  lexically, every symlink met on the way (final entry or directory component)
  followed through `B`'s tree, at most 40 links per chain. Every in-repository
  path met joins the closure: each intermediate link entry and the final
  target; a final target that is a tree covers that directory and every path
  below it. The closure is read from `B`'s tree only, never from the working
  tree.
- **Unresolved links.** A chain that leaves the repository, dangles, loops,
  exceeds 40 links or ends at a submodule is the new violation
  `locked_test_link_unresolved`: exit `3`, `path` = the locked link,
  `details.reason` one of `dangling`, `outside_repo`, `loop`,
  `too_many_links`, `submodule`. CI reports it; local `guard` reports the same
  code only in `cli` and the stop-hook modes, never in the pretool path. (Not
  exercised by the acceptance file.)
- **CI (`guard --mode ci`).** With `B` = the base commit and the base policy's
  `locked_tests`, a changed path (`_ci_changed_paths`, unchanged) that is in
  the closure and does not itself match `locked_tests` is reported as
  `{"code": "locked_test_modified", "path": "<changed path>", "via": "<locked link>", "message": "Locked test '<changed path>' changed since <ref>: it is the target of the locked symlink '<locked link>' (policy locked_tests: '<pattern>'). Next: restore it from the base commit (git checkout <base> -- <path>) and fix the code instead."}`,
  exit `3`. `via` is an additive key. A path that matches `locked_tests`
  directly keeps today's violation without `via` and is never reported twice.
  `apply_ci_approval` treats it like any other `locked_test_modified`.
  Unchanged: the run check (`_expected_locked_tests`,
  `_locked_test_violations`) and its result keys, the weakened-test audit,
  `tests_executed`.
- **Local guard under an active scope.** With `B` = the scope's
  `locked_tests_base_ref`, else its `base_ref`, and `scope.locked_test_paths`:
  every mode that runs `_evaluate_guard` (`cli`, `pre-commit`, `pre-push`, the
  stop hooks, `ci` with a scope) reports a path in `locked_scope_changed`
  (working-tree or committed since `B`, unchanged) that is in the closure as
  `locked_test_modified` with `path` and `via`, message "Locked
  characterization/repro test modified through the locked symlink '<link>':
  '<path>'"; exit `3`. `scope lock-tests --ref <sha>` refuses to move
  `locked_tests_base_ref` when a closure path differs between `B` and `<sha>`:
  exit `3` `scope_widening_blocked`, `details.changed_locked_files` lists it
  (with the directly locked files, sorted), `.lcb/scope.json` byte-identical.
  An unborn `B` has no tree, so the closure is empty.
- **Not in this unit.** ~~The pretool hooks do not deny writes to closure
  paths (the stop hook, `pre-commit`, `pre-push` and CI report them); one
  `docs/FOLLOWUPS.md` line records it.~~ (P13.U7 owner decision 2 deferred
  this, it did not reject it; P13.U16 closes it: the pretool hooks and the
  shell guard's write checks deny a write, rename or removal whose target
  is in the closure read from the locked base per call, at most one closure
  computation per hook call, with the unresolved links still out of the
  pretool path.)

**Compatibility.** Byte-identical: every result for a repository with no
locked symlink; the run check; `tests_executed`; CI's `changed_files`,
`test_audit` and approval payloads; local `out_of_scope`, cap and receipt
checks. Only adds refusals. Amends two sentences of `docs/specs/phase-0.md`
(P0.U7 and the policy file's `locked_tests`). No frozen acceptance assertion
and no unit test changes (`tests/unit/test_ci_policy.py` symlink cases keep
passing unchanged); `scripts/lib/README.md` unchanged.

**May touch.** `scripts/lib/scope_rules.py` (new `locked_link_closure`),
`scripts/lib/ci_guard.py` (`_ci_policy_violations`; `_evaluate_ci_policy`
passes the closure), `scripts/lib/guard.py` (`_evaluate_guard` locked loop,
`_locked_files_changed_between`), new `tests/unit/test_locked_link_closure.py`,
`docs/FOLLOWUPS.md` (resolve line 28; the pretool line), `docs/PROGRESS.md`.
Not touched: `scripts/lib/weakened_tests.py`, `scripts/lib/junit.py`, schemas,
`scripts/lib/README.md`, `skills/`.

**Acceptance.** `tests/acceptance/phase13/test_u7_locked_symlink_target.py` (12 tests).

Full detail: `docs/drafts/phase13-debt/unit-u7.md`.

### P13.U8 — Local `guard` checks locked-test coverage per test, not per file

**Closes.** `docs/FOLLOWUPS.md` line 245 (P11.U1 review).

**Contract.**

- **The receipt records executed node ids.** `verify` adds `executed_tests` to
  the receipt and to its stdout result: for a pytest run with a readable JUnit
  report, the sorted node ids of the executed (not skipped, not xfail) cases
  that `executed_test_files` accepts (the case's `file` is an existing
  repository `.py` file and its `classname` is that file's module or a class in
  it). Node id `<file>::<classes>::<name>`: `<classes>` is the classname
  without the `<module>.` prefix, `.` replaced by `::` (empty, and its `::`
  omitted, for a module-level test); `<name>` keeps its parameters
  (`tests/test_app.py::test_g[1]`). `null` whenever `executed_test_files` is
  `null`. It comes from lcb's own JUnit report (`verify_report_args`), with the
  forgery limit of FOLLOWUPS line 246. `schemas/verify_receipt.schema.json`
  gains the optional `executed_tests` (`type: ["array", "null"]`, items
  strings); `schema_version` stays `1.0`.
- **`oracle_problem` requires every statically listed locked test.** Under an
  active scope with no `verification_cmd`, after today's two rules (counted
  tests, every locked file in `executed_test_files`): let `B` be the scope's
  `locked_tests_base_ref`, else `base_ref`. For each file `F` from
  `locked_files` that ends in `.py` and is a regular blob in `B`'s tree, list
  its tests with `ci_guard._static_tests(<F at B>, python_classes, python_functions)`,
  the patterns from `junit.base_pytest_patterns(root, B)`; a base copy that
  `ci_guard._module_disables_collection` exempts lists nothing. Every listed
  `(classes, func)` needs an id `i` in `executed_tests` with
  `junit.node_id_is(i, junit.node_id_for(F, classes, func))` (any parametrized
  instance counts). A missing one is `stale_or_missing_verify_receipt` (exit
  `3`, `verify_fresh: false`) whose message names the missing node ids (the
  first five, then "and N more") and keeps today's `Next:` text for `.py`
  locks. A receipt without the `executed_tests` key counts as having executed
  none.
- **Unchanged.** `scope.verification_cmd` set (the command match alone
  decides), the `tests_executed >= 1` rule, the per-file rule (checked first,
  with its message), non-`.py` locks, `locked_files` selection,
  `PytestConfigError` handling, every `verify` exit code.

**Compatibility.** Byte-identical: `guard` results under a scope with a
`verification_cmd`, with no scope, or with no locked `.py` file that
`_static_tests` lists from; `verify` exit codes and every existing receipt
field. Additive: `executed_tests`. Only adds refusals. Amends two sentences of
`docs/specs/phase-11.md` (P11.U1 and its results-table row) and one of
`docs/specs/phase-0.md` (P0.U9). No frozen acceptance assertion changes.
Unit tests whose pinned behaviour changes, no assertion deleted: the
hand-built receipts in `tests/unit/test_scope_rules.py` at lines 182 and 415,
and 552 if its locked set still holds a listable `.py` file, gain the matching
`executed_tests`. `scripts/lib/README.md` `Scope lock` bullet: "covering every
locked file" becomes "covering every listed locked test" (8,263 to 8,264
words, under its pin).

**May touch.** `scripts/lib/scope_rules.py` (`oracle_problem`, new
`executed_node_ids` beside `executed_test_files`), `scripts/lib/guard.py`
(`run_verification`: one receipt field), `schemas/verify_receipt.schema.json`
(one optional property), `scripts/lib/README.md` (the one phrase above),
`tests/unit/test_scope_rules.py` (the receipts above plus new cases),
`docs/FOLLOWUPS.md` (resolve line 245), `docs/PROGRESS.md`. Not touched:
`scripts/lib/ci_guard.py` (imported, not edited), `scripts/lib/junit.py`,
`scripts/lib/triage.py`.

**Acceptance.** `tests/acceptance/phase13/test_u8_local_per_test_locked_coverage.py` (16 tests).

Full detail: `docs/drafts/phase13-debt/unit-u8.md`.

### P13.U9 — A file path triage writes into `allowed_paths` admits that file only

**Closes.** `docs/FOLLOWUPS.md` line 252 (P11.U2).

**Contract.**

- **`literal_paths`.** When triage builds `allowed_paths` itself (no
  `--allowed-paths`, releasable lane), every file path it adds (a `--targets`
  value resolved as an existing file, a temporally coupled path, a matched
  test) whose normalized text contains `*`, `?` or `[` is also listed in the
  new scope field `literal_paths`: sorted, without duplicates, a subset of
  `allowed_paths`. The raw path stays in `allowed_paths` as today.
  `literal_paths` is written only when non-empty; it appears in
  `.lcb/scope.json`, in the `<git-dir>/lcb/` record and in `triage`'s stdout
  `scope` (`--dry-run` included), and `scope lock-tests` and the other scope
  rewriters keep it. Never literal: `--allowed-paths` values (they keep
  P11.U2's literal-or-class reading even when they name an existing file),
  glob targets, directory targets (`<dir>/**`).
  `schemas/scope.schema.json` gains the optional `literal_paths` (array of
  strings, `minLength: 1`). `scope_rules.validate_scope` refuses a present
  `literal_paths` that is not a list of strings: exit `2` `invalid_scope`,
  `details: {"field": "literal_paths"}`. An entry not in `allowed_paths` has
  no effect.
- **A literal entry matches only itself.** One helper,
  `scope_rules.allowed_by_scope(rel, scope)`, replaces the two
  `any(_matches_glob(rel, pat) for pat in allowed_paths)` checks in `guard.py`
  (`rel` and its resolution in `_evaluate_guard`; the write target in
  `_check_proposed_write`). An entry listed in `literal_paths` matches `rel`
  when the normalized `rel` equals it or lies below it (`<entry>/...`), without
  consulting `_glob_to_regex` or the legacy class translation; every other
  entry matches through `_matches_glob`, unchanged. A sibling the literal entry
  used to admit is `out_of_scope` in `guard` (exit `3`) and the pretool hook
  denies writing it with the existing "Blocked write outside allowed_paths"
  reason; the target itself stays admitted. Triage's own coverage checks (the
  temporally coupled and matched-test additions, `_widening_patterns`) use the
  same helper.
- **Re-triage cannot turn a literal entry back into a glob.** In
  `_widening_patterns`, a new `allowed_paths` entry equal to an active-scope
  entry is covered only if the active scope does not list it in
  `literal_paths` or the new scope does too. A literal entry re-requested as a
  glob is widening: exit `3` `scope_widening_blocked`, the entry in
  `details.widening`, `.lcb/scope.json` byte-identical. Turning a glob entry
  into a literal one is narrowing and is accepted. A new entry listed in the
  new `literal_paths` counts as a glob-free file name for the existing
  coverage rule.

**Compatibility.** Byte-identical: every scope, `guard` result and hook
decision for targets, coupled paths and matched tests without `*`, `?` or `[`;
every `--allowed-paths` value; `protected_paths`, `locked_tests`,
`locked_test_paths` and `readonly_paths` matching; `_matches_glob` itself.
Scopes written before this unit keep today's reading until re-triaged. Only
narrows trust. Amends two sentences of `docs/specs/phase-11.md` (P11.U2 and
its results-table row). No frozen acceptance assertion changes
(`tests/acceptance/phase11/test_u2_globs_tests_fanin_ground.py` keeps passing;
`tests/unit/test_triage.py:585` pins the unchanged `_matches_glob`); unit
tests gain new cases only.

**May touch.** `scripts/lib/triage.py` (`_resolve_targets` return value, the
`allowed_paths` block of `_handle_triage`, `_widening_patterns`),
`scripts/lib/scope_rules.py` (`validate_scope`, new `allowed_by_scope`),
`scripts/lib/guard.py` (the two `allowed_paths` match sites only),
`schemas/scope.schema.json` (one optional property), `tests/unit/test_triage.py`
and `tests/unit/test_scope_rules.py` (new cases only), `docs/FOLLOWUPS.md`
(resolve line 252), `docs/PROGRESS.md`. Not touched: `_matches_glob`,
`_glob_to_regex`, `scripts/lib/policy.py`, `scripts/lib/driver_adapters.py`,
`scripts/lib/shell_guard.py`.

**Acceptance.** `tests/acceptance/phase13/test_u9_literal_target_paths.py` (10 tests).

Full detail: `docs/drafts/phase13-debt/unit-u9.md`.

### P13.U10 — A planted `pyvenv.cfg` no longer hides a path from `verify`'s tree walks

**Closes.** `docs/FOLLOWUPS.md` line 123 (P2.U3 review of c15a5ec).

**Contract.** Both walks, `git_ops.unstorable_in_tree` (the special-file walk
`verify` runs) and `ci_guard._sourceless_bytecode` (run by `verify` and by CI),
still skip `.git`, and the special-file walk still skips the root `.lcb/`.
Beyond that, a directory `D` met during either walk is skipped only when all
four hold:

1. `D` holds a regular file named `pyvenv.cfg` (unchanged test).
2. `git check-ignore` reports `D` itself as ignored; lcb sends the
   repo-relative name as `:(top)<D>`, as `git_ops._ignored` does; a `!` pattern
   re-includes `D`; git applies its own rules for directory patterns and
   ignored parents.
3. The matching pattern does not come from an untracked file in the work tree.
   Counted sources: a `.gitignore` that git tracks, `<git-dir>/info/exclude`,
   `core.excludesFile`. An untracked `.gitignore` (including one that ignores
   itself) does not count.
4. Git tracks no path under `D` (`git ls-files` under `D/` lists nothing).

Every other directory is walked, `pyvenv.cfg` or not. In a walked virtualenv,
the special-file walk still drops a FIFO or socket that `git check-ignore`
reports ignored (frozen P2.U3) and refuses the rest with exit `3`
`unstorable_path` (same `details.paths`, `violations`, message and `Next:`);
the sourceless-bytecode walk refuses a `.pyc` outside `__pycache__` like any
other (`verify` exit `3` `sourceless_bytecode` with `details.paths`, nothing
runs; CI one `sourceless_bytecode` violation per path); apart from the skip decision it asks git about
ignored files only for directories the walk cannot read (debt-w3's
fail-closed unreadable-directory rule, kept by P13.U14). A directory whose name is not
UTF-8 is never sent to git, so it is never skippable; paths under it are
reported through `_display_path` (`v\xff/pipe`). If `check-ignore` or
`ls-files` fails or returns fewer fields than expected, no directory is skipped
(fail closed). The sourceless-bytecode walk follows in-tree directory
symlinks (debt-w3) and takes its venv-skip decision on the repository path
where it meets the directory, so a non-ignored link to an ignored virtualenv
is walked and its `.pyc` reported (P13.U14); a link that resolves outside
the repository is never walked, and it is not reported either when its target
holds a `pyvenv.cfg`; the special-file walk never descends into a symlink.
No new reason code. When
neither walk refuses, `verify`'s receipt and JSON and CI's result are
byte-identical to today's; an ignored, untracked virtualenv (`.venv/` in a
tracked `.gitignore`) is skipped as today. A Python 3.13+ virtualenv ignored
only by its own `.venv/.gitignore` = `*` is walked; `SUPPORT.md` tells users to
add `.venv/` to `.gitignore`.

**Compatibility.** Amends `docs/specs/phase-2.md` P2.U3 (the `verify` walk
bullet); phase 1, P7.U4 and P8.U2 text stays true. No frozen acceptance
assertion changes (the committed `venv/` of
`tests/acceptance/phase8/test_u2_host_receipt.py` `planted_venv_home` is now
walked and nothing is refused). Unit test whose pinned behaviour changes:
`tests/unit/test_sandbox_placeholders.py:134`
`test_the_tree_walk_finds_what_git_never_lists` (a FIFO in a non-ignored
`.venv/` expected skipped) gets `.venv/` in its `.gitignore` and one assertion
that a non-ignored virtualenv is walked; the commit body lists it.
`tests/unit/test_fresh_bytecode.py:156` stays unchanged. Real projects: a
non-ignored in-tree virtualenv holding a vendored `.pyc` outside `__pycache__`
is now refused with `sourceless_bytecode`.

**May touch.** `scripts/lib/git_ops.py` (`unstorable_in_tree`, plus one new
private helper next to `_ignored` that both walks call),
`scripts/lib/ci_guard.py` (only `_sourceless_bytecode` and its import line),
`scripts/lib/README.md` (the two "virtualenvs with a `pyvenv.cfg`" sentences;
word-neutral), `SUPPORT.md` (one sentence), `tests/unit/test_sandbox_placeholders.py`
(the test named above), `tests/unit/test_fresh_bytecode.py` (new cases only),
`docs/FOLLOWUPS.md` (resolve line 123), `docs/PROGRESS.md`. Not touched:
`guard.py`, `host_verify.py`, `compute_tree_hash`, the schemas, `.gitignore`
handling anywhere else.

**Acceptance.** `tests/acceptance/phase13/test_u10_venv_skip.py` (12 tests).

Full detail: `docs/drafts/phase13-debt/unit-u10.md`.
