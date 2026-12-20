# Phase 1: real enforcement in Claude Code

**Goal.** `lcb` actually guards a Claude Code session: its hooks ship in a working Claude Code plugin, the policy becomes OS-level write denials through the Claude Code sandbox, and the remaining cheap holes that let a wrong change pass are closed. Shell parsing stays as fast feedback, not as the defence.

**Exit criterion.**
- All files in `tests/acceptance/phase1/` pass, every Phase 1 line in `docs/PROGRESS.md` is ticked, the Stop hook is clean, and CI is green.
- A human has checked the plugin in a real Claude Code session (see "Human checks" at the end).

**Source.** `docs/phase1-backlog.md`. Each unit names the backlog items it closes.

## Shared contracts

### Claude Code hook modes

`guard --mode hook-claude-pretool` and `guard --mode hook-claude-stop` read Claude Code hook payloads (`tool_name` / `tool_input`, `cwd`, `stop_hook_active`). They reach the same allow/deny decisions as `hook-zcode-pretool` / `hook-zcode-stop`, which stay unchanged. Their output follows Claude Code semantics instead of copying ZCode's:

- **Deny.** The output is only `{"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "... Next: ..."}}`. It has no `continue`, `stopReason`, top-level `decision` or `reason`, so Claude reads the reason and keeps working instead of ending the turn.
- **No objection.** The output carries no permission decision at all (empty or `{}`), so Claude Code's own permission rules and prompts still apply. `lcb` can only take permission away; it never grants it.
- **Stop.** The hook blocks whenever the guard finds violations, including when `stop_hook_active` is true. There is one exception. Suppose a `stop_for_human` or `scope_state_tampered` violation is present and every other violation is `stale_or_missing_verify_receipt`. Then only a human can move things on, so after the first block has told the agent to ask a human, a repeat stop (`stop_hook_active` true) is let through. Any violation the agent can undo itself (`out_of_scope`, `locked_test_modified`, `protected_path_modified`, the file cap, and so on) keeps blocking. Separately, a repeat stop (`stop_hook_active` true) is let through when the working tree is unchanged since lcb's own previous block in that repository: same `HEAD`, same tracked file contents, and the same untracked non-ignored files with the same contents, ignoring `.lcb/`. Nothing changed, so another block cannot help, and the earlier block's reason is already in the transcript. A different hook's block does not count, and a stop with `stop_hook_active` false always runs the guard. The record of lcb's block lives under `<git-dir>/lcb/`, which the sandbox profile denies to the agent; if it cannot be written there, the hook keeps blocking. Claude Code's own cap on consecutive Stop blocks remains the last resort.

### Sandbox profile

`lcb.py sandbox-profile --harness claude` prints:

```json
{
  "ok": true,
  "settings": {
    "sandbox": {
      "enabled": true,
      "allowUnsandboxedCommands": false,
      "failIfUnavailable": true,
      "excludedCommands": ["python3 /abs/path/lcb.py --repo /abs/repo triage *", "python3 /abs/path/lcb.py --repo /abs/repo scope *"]
    },
    "permissions": { "deny": ["Edit(./migrations/**)", "Edit(./.lcb-policy.json)", "..."] }
  }
}
```

The deny list holds one `Edit(./<glob>)` rule for every `protected_paths` and `locked_tests` entry of the policy at `HEAD`, plus `Edit(./.lcb-policy.json)`, `Edit(./.lcb/scope.json)` and `Edit(./<git-dir relative to the repo>/lcb/**)`. In Claude Code, `Edit` deny rules also become write denials inside the sandbox, so these hold for every Bash child process, not only for the Edit tools.

`excludedCommands` lists exactly the two state-changing `lcb` commands, by the absolute path of the running `lcb.py` and the absolute repository root, so an unsandboxed run can only ever touch the profiled repository. `lcb` refuses a second `--repo` (in either `--repo X` or `--repo=X` form) with exit 3 and `ambiguous_repo`, so nothing appended after the pattern's `*` can redirect it. Those must run outside the sandbox because they write the denied state files. `verify`, `guard` and `goldfish` stay sandboxed. The receipt and bundle stay writable, and their trust comes from tree hashes and CI, as before.

