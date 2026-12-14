# P13.U4 — One supported way to install the change's own package in CI

**Closes.** `docs/FOLLOWUPS.md` line 24 (P0.U7 re-review D: the workflow installs the base `requirements-dev.txt` from `$RUNNER_TEMP`, so nested `-r`/`-c` lines and relative entries resolve there, and "a repo that needs its own package installed for tests has no supported way yet"). Line references identify `12e40f4`.

**Dependencies.** None. Touches `scripts/lib/ci_guard.py:_run_ci_commands` only (plus its schema and docs); disjoint from P13.U5 and P13.U6.

## Problem

Half of line 24 is already fixed. Since `fe7c99d` ("install base requirements from a real base working tree, not git archive") the install step of `adapters/github-actions/lcb-guard.yml` fetches the base commit into `mktemp -d "$RUNNER_TEMP/lcb-base-src.XXXXXX"`, checks it out detached and runs `"$LCB_PY" -I -m pip install -r requirements-dev.txt` there, so nested `-r`/`-c` files (even `export-ignore`d ones) and a relative `-e .` resolve inside that base tree (`tests/unit/test_ci_base_install.py`). Installing from the base copy is deliberate: the change under review must not choose what is installed (P0.U7 workflow comment; `docs/specs/phase-1.md` "CI install-step code (B1.2)").

What remains:

1. **The base's `-e .` installs the base copy.** `tests/unit/test_ci_base_install.py::test_install_step_installs_export_ignored_base_requirements_from_a_real_base_tree` pins that the interpreter then imports the *base* value. For a src-layout project (`src/<pkg>`, nothing but the install puts it on `sys.path`) the policy's `ci_commands` therefore run the change's tests against the base's package, not the change's: a change that breaks the package passes its locked tests. (Inferred from that pinned import and the workflow's step order; not measured end to end through the workflow in this draft.) A flat layout run as `python -m pytest` happens to get the change's copy because `sys.path[0]` is the checkout. Nothing tells the two apart.
2. **No supported way to install the change's own package.** A base-policy `ci_commands` entry such as `["python", "-m", "pip", "install", "-e", "."]` runs today (`scripts/lib/ci_guard.py:_run_ci_commands`, `ci_guard.py:765`, runs every entry in order, and a non-pytest entry only needs exit `0`). But it lets the change choose what is installed after all: pip reads the change's `pyproject.toml`, so a new `dependencies` or `build-system.requires` entry is fetched and run; `-r requirements-dev.txt` reads the change's copy; `--find-links wheels` installs the change's wheels; and `python -m pip` without `-I` imports a repo-root `pip/` from the checkout (`sys.path[0]`; the workflow already guards its own install against exactly that, `tests/unit/test_ci_workflow.py::test_a_repo_root_pip_module_cannot_take_over_the_oracle`). lcb accepts all of these silently.

## Contract

### 1. The supported self-install entry

A base-policy `ci_commands` entry of exactly this shape is the supported way to install the change's own package, and runs in its place in the order like any other entry (unchanged behavior):

```
<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e | --editable] <dir>
```

- `<python>` is any executable whose basename matches the existing `_PYTHON_EXE_RE` (`python`, `python3`, `python3.12`, an absolute path to one); `-I` must appear among the interpreter options before `-m pip` (other interpreter options are allowed, as `junit._python_m_pytest_args` already parses them).
- All three of `--no-deps`, `--no-index`, `--no-build-isolation` are present. Allowed extra options, each at most once: `-e`/`--editable`, `-q`/`--quiet`, `-v`/`--verbose`, `--no-input`, `--disable-pip-version-check`, `--no-cache-dir`. Nothing else (`-r`, `-c`, `-f`/`--find-links`, `-i`/`--index-url`, `--extra-index-url`, `--pre`, `--target`, `--prefix`, `--root`, `--user`, `--config-settings`, `--`, ...).
- Exactly one target `<dir>`: `.` or a relative path of plain components (no `..`, not absolute, no `[extras]`, no `@`, no `://`, no `==`/version specifier, no `file:`), naming a directory inside the checkout. Whether the directory exists is not checked (pip fails the entry if it does not).

Together the flags mean the entry installs only the checkout's own tree, fetches nothing (no dependencies, no build requirements, no index), and builds with the backend the base-listed `requirements-dev.txt` already installed. The change still controls *how its own tree builds* (an in-tree backend or `setup.py` runs), which is code from the change running in CI like its tests do (Known limits).

### 2. Every other installer entry is refused before any entry runs

With `--run-verify` and a base policy, `_run_ci_commands` first checks every `ci_commands` entry. An entry is an *installer entry* when, after an optional `uv` prefix as `junit.uv_run_command` already parses it:

- its executable basename is `pip`, `pip3` or `pip3.<n>` and its first non-option argument is `install`, `download` or `wheel`; or
- it is `<python> [options] -m pip` (also `-mpip`) followed by `install`, `download` or `wheel`; or
- it is `uv pip install`, `uv pip sync`, `uv sync` or `uv add`.

