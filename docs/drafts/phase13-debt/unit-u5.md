# P13.U5 — `sandbox-profile` refuses an interpreter the agent can edit

**Closes.** `docs/FOLLOWUPS.md` line 68 (P1.U3 security: `excludedCommands` names `python3` from `PATH`, so an in-repo virtualenv first on `PATH`, a `PYTHONPATH` entry or a `.pth`-loading site dir inside the repo lets the agent edit what the unsandboxed command loads). Also the "Interpreter and environment outside the repo" item of `docs/specs/phase-2.md` "Deliberately not in phase 2", for the interpreter half. Line references identify `12e40f4`.

**Dependencies.** None. Touches only `scripts/lib/sandbox.py:build_profile_and_warnings` and a new helper module; disjoint from P13.U4 and P13.U6.

## Problem

`scripts/lib/sandbox.py:build_profile_and_warnings` (`sandbox.py:778`) emits

```
"excludedCommands": ["python3 <abs lcb.py> --repo <abs root> triage *", "... scope *", "... run start *", "... run resume *"]
```

Claude Code runs a matching command outside the sandbox with the session's `PATH` and environment. `build_profile_and_warnings` refuses an `lcb.py` inside the repository (`lcb_inside_repo`, `sandbox.py:783`), but never looks at the `python3` that will run it. Everything that interpreter loads at start-up before lcb's own code is therefore unsandboxed code the agent may be able to edit:

- `python3` itself, when `PATH` puts an in-repo virtualenv first (`.venv/bin/python3`, the most common Python project layout), or a `python3` outside the repo is a symlink into it;
- the standard library and site-packages under `sys.prefix`/`sys.exec_prefix` (`PYTHONHOME`, or a virtualenv inside the repo);
- `PYTHONPATH` entries, which come before the standard library on `sys.path` (an in-repo `json.py` replaces lcb's `import json`); a relative or empty entry is resolved against the command's working directory, which in Claude Code is usually the repository;
- the user site (`site.getusersitepackages()`, moved by `PYTHONUSERBASE`), whose `.pth` files run at every start;
- `.pth` path lines in any site dir outside the repo that name an in-repo directory (an editable install of the project): such a directory is on `sys.path`, so a planted `sitecustomize.py`/`usercustomize.py` there runs at every start.

At `12e40f4` every one of these produces a normal profile (exit `0`).

## Contract

`sandbox-profile --harness claude` adds one check, after the existing `lcb_inside_repo`, `unsafe_lcb_path`, `unsafe_repo_path` and `missing_policy` refusals and **before** it creates `.lcb/`, `<git-dir>/hooks` or lcb's ref directories (so a refusal leaves the repository untouched, like the existing ones). Paths are compared after `os.path.realpath` on both sides; "inside" means equal to the repository root or below it. The check uses the environment `sandbox-profile` itself runs in, as the stand-in for the session's (see Known limits). In order, the first hit refuses:

1. `PYTHONHOME` set and non-empty and inside the repository: source `pythonhome`.
2. `PYTHONPATH` set and non-empty, and any of its `os.pathsep`-separated entries is empty, relative, or inside the repository: source `pythonpath`.
3. `python3` resolved with `shutil.which("python3")` on `PATH`. Not found: no further interpreter check (nothing can start; the profile is printed as today). Found:
   - the found path (unresolved, absolute) inside the repository: source `path`;
   - its realpath inside the repository: source `realpath`.
   No interpreter that fails these two checks is ever started by lcb.
4. Otherwise lcb probes it once: `<python3> -S -c <fixed code>` with a 10 s timeout, the caller's environment, and `/` as working directory (so `sys.path[0]` names no repository directory, and nothing is created: a temporary directory would be unusable under a `0777` umask, which the existing unit test `tests/unit/test_sandbox.py::test_lcb_dir_is_0755_even_when_the_umask_hides_it_from_its_owner` exercises; `-S` loads no site-packages, `.pth` or `sitecustomize`; `PYTHONPATH`/`PYTHONHOME` were cleared by 1 and 2). The code imports only `sys` and `site` and prints a Python literal of `sys.prefix`, `sys.exec_prefix`, `site.getsitepackages()` and `site.getusersitepackages()`, which lcb reads with `ast.literal_eval`. A non-zero exit, a timeout or unreadable output: source `probe_failed` (fails closed).
   - `sys.prefix` or `sys.exec_prefix` inside the repository: source `prefix`;
   - a site-packages dir inside the repository: source `site_packages`;
   - the user site dir inside the repository, whether or not it exists yet: source `user_site`;
   - in each site dir (site-packages and user site) that exists, each `*.pth` file in sorted order, each line that is not blank, not a `#` comment and does not start with `import` followed by a space or tab: the line joined to the site dir (as `site.addpackage` does) inside the repository, whether or not it exists: source `pth`.

A refusal is exit `3`, JSON `{"ok": false, "code": "interpreter_inside_repo", "exit_code": 3, "error": <message>, "details": {"source": <one of the sources above>, "path": <the offending path or entry>, "python3": <found path or null>, "repo_root": <abs root>}}`. The message names what was found and ends with `Next:` — "start Claude Code (and run `sandbox-profile`) with a `PATH` whose `python3` is outside the repository (for example `/usr/bin` first, or deactivate the in-repo virtualenv), and with no `PYTHONPATH`, `PYTHONHOME`, `PYTHONUSERBASE` or `.pth` entry inside it; then run `sandbox-profile --harness claude` again."

**New reason code `interpreter_inside_repo`.** `lcb_inside_repo` (`details: lcb, repo_root`) means the *script* is inside the repository and its documented fix is "install lcb elsewhere"; reusing it for the interpreter would give a wrong `Next:` and change the meaning of a frozen code that `tests/acceptance/phase1/test_u3_sandbox_profile.py::test_refuses_when_lcb_lives_inside_the_repo` pins. No other existing code fits.

When the check passes, the profile is byte-identical to today's (same `settings`, same `warnings`, same `excludedCommands` prefix `python3 <lcb> --repo <root>`).

## Compatibility

Byte-identical: the output of every successful `sandbox-profile` run; every existing refusal and its order (`lcb_inside_repo`, `unsafe_lcb_path`, `unsafe_repo_path`, `missing_policy` still win over the new one); every hint prefix (`lcb_prefix`); `excludedCommands`. Frozen acceptance tests that run `sandbox-profile` (phases 1, 2, 4, 6, 7, 8, 10, 11) run it with the test interpreter's `python3` outside their synthetic repositories and no `PYTHONPATH`, so they are unaffected; no frozen test is expected to change (to be confirmed by the implementer's full run). Developers who run the frozen suite with an in-repo `PYTHONPATH` (for example `PYTHONPATH=.`) will see those tests refuse: that environment is exactly the one this unit refuses.

