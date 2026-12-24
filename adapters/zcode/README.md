# ZCode Adapter (Thin Single-Source Stub)

The package remains **unverified**. `pack --target zcode` needs `--allow-unverified` and records `verification_status: "unverified"`. A local ZCode 0.18.4 CLI check exercised Bash through PreToolUse and Stop with a live model. A scripted provider also exercised Write and Edit. Desktop and the remaining matcher tools are unmeasured.

This adapter packages `./.zcode-plugin/plugin.json` and `./hooks/hooks.json` for ZCode 4.0.0 (`zcode 0.18.0`) without duplicating `skills/` or CLI logic.

- Skills are discovered directly from canonical `skills/*/SKILL.md` in packed bundles via `"skills": "./skills"`.
- `./hooks/hooks.json` uses ZCode `type: "process"` hooks invoking `python3` with `${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py` (`hook-zcode-pretool` and `hook-zcode-stop`).
- Zero `SKILL.md` files or duplicated skill prose live under `adapters/zcode/`.

## Build and Validate

1. Build a ZCode plugin directory bundle:

```bash
python3 scripts/lcb.py pack --target zcode --format dir --output <dir> --allow-unverified
```

2. Validate the packed bundle with ZCode's plugin CLI:

```bash
node /opt/ZCode/resources/glm/zcode.cjs plugins validate <dir>
```

## Local Marketplace Installation

On CLI 0.18.4, `plugins install` expects a plugin ID. Put the unpacked
bundle at `/catalog/lcb` with its `<bundle>/.zcode-plugin/plugin.json` intact.
Create `marketplace.json` in `/catalog` alongside the bundle.

```json
{
  "name": "local-check",
  "owner": {"name": "LCB"},
  "plugins": [
    {"name": "lcb", "source": "./lcb", "description": "Local LCB integration check", "version": "0.1.0"}
  ]
}
```

Substitute the absolute catalog directory on your machine. The following
commands install the plugin for the current user. Use a disposable home
to try it without changing your regular ZCode setup.

```sh
zcode plugins marketplace add /catalog --json
zcode plugins install lcb@local-check --scope user --json
zcode plugins list --json
zcode skills list --json
```

Check that `lcb@local-check` is enabled and all seven `lcb-*` paths point
into its install directory. Copying just the skills into a project leaves
out the hooks. Desktop users can register the catalog through **Settings →
Plugin Management**.

## Trusted project root

ZCode has no verified built-in variable that names the session's repository, so the packed hooks use the default: the repository comes from the payload's `cwd`, and a `cwd` outside every repository guards nothing. A host that can supply a trusted absolute project root (for example a wrapper that starts `zcode` in the repository and knows that root) should add `--project-root <absolute repository root>` to the `args` of both hook entries in `<bundle>/hooks/hooks.json`. The guard then takes the repository from that directory wherever the payload's `cwd` sits, and a misconfigured root (not a directory, or in no repository while `cwd` is in an lcb work tree) denies PreToolUse and blocks Stop with a typed reason (`invalid_project_root` / `project_not_a_repo`) instead of falling back. Never point `--project-root` at a directory the agent can create or rewrite; it is trusted exactly like Claude Code's `$CLAUDE_PROJECT_DIR`.


## Mandatory committed policy (`--require-policy`)

By default a repository without `.lcb/scope.json` and without a committed `.lcb-policy.json` stays pass-through. A host that wants mandatory committed policy adds `--require-policy` to both hook commands (with `--project-root`, which names the repository whose committed policy is read). The flag comes only from the trusted host invocation — no hook payload or environment variable the agent controls can select or cancel it. Without a valid `.lcb-policy.json` at `HEAD` every `PreToolUse` call is denied and `Stop` blocks (`missing_policy`; a malformed committed policy is `invalid_policy`), and an uncommitted working-tree `.lcb-policy.json` never satisfies it. Keep the flag off to keep the default.

## Generated files

The [scope][output:.lcb/scope.json] schema describes this worktree output.

[output:.lcb/scope.json]: ../../schemas/scope.schema.json