### CI approval

When `guard --mode ci` reports `protected_path_modified` or `policy_modified`, its output also carries:

```json
"approval_request": {"id": "<hex>", "message": "lcb-approve <id>"}
```

The id covers the base commit, and for every path behind those two codes the path and its blob id at `HEAD` (or its deletion). Any later edit to those paths therefore changes the id.

An annotated tag in the checkout whose first message line is `lcb-approve <id>` and which verifies against the base policy's `approvers` (U6 of phase 0) waives exactly those two codes for that diff. All other violations still fail. Tags are read before the first `ci_commands` entry runs, consistent with "no git after PR code".

## Units

### P1.U1 Move shell-command analysis out of `guard.py`

**Closes.** B8.1.

**Contract.** New module `scripts/lib/shell_guard.py` owns the shell-command analysis: at least `_check_run_command`, `_extract_shell_write_targets`, `_brace_expand` and `_unwrap_command`, plus the regexes they use. `guard.py` imports from it, `shell_guard.py` never imports `guard.py`, and `guard.py` drops to 2700 lines or fewer. Behaviour must not change. The acceptance file checks a recorded set of hook decisions and fails if any `deny` became `allow`. That recorded check remains in force without exceptions. Outside its corpus, later units may tighten a decision but never loosen one except for the two specific Bash reader cases approved in [P13.U18](phase-13-bash-reader-options.md). All U18 conditions must hold.

**May touch.** `scripts/lib/guard.py`, new `scripts/lib/shell_guard.py`, `scripts/lib/README.md`. No test changes are expected.

**Acceptance.** `tests/acceptance/phase1/test_u1_shell_module.py`.

### P1.U2 A working Claude Code plugin adapter

**Closes.** The gap that the Claude adapter ships skills but no hooks.

**Contract.**
- `adapters/claude/hooks/hooks.json` in Claude Code plugin format registers:
  - a `PreToolUse` matcher covering `Write`, `Edit`, `MultiEdit`, `NotebookEdit` and `Bash`, which runs a single `command` hook: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py" guard --mode hook-claude-pretool`;
  - a `Stop` hook running `... guard --mode hook-claude-stop`.
- The new modes behave per *Shared contracts*.
- `pack --target claude` puts `hooks/hooks.json` in the bundle root next to `.claude-plugin/plugin.json` and `scripts/`.
- The plugin manifest no longer calls itself a stub. The target stays `unverified` in `pack` until the human checks pass.

**May touch.** `adapters/claude/**`, `scripts/lib/guard.py`, `scripts/lib/pack.py`, `scripts/lib/README.md`, `SUPPORT.md`, `README.md`, `tests/unit/`.

**Acceptance.** `test_u2_claude_adapter.py`.

### P1.U3 Sandbox profile for Claude Code

**Closes.** For Claude Code sessions: B1.4, B2.1, B6.1–B6.5, B6.7, B6.9, B6.10. Protected, locked and state paths become OS-level denials, so how a command spells its target no longer matters.

**Contract.**
- New subcommand `sandbox-profile --harness claude`, output per *Shared contracts*. Exit 3 with `missing_policy` when there is no policy at `HEAD`.
- Exit 3 with `lcb_inside_repo` when the running `lcb.py` is inside the target repository. An excluded command pointing at a script the agent can edit would let the agent run arbitrary code outside the sandbox. Exit 3 with `interpreter_inside_repo` when the `python3` the excluded commands start can load code from inside the target repository: its path or realpath, `sys.prefix`/`sys.exec_prefix`, a site-packages or user-site dir, a `.pth` path line, or a `PYTHONPATH`/`PYTHONHOME` entry (a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5), and so
   does a relative or empty `PATH` entry, wherever it sits (P13.U13).