`uv run ...` (which may sync the project environment) is **not** an installer entry here (frozen `tests/acceptance/phase1/test_u5_runners.py::test_ci_with_uv_runs_locked_tests` runs `uv run pytest` in `ci_commands` and expects exit `0`; owner decision 5).

If any installer entry is not the supported shape of section 1:

- no `ci_commands` entry runs (not even the ones before it);
- one violation per offending entry, in policy order: `{"code": "ci_install_not_isolated", "message": ..., "path": null, "cmd": <the entry>, "reason": <one of "not_isolated_mode", "missing_flags", "option_not_allowed", "target_not_in_checkout", "not_a_directory_target", "not_pip">, "missing_flags": [...]}`; the message names the entry and ends with `Next: a human replaces it in a reviewed commit with \`<python> -I -m pip install --no-deps --no-index --no-build-isolation -e .\` and lists the dependencies in requirements-dev.txt at the base.`;
- `ci_commands` in the output is `{"skipped": "ci_install_not_isolated"}` and `tests_executed` is absent (as in the existing `{"skipped": "no_policy"}` case);
- exit `3`, as for every CI violation. Path violations computed before (`protected_path_modified`, `policy_modified`, approvals) are reported as today.

**New reason code `ci_install_not_isolated`.** No existing code fits: `verify_failed` says an entry *ran* and failed (its result carries an integer `exit_code`, required by `schemas/guard_result.schema.json`), and `invalid_policy` is a CLI error (exit `2`) raised for every mode that reads the policy (hooks, `sandbox-profile`), which would be far wider than a CI-only rule about what CI installs. `schemas/guard_result.schema.json`: the `skipped` const becomes `enum: ["no_policy", "ci_install_not_isolated"]` (additive).

### 3. What does not change

- The shipped workflow keeps installing the base `requirements-dev.txt` from the real base tree, byte-identical (only its comment gains one line pointing at the supported entry). `tests/unit/test_ci_base_install.py` and `tests/unit/test_ci_workflow.py` stay as they are.
- Non-installer entries (`pip --version`, `pip list`, `pip check`, pytest, unittest, `uv run`) run exactly as today. Local `verify` (`verify_commands`) is unchanged.
- Without `--run-verify`, or without a base policy, nothing is checked.

## Compatibility

Byte-identical: every CI run whose base policy has no installer entry (all frozen acceptance tests: `grep` finds no `pip install`/`uv pip`/`uv sync` in any frozen `ci_commands`), every other mode, the workflow's install step. A repository whose base policy already runs `pip install -e .` (or any other installer entry) in `ci_commands` is refused from the first CI run after the upgrade, until a human rewrites the entry in a reviewed commit; this is the intended narrowing.

Frozen spec sentences amended:

- `docs/specs/phase-0.md` P0.U7 Contract: after "Any violation exits 3." add "With `--run-verify`, a `ci_commands` entry that installs packages (pip `install`/`download`/`wheel`, `uv pip install|sync`, `uv sync`, `uv add`) must be the self-install `<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e] <dir in the checkout>`; otherwise no entry runs and each offending entry is reported as `ci_install_not_isolated` (P13.U4)."
- `docs/specs/phase-1.md` "Deliberately not in phase 1": "**CI install-step code** (B1.2): needs an install that runs no third-party code, or a separate job. Later." becomes "... Later. The change's own package is installed only by the base policy's isolated self-install entry, which fetches nothing (P13.U4); its build still runs the change's code."

## May touch

`scripts/lib/ci_guard.py` (`_run_ci_commands` preflight and a new `_installer_problem(argv, root)`; net `<= +90` lines), `scripts/lib/junit.py` (only to export the existing `_python_m_pytest_args`/`uv_run_command` helpers if needed, no behavior change), `schemas/guard_result.schema.json` (the `skipped` enum), `adapters/github-actions/lcb-guard.yml` (comment only), `adapters/README.md` and `SUPPORT.md` (one paragraph: installing your own package in CI; the base `-e .` installs the base copy), `scripts/lib/README.md` (CI bullet, word-neutral within its frozen pin), `docs/FOLLOWUPS.md` (resolve line 24), new `tests/unit/test_ci_installer_entries.py`. Not touched: `scripts/lib/policy.py` (no new policy key, no validation change), the workflow's `run:` blocks.

## Acceptance

`tests/acceptance/phase13/test_u4_ci_self_install.py` (staged at `docs/drafts/phase13-debt/acceptance/`), 26 items. Installer shapes use stand-in executables that only append their argv to a log (nothing is installed); the end-to-end case runs a real offline pip in a module-scoped throwaway venv with the stdlib-only PEP 660 backend of `tests/unit/test_ci_base_install.py`.

