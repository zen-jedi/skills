# Claude Code Adapter

Status: **verified**. The phase 1 human checks passed live with Claude Code v2.1.335 on Linux (bubblewrap sandbox): the plugin loads and passes `claude plugin validate --strict`, the PreToolUse hook denies protected writes, `/sandbox` shows the profile, and sandboxed Bash writes to denied paths fail. `pack --target claude` no longer needs `--allow-unverified`.

- `.claude-plugin/plugin.json` is the plugin manifest; it references the canonical `./skills/`.
- `hooks/hooks.json` registers two `command` hooks that run the bundled `scripts/lcb.py`:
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

The bundle root holds `.claude-plugin/plugin.json`, `hooks/hooks.json`, `scripts/` and `skills/`. Claude Code finds `hooks/hooks.json` at the plugin root without a manifest entry. Prefer `--target claude`. An `all` bundle also loads, because Claude Code merges the root `hooks/hooks.json` (Gemini's) with the manifest's `./adapters/claude/hooks/hooks.json`, but it ignores Gemini's `BeforeTool` event with a warning, so `claude plugin validate --strict` fails on it.

Check a bundle with `claude plugin validate --strict /tmp/lcb-claude`.

## Sandbox profile

The hooks parse shell commands, and a command can always spell a path in a way the parser misses. The Claude Code sandbox turns the policy into OS-level write denials instead, so how a Bash command names its target does not matter for directory and exact-path entries in `protected_paths` and `locked_tests`, or for the files a glob entry (`*.sql`, `tests/**/test_*.py`) matched when the profile was printed. The Linux sandbox does not enforce glob rules themselves, so the profile adds an exact rule for every file tracked at `HEAD` that the glob matches. A file created later that matches a glob is covered only by Claude Code's permission parser (Edit tools, literal redirects) and by CI. Read the profile's `warnings` (one `glob_not_enforced_by_sandbox` entry per glob, listing the files it expanded to) and reprint and merge the profile after committing such files.

1. Install the sandbox dependencies. On Linux (Debian/Ubuntu): `sudo apt-get install bubblewrap socat`. On Fedora: `sudo dnf install bubblewrap socat`. macOS needs nothing extra.
2. Print the profile with the copy of lcb that Claude Code will run, which must live outside the repository (for a plugin install, the bundle's `scripts/lcb.py`):

   ```sh
   python3 /abs/path/to/lcb/scripts/lcb.py --repo . sandbox-profile --harness claude --pretty
   ```

   It exits 3 with `missing_policy` when no `.lcb-policy.json` is committed at `HEAD`, `lcb_inside_repo` when that `lcb.py` is inside the repository, `foreign_git_dir` when lcb cannot find the repository's git dir without reading its `.git` file (accepted: a real `.git` directory, or a linked worktree made by `lcb worktree create`, which records it; a worktree made with plain `git worktree add` is refused; every lcb command applies the same rule), and `unsafe_lcb_path` when its path has spaces, quotes, wildcards or other characters that need shell quoting.
3. Read `warnings` (next to `settings`, never merged): each glob entry gets one, saying which tracked files it expanded to, or that no tracked file matches yet. Merge `settings` into `.claude/settings.json`: replace the `sandbox` block, and append the `permissions.deny` entries to any existing `deny` list (keep your own rules). For example, with `jq`:

   ```sh
   python3 /abs/path/to/lcb/scripts/lcb.py --repo . sandbox-profile --harness claude > /tmp/lcb-profile.json
   jq -s '.[0] * {sandbox: .[1].settings.sandbox}
          | .permissions.deny = ((.[0].permissions.deny // []) + .[1].settings.permissions.deny | unique)' \
     .claude/settings.json /tmp/lcb-profile.json > /tmp/settings.json && mv /tmp/settings.json .claude/settings.json
   ```

   The deny list is read from the policy at `HEAD`. Print and merge the profile again after a reviewed commit changes `protected_paths` or `locked_tests`, or after moving lcb.

   Commit `.claude/settings.json` before running `triage`. The sandbox denies that file to the agent, but an uncommitted change to it during an active scope is still a change outside the scope, so the Stop hook blocks with `out_of_scope: .claude/settings.json`. Re-merging the profile while a scope is active shows up the same way; after the scope is released, commit the merged file.
4. Restart Claude Code and run `/sandbox`. It should show the sandbox enabled, with the two `excludedCommands` and the denied paths. In a session, `echo x > migrations/x.sql` (any protected path) must fail with a permission error from the sandbox, not from the hook.

What the profile does:

- `failIfUnavailable: true` and `allowUnsandboxedCommands: false`: no Bash command runs unsandboxed because the sandbox is missing or because Claude retried it with the sandbox off.
- `permissions.deny` has one `Edit(...)` rule per `protected_paths` and `locked_tests` entry (and, for a glob entry, one exact rule per file tracked at `HEAD` it matches; a path with `*`, `?`, `[`, `]`, `(`, `)`, `\` or a control character gets none and is listed as `unexpanded` in the warning), plus `.lcb-policy.json`, `.lcb/scope.json`, `<git-dir>/lcb/**`, the git dir's `config`, `config.worktree`, `hooks/**`, `commondir` and `gitdir` where they exist when the profile is generated (a missing `hooks/` is created first, as `git init` does, so its deny stays) (also the shared git dir's and the `.git` gitfile, in a linked worktree; a missing denied path would make the Linux sandbox plant an unreadable file there and break git), and the lcb bundle that printed it (its `scripts/` and plugin hooks run outside the sandbox). Claude Code applies `Edit` deny rules to the Edit tools and as write denials for every sandboxed Bash process.
- `sandbox-profile` also creates `<repo>/.lcb/` as an empty directory (mode `0755` whatever the umask; exit 3 `invalid_path` if it cannot be made `0755`) when nothing is there, so `verify` works in the sandbox before the first `triage`: while `.lcb/` is missing, Claude Code mounts an empty read-only directory there (its denied `.lcb/scope.json` lives under it) and `verify` could not write `.lcb/verify_receipt.json`. An existing `.lcb/` is left as it is; a `.lcb` that is a symlink or not a directory is refused (exit 3 `invalid_path`, no `settings`). Nothing is added to `.gitignore` or `.git/info/exclude`; the deny list still has only `.lcb/scope.json`, so `.lcb/` stays writable for the receipt.
- `excludedCommands` lists `python3 <abs lcb.py> --repo <abs repo> triage *` and `python3 <abs lcb.py> --repo <abs repo> scope *`, so an unsandboxed run only ever acts on this repository: lcb refuses a second `--repo` in any spelling (exit 3 `ambiguous_repo`). They write the state that is denied to everything else, so they must run outside the sandbox. They still go through Claude Code's permission prompt. Claude Code keeps a call sandboxed when it chains another command, adds a `cd`, or contains `$(...)`. `verify`, `guard` and `goldfish` stay sandboxed. `run` stays sandboxed too, and its checkpoint (`refs/worktree/lcb-runs/<id>`, in the git dir the Linux sandbox leaves writable) is not protected from the agent in this version: it is bookkeeping, as trustworthy as the receipt it records, and CI remains the check that counts. Without a scope, `run` works in the sandbox: the `/dev/null` placeholders the Linux sandbox binds over the missing `.lcb/scope.json` and `<git-dir>/lcb` read as no scope, so `run resume --worker` claims instead of stopping. Every lcb hint names commands with exactly this prefix, so copy them as written.
- Hooks, `triage` and `scope` run git outside the sandbox, so they refuse a repository whose local or worktree git config has a key that can make git run a program (`core.fsmonitor`, `filter.*`, `diff.*.textconv`, `core.sshCommand`, `include.path`, ...): the CLI exits 3 `unsafe_git_config`, hooks deny and Stop blocks, each naming the `git config --unset-all` a human runs. Every git call lcb makes also forces `core.fsmonitor=false` and `core.hooksPath=/dev/null`. See `scripts/lib/README.md` for the allowlist.
- Git reads refs through `<git-dir>/commondir` whatever `GIT_COMMON_DIR` says, so a `commondir` in the main `.git`, or a linked worktree's that does not name the main git dir, is refused before lcb's first git call and again after its last: the CLI exits 3 `unexpected_commondir`, hooks deny and Stop blocks with a reason that starts `unexpected_commondir:`, telling a human to inspect and remove the file.
- Every git process lcb starts gets `GIT_GRAFT_FILE=/dev/null`, over any value the caller set, so a planted `<git-dir>/info/grafts` changes no parent lcb sees (`verify_commands` and `ci_commands` do not get it). A `shallow` file in the git dir or the common dir is refused at the same points as `commondir`, except in `guard --mode ci`: the CLI exits 3 `unexpected_shallow`, hooks deny and Stop blocks with a reason that starts `unexpected_shallow:`. A clone that really is shallow needs `git fetch --unshallow`; otherwise a human removes the file.
- The hooks (`hook-claude-*`) take the repository from `$CLAUDE_PROJECT_DIR`, which Claude Code sets for hooks; the payload's `cwd` only resolves relative paths, so a repository the agent creates below the project root (a nested `.git`) is never where lcb runs git. Start Claude Code at the repository root: started in a subdirectory, the agent could `git init` that directory itself. When the project directory is in no repository but the working directory is in one that uses lcb (`.lcb-policy.json` or `.lcb/` at its top), the hooks deny and block (`project_not_a_repo`).