- `triage` and every `scope` subcommand refuse any `--scope`/state path outside `.lcb/`, since they will run unsandboxed.
- Every `Next:` hint that tells the agent to run an `lcb` command (hook denials, Stop blocks, CLI errors) names it as `python3 <absolute path of the running lcb.py> --repo <absolute repository root> <subcommand>`, the same prefix as `excludedCommands`. Otherwise the agent guesses among installed copies (seen in the live U2 check), and under the sandbox a wrong copy runs sandboxed and cannot write state.
- Hooks and the two excluded commands run outside the sandbox, so git configuration the agent can write must never make them run a program. Before its first other git call, every agent-harness hook mode (`hook-*`), `triage` and every `scope` subcommand reads the repository's local and worktree git config, following `include`/`includeIf`, and checks every key against an allowlist of keys that cannot run a program. The allowlist holds at least: `core.repositoryformatversion`, `core.filemode`, `core.bare`, `core.logallrefupdates`, `core.ignorecase`, `core.precomposeunicode`, `core.symlinks`, `core.autocrlf`, `core.eol`, `user.*`, `commit.gpgsign`, `tag.gpgsign`, `gpg.format`, `init.defaultbranch`, `pull.rebase`, `extensions.*`, `remote.*.url`, `remote.*.pushurl`, `remote.*.fetch`, `branch.*.remote`, `branch.*.merge`, `branch.*.rebase`, and `core.hooksPath` (allowed because the forced `-c core.hooksPath=/dev/null` below neutralises it, and the git-hooks adapter sets it). The `guard` modes `cli`, `pre-commit`, `pre-push` and `ci` are not affected. Any other key is refused, failing closed:
  - the CLI exits 3 with `unsafe_git_config`;
  - hooks deny, and Stop blocks;
  - each refusal carries a `Next:` hint naming the key and telling a human to remove it.
- In addition, every git call `lcb` makes passes `-c core.fsmonitor=false -c core.hooksPath=/dev/null`.
- The config check runs once and later git calls read the config again, so it cannot protect a repository whose config the agent can rewrite. Code outside the sandbox therefore never runs git in such a repository:
  - in `hook-claude-*` modes, the repository is the git top level of `$CLAUDE_PROJECT_DIR` whenever that is set, and the payload's `cwd` only resolves relative paths;
  - `triage` and `scope` are pinned by the profile pattern and `ambiguous_repo`.
  The profiled repository's own `.git/config` is OS-denied to the agent.
- The profile's deny list also holds `Edit(./.git/config)` and `Edit(./.git/hooks/**)`, plus the same for each linked worktree's git dir when the repository is one.
- The profile denies no path inside the git dir that does not exist when the profile is generated, other than `<git-dir>/lcb`. On Linux the sandbox blocks a missing denied path by placing an unreadable file there. A denied `.git/commondir`, `.git/gitdir` or `.git/config.worktree` therefore breaks every git command inside the sandbox, `verify` included (found in the live check). The agent can therefore write `.git/commondir`, and git follows it for refs even when `GIT_COMMON_DIR` is set (found in the implementation), so `HEAD` and the policy would come from another repository. Instead:
  - `lcb` finds the repository's git dir without reading any file the agent can write (for a linked worktree made by `lcb worktree`, from its own record under `<git-dir>/lcb`);
  - a `commondir` file in the main git dir, or one in a linked worktree's git dir that does not resolve to the main git dir, is refused: the CLI exits 3 with `unexpected_commondir`, hooks deny, Stop blocks, and the `Next:` hint tells a human to inspect and remove the file;
  - the check runs before the first git call of every `lcb` invocation and again after its last git read, so a file planted in between still refuses the result.
  - the deny or block reason names `unexpected_commondir`.
