# Claude Code Adapter

Status: **verified**. The phase 1 human checks passed live with Claude Code v2.1.335 on Linux (bubblewrap sandbox): the plugin loads and passes `claude plugin validate --strict`, the PreToolUse hook denies protected writes, `/sandbox` shows the profile, and sandboxed Bash writes to denied paths fail. `pack --target claude` no longer needs `--allow-unverified`.

- `./.claude-plugin/plugin.json` is the plugin manifest; it references the canonical `./skills/`.
- `./hooks/hooks.json` registers two `command` hooks that run the bundled `scripts/lcb.py`:
  - `PreToolUse` on `Write|Edit|MultiEdit|NotebookEdit|Bash`: `guard --mode hook-claude-pretool`. It denies writes outside the active scope, to locked tests, to `protected_paths` and to LCB state.
  - `Stop` runs `guard --mode hook-claude-stop`. It initially blocks on `project_not_a_repo` and tells the human where to start Claude Code or when to repair `.git`. A repeat stop (`stop_hook_active`) passes if that is the sole violation. It also passes for `stop_for_human` or `scope_state_tampered` with at most a stale verify receipt, or when the working tree is unchanged since lcb's own block. Other scope, cap or receipt failures keep blocking.
- The two modes reach the same decisions as `hook-zcode-pretool`/`hook-zcode-stop`, but print Claude Code output:
  - a deny is only `hookSpecificOutput` with `permissionDecision: "deny"` and a reason ending in `Next: ...`, so Claude reads the reason and keeps working (no `continue: false`, which would end the turn);
  - with no objection the hook prints `{}` and never `permissionDecision: "allow"`, so Claude Code's own permission rules and prompts still apply. `lcb` only takes permission away.
- Zero `SKILL.md` files or duplicated skill prose are stored under `adapters/claude/`.

## Build and load

```sh
python3 scripts/lcb.py --repo . pack --target claude --format dir --output /tmp/lcb-claude
claude --plugin-dir /tmp/lcb-claude
```