Frozen spec sentences amended:

- `docs/specs/phase-1.md` P1.U3 Contract, after "Exit 3 with `lcb_inside_repo` when the running `lcb.py` is inside the target repository. An excluded command pointing at a script the agent can edit would let the agent run arbitrary code outside the sandbox." add: "Exit 3 with `interpreter_inside_repo` when the `python3` the excluded commands start can load code from inside the target repository: its path or realpath, `sys.prefix`/`sys.exec_prefix`, a site-packages or user-site dir, a `.pth` path line, or a `PYTHONPATH`/`PYTHONHOME` entry (a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5)."
- `docs/specs/phase-1.md` "Known limits of phase 1": "If `lcb` is installed somewhere the agent can write, the profile is refused." becomes "If `lcb`, or the `python3` that runs it, can load code from inside the repository, the profile is refused (`lcb_inside_repo`, `interpreter_inside_repo`); a `python3` the agent can write outside the repository is not detected."
- `docs/specs/phase-2.md` "Deliberately not in phase 2", "Interpreter and environment outside the repo": append "The interpreter half is closed by P13.U5; the environment variables a session passes at run time remain a live-check item."

## May touch

`scripts/lib/sandbox.py` (`build_profile_and_warnings`: one call), new `scripts/lib/interpreter_check.py` (stdlib only; `<= 140` lines), `adapters/claude/README.md` (one paragraph: in-repo virtualenvs and how to start Claude Code), `scripts/lib/README.md` (one sentence on the sandbox bullet, word-neutral within its frozen pin), `SUPPORT.md` (the known limit), `docs/FOLLOWUPS.md` (resolve line 68), new `tests/unit/test_interpreter_check.py`. Not touched: `lcb_prefix`, `EXCLUDED_SUBCOMMANDS`, any hook mode.

## Acceptance

`tests/acceptance/phase13/test_u5_profile_interpreter.py` (staged at `docs/drafts/phase13-debt/acceptance/`), 10 items. Stand-in interpreters are `#!/bin/sh` scripts that append to a marker file and `exec` the real interpreter, so the tests can tell whether lcb started one.