| Group | Items | Checks |
|---|---:|---|
| Refused shapes (RED) | 17 | `pip install -e .`; each of the three flags missing; no `-I`; `-r`, `-c`, `--find-links`; `../sibling`, absolute dir, a requirement name, `.[test]`, two targets; bare `pip`, `pip3 -r`; `uv pip install`, `uv sync`. Each: exit `3`, exactly one `ci_install_not_isolated` with `cmd` = the entry and `Next:`, `ci_commands == {"skipped": ...}`, no `tests_executed`, the log empty (neither the entry nor a later probe entry ran) |
| Every offender reported (RED) | 1 | two bad entries around a pytest entry: both reported in order, nothing ran |
| Supported entry (control) | 5 | `-e .`, `.`, `-q --editable ./pkg`, `pkg`, quiet flags: exit `0`, both entries ran in order, argv logged once, `tests_executed == 1` |
| Non-installers untouched (control) | 1 | `-m pip --version`, `pip list`, `pip check` run |
| End to end (control) | 2 | src layout, real pip: benign change exit `0`; a change that breaks the package fails its locked test (`verify_failed`), proving the tests import the checkout under review |

## RED evidence

Measured on 2026-12-14 in a scratch copy of the clone at `12e40f4`, test file copied to `tests/acceptance/phase13/`:

- Python 3.14 (`.venv`): `18 failed, 8 passed in 129.81s`. Every RED item fails for the missing refusal, not a test bug: the run is accepted, `AssertionError: {'schema_version': '1.0', 'ok': True, 'mode': 'ci', 'violations': [], ...}` / `assert 0 == 3` (all 17 refused shapes and `test_every_offending_entry_is_reported`). All 8 controls pass (5 supported shapes, non-installers, both end-to-end cases).
- Python 3.11 (`/var/tmp/lcb-glm-py311/bin/python`): the same 18 failures with the same message, the same 8 passes.
- Two test bugs were found and fixed while drafting (recorded so the freeze does not reintroduce them): CI already prepends `-X pycache_prefix=<dir>` to every `<python>` entry (`ci_guard._pycache_argv`, P1.U4), so the controls compare the logged argv without that pair; and the benign end-to-end change must differ from the base (`# benign` comment) or `git commit` has nothing to commit.
- Prototype check (throwaway, not part of the draft): a preflight `_installer_problem` in `_run_ci_commands` (about 50 lines) returning `{"skipped": "ci_install_not_isolated"}` and one violation per refused entry made the draft file 26/26 green; frozen `tests/acceptance/phase0/test_u7_ci.py`, `tests/acceptance/phase1/test_u5_runners.py` (incl. `uv run pytest` in `ci_commands`), `tests/acceptance/phase8/test_u4_ci_wave_cap.py`, `tests/acceptance/phase11/test_u1_scope_ci_and_tree_hash.py` and `tests/unit/test_ci_workflow.py`, `tests/unit/test_ci_base_install.py` stayed green (124 passed). The full suite was not run.

## Known limits

- The self-install still builds the change's tree: an in-tree backend or `setup.py` from the change runs during the entry, as the change's tests and `conftest.py` do in the next entry (FOLLOWUPS P0.U7 re-review C, B1.1). P13.U4 stops the change from *naming* packages to fetch; it does not sandbox the change's code.
- The base `requirements-dev.txt` may still list `-e .` or `./pkg`; that installs the base copy, and a later self-install entry replaces it with the change's. Without the self-install entry, a src-layout repository still tests the base copy (owner decision 6).
- Installer recognition is by argv shape. A shell wrapper (`sh -c "pip install ..."`), a script in the repository, `poetry`, `pdm`, `conda`, `pipx` or `python -m ensurepip` are not recognized; they come from the base policy, which a human reviewed.
- `uv run` without `--no-sync` may sync the project environment from the change's `pyproject.toml`/`uv.lock`; that is left as today (owner decision 5).
- pip reads `PIP_*` variables and pip config files; command-line options override them, and `--no-deps`/`--no-build-isolation` with a local directory leave nothing to fetch, but a `PIP_CONFIG_FILE` written by an earlier install hook is the same class as re-review C.

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. Where the supported self-install lives: (a) a base-policy `ci_commands` entry of the strict shape of Contract section 1; no new policy key, no workflow step.
2. Scope of the refusal: (a) preflight: one refused installer entry stops every `ci_commands` entry, and every offending entry is reported.
3. Reason code: (a) new `ci_install_not_isolated`; the `skipped` const of `schemas/guard_result.schema.json` becomes an enum.
4. Require `-I`: (a) `-I` is required before `-m pip`; `-P` is not accepted in this unit (a cheap later extension if users ask).
5. `uv run` syncing: (a) `uv run` is left alone (not an installer entry); requiring `--no-sync` is a separate later unit that amends frozen `test_ci_with_uv_runs_locked_tests`.
6. Base `requirements-dev.txt` local entries: (a) document only (`adapters/README.md`: a base `-e .` installs the base copy; use the self-install entry); no warning, no refusal.