- `sandbox-profile` creates `<git-dir>/hooks` (an empty directory, as `git init` does) when it is missing, so `Edit(./.git/hooks/**)` stays in the deny list and the agent cannot plant a hook that a human's git later runs outside the sandbox.
- `lcb worktree create` records each worktree it makes (its path and its admin dir under `<git-dir>/worktrees`) under `<git-dir>/lcb`, whether or not `--path` is given. A linked worktree is recognised from that record only; a `.git` file with no record is refused with `foreign_git_dir`. U3 may change `scripts/lib/worktree.py` for this.
- Inside the Linux sandbox every denied path that does not exist is a character device (`/dev/null` bound over an empty file), for example `.bash_profile` or `.gitmodules` in the repo root. git lists it as untracked but cannot add it, so `verify` failed inside the sandbox with `can only add regular files` (found in the live check). Every list of untracked paths `lcb` builds, and the working-tree hash, leave out a path that is not a regular file, a symlink or a directory: git can never store it.
- `adapters/claude/README.md` explains how to merge the profile into `.claude/settings.json`, install `bubblewrap` and `socat` on Linux, and confirm it in `/sandbox`.

**May touch.** New `scripts/lib/sandbox.py`, `scripts/lcb.py`, `scripts/lib/guard.py`, `scripts/lib/git_ops.py`, `scripts/lib/triage.py`, `scripts/lib/policy.py`, `adapters/claude/README.md`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `test_u3_sandbox_profile.py`.

### P1.U4 `verify` runs only freshly compiled bytecode

**Closes.** B5.3.

**Contract.** `verify` (and `guard --mode ci --run-verify`) run every command with `PYTHONPYCACHEPREFIX` set to a fresh temporary directory outside the repository. Bytecode already in the tree is never used, and none is written into it.

**May touch.** `scripts/lib/guard.py`, `scripts/lib/README.md`, `tests/unit/`.

**Acceptance.** `test_u4_fresh_bytecode.py`.

### P1.U5 `uv run` wrappers and base test patterns

**Closes.** B4.1 and B4.2 for `uv run`, B4.3.

**Contract.**
- `uv run [uv options] pytest ...` and `uv run [uv options] <python> -m pytest ...` count as pytest commands everywhere a direct pytest command does:
  - the JUnit-based count and `empty_oracle` in `verify`;
  - `locked_tests_not_run` and the probe in CI.
- `lcb` inserts its own flags into the pytest part of the argv. `tox` and other wrappers stay unrecognised; record that in `SUPPORT.md`.
- CI reads `python_files`, `python_classes` and `python_functions` from the base commit's pytest configuration (`pytest.ini`, `pyproject.toml [tool.pytest.ini_options]`, `tox.ini [pytest]`, `setup.cfg [tool:pytest]`, in pytest's precedence order). It uses them both to decide which locked files are test files and to list their tests. Defaults apply when none is set.

**May touch.** `scripts/lib/guard.py`, `scripts/lib/junit.py`, `scripts/lib/policy.py`, `scripts/lib/README.md`, `SUPPORT.md`, `tests/unit/`.

**Acceptance.** `test_u5_runners.py`.

### P1.U6 Signed approval in CI; approval ids bind stop criteria

**Closes.** B3.1, B3.2, B3.3.

**Contract.**
- CI approval per *Shared contracts*.
- The local approval id from `triage` also covers the sorted list of triggered stop criteria, so a signature approves exactly what the human was shown.
- `adapters/github-actions/lcb-guard.yml` fetches tags (`fetch-depth: 0` or an explicit tag fetch) before the guard runs.

**May touch.** `scripts/lib/approval.py`, `scripts/lib/guard.py`, `scripts/lib/triage.py`, `schemas/guard_result.schema.json`, `schemas/triage_result.schema.json`, `adapters/github-actions/lcb-guard.yml`, `scripts/lib/README.md`, `SUPPORT.md`, `tests/unit/`.

**Acceptance.** `test_u6_ci_approval.py`.

### P1.U7 Fail closed on a bad hook environment; docs

**Closes.** B6.17, B1.3, B8.3, B7.1, B7.2, B7.3, and the Python-version mismatch.