| Item | Checks |
|---|---|
| `test_refuses_a_python3_on_path_inside_the_repo` | `repo/.venv/bin` first on `PATH`: exit `3`, `interpreter_inside_repo`, `source: path`, `details.python3`, `Next:`, no `.lcb/`, the in-repo stand-in never started |
| `test_refuses_a_python3_that_resolves_into_the_repo` | `<tmp>/bin/python3 -> repo/tools/python3`: `source: realpath`, never started |
| `test_refuses_a_pythonpath_entry_the_agent_can_fill[absolute_inside\|relative\|empty_entry]` | `source: pythonpath` for `outside:repo/src`, `src`, `:outside` |
| `test_refuses_a_pythonhome_inside_the_repo` | `source: pythonhome` |
| `test_refuses_a_user_site_inside_the_repo` | `PYTHONUSERBASE=repo/.local` (not created): `source: user_site` |
| `test_refuses_a_pth_line_that_puts_a_repo_directory_on_sys_path` | pip-less venv outside the repo accepted (control); after an `__editable__.demo.pth` naming `repo/src` is added: `source: pth` |
| `test_an_interpreter_outside_the_repo_leaves_the_profile_unchanged` (control) | stand-in `python3` outside, `PYTHONPATH` outside: `settings` equal to the plain run, `excludedCommands` exact |
| `test_no_python3_on_path_is_not_a_refusal` (control) | `PATH` with no `python3`: exit `0` |

## RED evidence

Measured on 2026-12-14 in a scratch copy of the clone at `12e40f4`, test file copied to `tests/acceptance/phase13/`:

- Python 3.14 (`.venv`): `8 failed, 2 passed in 22.45s`. Every RED item fails because today's `sandbox-profile` prints the profile: `AssertionError: {'ok': True, 'settings': {'sandbox': {...}}, 'warnings': []}` / `assert 0 == 3` (both `python3` cases, the three `PYTHONPATH` forms, `PYTHONHOME`, the user site, the `.pth` line; in the `.pth` test the no-`.pth` control half passes first). Both controls pass.
- Python 3.11 (`/var/tmp/lcb-glm-py311/bin/python`): the same 8 failures, the same 2 passes.
- One test bug was found and fixed while drafting: `PYTHONHOME` pointing at a missing directory also stops lcb's *own* interpreter (`rc 1`, no JSON), so that case starts lcb with `-E -B` (lcb still reads `os.environ`).
- Prototype check (throwaway): a ~70-line `interpreter_check.check(root)` called just before `_ensure_lcb_dir` made the draft file 10/10 green, and frozen `tests/acceptance/phase1/test_u3_sandbox_profile.py`, phase2 `test_u1_glob_expansion.py`, `test_u4_lcb_dir.py`, phase4 `test_u1_scope_placeholders.py`, phase6 `test_u1_profile_and_refs.py`, `test_u8_profile_placeholders.py`, phase7 `test_u5_ref_storage_read.py`, phase11 `test_u2_globs_tests_fanin_ground.py` stayed green. The first prototype probed from a fresh temporary directory and failed two cases of `tests/unit/test_sandbox.py` (umask `0777`, swapped `mkdir`): hence the contract's working directory `/`; with it, `tests/unit/test_sandbox.py` plus the draft file passed (120 passed). The full suite was not run.

## Known limits

- The check uses `sandbox-profile`'s own environment as the stand-in for the Claude Code session's. A session started from another shell (another `PATH`, an activated in-repo virtualenv, a `PYTHONPATH`) is not seen; `adapters/claude/README.md` says to run `sandbox-profile` from the shell that starts Claude Code. Only naming an absolute interpreter in `excludedCommands` would remove this (owner decision 2).
- A `python3` the agent can write *outside* the repository (a user-writable `~/.local/bin`, a virtualenv in `$TMPDIR`) is not detected: the Claude Code sandbox already denies writes outside the working directory except `$TMPDIR`, and an interpreter there would have to be put on the session's `PATH` by the human.
- `.pth` lines that start with `import` run code from their own site dir (outside the repository, checked above); what that code then imports is not followed. Modern setuptools editable installs map package names through such a finder, which appends to `sys.meta_path` after the standard library, so lcb's stdlib-only imports are not redirected, but a planted module name the finder maps is not detected.
- `sitecustomize`/`usercustomize` modules found through an allowed site dir outside the repository are trusted, as is `PYTHONSTARTUP` (not read by a non-interactive `python3 <script>`).
- The probe starts the interpreter once per `sandbox-profile` run (about 20 ms).

## Owner decisions (2026-12-14)

The owner accepted every recommended option.

1. A `.pth` path line naming an in-repo directory: (a) refuse with `source: pth`.
2. Name the interpreter or keep `python3`: (c) keep `python3 <lcb>` in `excludedCommands` and refuse as drafted now; naming an absolute interpreter is left to a later phase.
3. Relative or empty `PYTHONPATH` entries: (a) refuse (`source: pythonpath`).
4. Probe failure: (a) refuse with `source: probe_failed` (fail closed).
