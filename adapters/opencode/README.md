# OpenCode Adapter (Native Plugin + Single-Source Skills)

Thin native OpenCode `1.19.3` plugin adapter referencing canonical `../../skills/` and `../../scripts/lcb.py` with zero copied skills or npm dependencies.

## Hooks & Configuration

- `opencode.json` registers the plugin (`./index.mjs` at repo adapter root, rewritten to `./adapters/opencode/index.mjs` in packed bundles) and canonical `skills.paths`.
- `index.mjs` exports only `default async function lcbOpenCodePlugin(ctx, options)` (strict OpenCode function-only export contract) returning:
  - `config(cfg)`: registers `skills/` and appends narrow `permission.external_directory` allow rules for `scripts/**` and `skills/**`.
  - `"shell.env"`: exports `LCB_ROOT` and `LCB_BIN`.
  - `"tool.execute.before"`: invokes `python3 scripts/lcb.py guard --mode hook-opencode-pretool` when `.lcb/scope.json` is active and throws on deny (`write`, `edit`, `apply_patch`, `multiedit`, `notebook_edit`, `bash`).
  - `event` (`session.idle`): runs `guard --mode hook-opencode-stop` with loop guard and prompts the active session if unverified violations remain.

## Packaging & Inspection

```bash
python3 scripts/lcb.py pack --target opencode --format dir --output /tmp/lcb-oc
(cd /tmp/lcb-oc && HOME=$(mktemp -d) opencode debug config && opencode debug skill)
```