The bundle root holds `<bundle>/.claude-plugin/plugin.json`, `<bundle>/hooks/hooks.json`, `scripts/` and `skills/`. Claude Code finds `<bundle>/hooks/hooks.json` at the plugin root without a manifest entry. Prefer `--target claude`. An `all` bundle also loads, because Claude Code merges the root `<bundle>/hooks/hooks.json` (Gemini's) with the manifest's `./adapters/claude/hooks/hooks.json`, but it ignores Gemini's `BeforeTool` event with a warning, so `claude plugin validate --strict` fails on it.

Check a bundle with `claude plugin validate --strict /tmp/lcb-claude`.

## Sandbox profile

The hooks parse shell commands, and a command can always spell a path in a way the parser misses. The Claude Code sandbox turns the policy into OS-level write denials instead, so how a Bash command names its target does not matter for directory and exact-path entries in `protected_paths` and `locked_tests`, or for the files a glob entry (`*.sql`, `tests/**/test_*.py`) matched when the profile was printed. The Linux sandbox does not enforce glob rules themselves, so the profile adds an exact rule for every file tracked at `HEAD` that the glob matches. A file created later that matches a glob is covered only by Claude Code's permission parser (Edit tools, literal redirects) and by CI. Read the profile's `warnings` (one `glob_not_enforced_by_sandbox` entry per glob, listing the files it expanded to) and reprint and merge the profile after committing such files.

1. Install the sandbox dependencies. On Linux (Debian/Ubuntu): `sudo apt-get install bubblewrap socat`. On Fedora: `sudo dnf install bubblewrap socat`. macOS needs nothing extra.
2. Print the profile with the copy of lcb that Claude Code will run, which must live outside the repository (for a plugin install, the bundle's `scripts/lcb.py`):

   ```sh
   python3 /abs/path/to/lcb/scripts/lcb.py --repo . sandbox-profile --harness claude --pretty
   ```

   It exits 3 with `missing_policy` when no `.lcb-policy.json` is committed at `HEAD`, `lcb_inside_repo` when that `lcb.py` is inside the repository, `foreign_git_dir` when lcb cannot find the repository's git dir without reading its `.git` file (accepted: a real `.git` directory; a linked worktree is refused; every lcb command applies the same rule), and `unsafe_lcb_path` when its path has spaces, quotes, wildcards or other characters that need shell quoting.

   The excluded commands start `python3` from `PATH`, so the profile also refuses (`interpreter_inside_repo`)
when that interpreter, its `sys.prefix`/`sys.exec_prefix`, a site-packages or user-site dir, a `.pth` path line or a
`PYTHONPATH`/`PYTHONHOME` entry is inside the repository: an in-repo virtualenv (`.venv/bin` first on `PATH`) is the
usual cause, and a relative or empty `PYTHONPATH` entry counts as inside. Start Claude Code from a shell whose `PATH`
resolves `python3` outside the repository (deactivate the in-repo virtualenv, or put `/usr/bin` first) and with no
`PYTHONPATH`, `PYTHONHOME`, `PYTHONUSERBASE` or `.pth` entry inside it, then run `sandbox-profile` again from that
same shell (the check uses its own environment as the stand-in for the session's).
3. Read `warnings` (next to `settings`, never merged): each glob entry gets one, saying which tracked files it expanded to, or that no tracked file matches yet. Merge `settings` into `.claude/settings.json`: replace the `sandbox` block, and append the `permissions.deny` entries to any existing `deny` list (keep your own rules). For example, with `jq`:

   ```sh
   python3 /abs/path/to/lcb/scripts/lcb.py --repo . sandbox-profile --harness claude > /tmp/lcb-profile.json
   jq -s '.[0] * {sandbox: .[1].settings.sandbox}
          | .permissions.deny = ((.[0].permissions.deny // []) + .[1].settings.permissions.deny | unique)' \
     .claude/settings.json /tmp/lcb-profile.json > /tmp/settings.json && mv /tmp/settings.json .claude/settings.json
   ```

   The deny list is read from the policy at `HEAD`. Print and merge the profile again after a reviewed commit changes `protected_paths` or `locked_tests`, or after moving lcb.

   Commit `.claude/settings.json` before running `triage`. The sandbox denies that file to the agent, but an uncommitted change to it during an active scope is still a change outside the scope, so the Stop hook blocks with `out_of_scope: .claude/settings.json`. Re-merging the profile while a scope is active shows up the same way; after the scope is released, commit the merged file.
4. Restart Claude Code and run `/sandbox`. It should show the sandbox enabled, with the `excludedCommands` for `triage` and `scope` and the denied paths, both ref directories (`refs/worktree/lcb-runs` and `refs/worktree/lcb-project`) included. In a session, `echo x > migrations/x.sql` (any protected path) must fail with a permission error from the sandbox, not from the hook.

What the profile does:

- `failIfUnavailable: true` and `allowUnsandboxedCommands: false`: no Bash command runs unsandboxed because the sandbox is missing or because Claude retried it with the sandbox off.
- `permissions.deny` has one `Edit(...)` rule per `protected_paths` and `locked_tests` entry (and, for a glob entry, one exact rule per file tracked at `HEAD` it matches; a path with `*`, `?`, `[`, `]`, `(`, `)`, `\` or a control character gets none and is listed as `unexpanded` in the warning), plus `.lcb-policy.json`, `.lcb/scope.json`, `<git-dir>/lcb/**`, lcb's refs (`<git-dir>/refs/worktree/lcb-runs/**` for the `project build` journals and `<git-dir>/refs/worktree/lcb-project/**` for the project base ref), the git dir's `config`, `config.worktree`, `hooks/**`, `commondir` and `gitdir` where they exist when the profile is generated (a missing `hooks/` is created first, as `git init` does, so its deny stays) (a missing denied path would make the Linux sandbox plant an unreadable file there and break git), and the lcb bundle that printed it (its `scripts/` and plugin hooks run outside the sandbox). Claude Code applies `Edit` deny rules to the Edit tools and as write denials for every sandboxed Bash process.
- With `extensions.worktreeConfig` enabled locally, `sandbox-profile` creates a missing `config.worktree` as an empty file in the Git directory before denying edits. This keeps Git readable inside the Linux sandbox. An existing regular file retains its contents and permissions. A symlink or creation failure stops profile generation with `invalid_path`.
- `sandbox-profile` also creates `<repo>/.lcb/` as an empty directory (mode `0755` whatever the umask; exit 3 `invalid_path` if it cannot be made `0755`) when nothing is there, so `verify` works in the sandbox before the first `triage`: while `.lcb/` is missing, Claude Code mounts an empty read-only directory there (its denied `.lcb/scope.json` lives under it) and `verify` could not write `.lcb/verify_receipt.json`. An existing `.lcb/` is left as it is; a `.lcb` that is a symlink or not a directory is refused (exit 3 `invalid_path`, no `settings`). Nothing is added to `.gitignore` or `.git/info/exclude`; the deny list still has only `.lcb/scope.json`, so `.lcb/` stays writable for the receipt.
- `sandbox-profile` also creates each missing directory among `<git-dir>/refs`, `<git-dir>/refs/worktree`, `<git-dir>/refs/worktree/lcb-runs` and `<git-dir>/refs/worktree/lcb-project` (mode `0755` whatever the umask), so the Linux sandbox never plants a placeholder inside the ref store for a missing denied path (which would make `git gc` fail and break later journal writes). A symlink at any of them, or a file at any but `refs`, is refused (exit 3 `invalid_path`, no `settings`), never followed or replaced; a second run changes nothing. In a linked worktree they are that worktree's own directories under `<common>/worktrees/<name>/`; each worktree gets its own profile. Git never packs these per-worktree refs, so they stay loose files under the denied directories.
- `excludedCommands` lists `python3 <abs lcb.py> --repo <abs repo> triage *` and `... scope *` (with the same prefix), so an unsandboxed run only ever acts on this repository: lcb refuses a second `--repo` in any spelling (exit 3 `ambiguous_repo`). `triage` and `scope` write the scope state, which is denied to everything else, so they must run outside the sandbox. They still go through Claude Code's permission prompt. Claude Code keeps a call sandboxed when it chains another command, adds a `cd`, or contains `$(...)`. `verify` and `guard` stay sandboxed. Every lcb hint names commands with exactly this prefix, so copy them as written.
- `project` stays sandboxed: `project init` writes its base ref only in a new directory, where no profile exists yet; `project check` and `project accept` write no refs and run candidate code only through bwrap; `project build` writes the journal (`refs/worktree/lcb-runs/<id>`), so a human runs it from a host shell. `project build --wait-seconds` bounds only the wait for OpenCode: claiming, preparing, checking and landing always run.
- When the sandbox denies a journal write (`EROFS`, or `EACCES` on a directory lcb cannot write), `project build` exits 3 `journal_denied`, not `run_changed`; the message repeats the full command and says to run it from a host shell, outside the sandbox. The journal is unchanged.
- `project ... --brief` reads its file only if it is a regular file with one link and at most 1 MiB (opened with `O_NOFOLLOW | O_NONBLOCK`, checked again with `fstat`): a symlink, FIFO, device, directory or hard link exits 2 `invalid_project_brief`, and no error echoes the file's content.
- The receipt `.lcb/verify_receipt.json` is not protected: it stays writable from the sandbox, because a manual `verify` runs the agent's tests and must stay under the profile. A manual `verify` through Claude's Bash tool runs under the profile. A passing receipt does not by itself show where the command ran or how it was isolated. CI remains the check that counts.
- Hooks, `triage`, `scope` and `project` run git outside the sandbox (or may: `project build` from a host shell), so they refuse a repository whose local or worktree git config has a key that can make git run a program (`core.fsmonitor`, `filter.*`, `diff.*.textconv`, `core.sshCommand`, `include.path`, ...): the CLI exits 3 `unsafe_git_config`, hooks deny and Stop blocks, each naming the `git config --unset-all` a human runs. `project` also refuses a foreign git dir (`foreign_git_dir`) before its first other git call; `project init` and `project build` on a directory with no `.git` skip both checks, so a new project can still be created. Every git call lcb makes also forces `core.fsmonitor=false` and `core.hooksPath=/dev/null`. See `scripts/lib/README.md` for the allowlist.
- Git reads refs through `<git-dir>/commondir` whatever `GIT_COMMON_DIR` says, so a `commondir` in the main `.git` is refused before lcb's first git call and again after its last: the CLI exits 3 `unexpected_commondir`, hooks deny and Stop blocks with a reason that starts `unexpected_commondir:`, telling a human to inspect and remove the file.
- Every git process lcb starts gets `GIT_GRAFT_FILE=/dev/null`, over any value the caller set, so a planted `<git-dir>/info/grafts` changes no parent lcb sees (`verify_commands` and `ci_commands` do not get it). A `shallow` file in the git dir or the common dir is refused at the same points as `commondir`, except in `guard --mode ci`: the CLI exits 3 `unexpected_shallow`, hooks deny and Stop blocks with a reason that starts `unexpected_shallow:`. A clone that really is shallow needs `git fetch --unshallow`; otherwise a human removes the file.
- The hooks (`hook-claude-*`) take the repository from `$CLAUDE_PROJECT_DIR`, which Claude Code sets for hooks; the payload's `cwd` only resolves relative paths, so a repository the agent creates below the project root (a nested `.git`) is never where lcb runs git. Start Claude Code at the repository root: started in a subdirectory, the agent could `git init` that directory itself. When `$CLAUDE_PROJECT_DIR` lies below a directory managed by lcb (holding `.lcb-policy.json`, `.lcb/`, or `.git/lcb`), every PreToolUse call denies and Stop blocks (`project_below_lcb_root`), naming the root directory to restart Claude Code in. When the project directory is in no repository but the working directory is in one that uses lcb (`.lcb-policy.json` or `.lcb/` at its top), the hooks deny and block (`project_not_a_repo`).

## Generated files

The [scope][output:.lcb/scope.json] and [verification receipt][output:.lcb/verify_receipt.json] schemas describe these worktree outputs.

[output:.lcb/scope.json]: ../../schemas/scope.schema.json
[output:.lcb/verify_receipt.json]: ../../schemas/verify_receipt.schema.json