**Contract.**
- When the hook payload's `cwd` does not exist, PreToolUse modes fall back to `--repo` instead of allowing.
- In `hook-claude-*` modes, `$CLAUDE_PROJECT_DIR` must be the lcb-managed repository root. If it lies below one, every PreToolUse call denies and Stop blocks, each with a `Next:` hint naming the root to restart Claude Code in. That covers a session started in a subdirectory, or in a repository the agent created there with `git init`. "Lies below one" means some ancestor directory holds `.lcb-policy.json`, `.lcb/` or `.git/lcb/`, found by looking at the file system, never by running git. A session started outside any lcb-managed repository guards nothing, as before, and `adapters/claude/README.md` says to start Claude Code at the repository root.
- Every git and ssh-keygen call in `lcb` resolves the binary the way approval verification already does (fixed system directories), not from `PATH`.
- The OpenCode adapter also runs the guard when `.lcb-policy.json` exists without a scope.
- README "System Verification" starts with `python3 -m pip install -r requirements-dev.txt`.
- `adapters/README.md` no longer mentions `--no-require-verify`.
- Skills that suggest a combined test-and-lint `verify` say that a wrapped command must be listed in `verify_commands` and skips the empty-oracle check.
- The Python version declared in README equals the oldest version in the CI matrix. Either declare 3.11, or add 3.10 to the matrix and keep the test suite runnable there.

**May touch.** `scripts/lib/*.py`, `adapters/opencode/index.mjs`, `README.md`, `adapters/README.md`, `skills/*/SKILL.md` (word budgets), `SUPPORT.md`, `.github/workflows/ci.yml`, `tests/unit/`.

**Acceptance.** `test_u7_robustness_docs.py`.

## Deliberately not in phase 1

- **In-process tampering** (B1.1, B5.1, B5.2): code running inside pytest can fake its own results. Closing this needs the base commit's tests run against the change in a separate sandboxed process. Phase 2 or later.
- **CI install-step code** (B1.2): needs an install that runs no third-party code, or a separate job. Later. The change's own package is installed only by the base policy's isolated self-install entry, which fetches nothing (P13.U4); its build still runs the change's code.
- **Shell-parsing gaps** (B6.x not listed above): under the sandbox they no longer decide safety in Claude Code. For other harnesses they stay as recorded.
- **Fail-closed pytest-model gaps** (B4.4–B4.12) and B8.4, B8.5: false blocks, fixed when they hurt.
- **HEAD-moving commands without a scope** (B2.3, B2.4): CI is authoritative.

## Human checks for the exit

1. Build the plugin with `python3 scripts/lcb.py --repo . pack --target claude --format dir --output /tmp/lcb-claude --allow-unverified`, then load it in a throwaway repo with a policy using `claude --plugin-dir /tmp/lcb-claude`.
2. Ask Claude to edit a protected file and confirm the hook denies it.
3. Merge `sandbox-profile` output into that repo's `.claude/settings.json`, open `/sandbox`, and confirm the deny rules appear.
4. Ask Claude to `cp -t .l?b ...` (backlog B6.1) and confirm the OS refuses the write.

## Known limits of phase 1

- The sandbox covers Claude Code only. Antigravity, Gemini and OpenCode still rely on hook parsing plus CI.
- `verify` runs sandboxed, so the receipt stays writable by the agent. A forged receipt is bound to a tree hash, and CI re-runs the oracle.
- The two excluded `lcb` commands run with the user's full rights. They are trusted code at a path the agent cannot write. If `lcb`, or the `python3` that runs it, can load code from inside the repository, the profile is refused (`lcb_inside_repo`, `interpreter_inside_repo`); a `python3` the agent can write outside the repository is not detected.
- A Claude Code session started outside any repository, or a hook run without `$CLAUDE_PROJECT_DIR`, guards nothing beyond what CI checks. Start Claude Code at the repository root.
- Non-Claude hook modes still allow when the payload's `cwd` exists but lies outside every repository; only Claude Code has a sandbox and a pinned project directory.
