# ZCode Adapter (Thin Single-Source Stub)

Status: **unverified**: no live ZCode session has run these hooks. `pack --target zcode` needs `--allow-unverified` and records `verification_status: "unverified"`.

This adapter packages `.zcode-plugin/plugin.json` and `hooks/hooks.json` for ZCode 4.0.0 (`zcode 0.18.0`) without duplicating `skills/` or CLI logic.

- Skills are discovered directly from canonical `skills/*/SKILL.md` in packed bundles via `"skills": "./skills"`.
- `hooks/hooks.json` uses ZCode `type: "process"` hooks invoking `python3` with `${CLAUDE_PLUGIN_ROOT}/scripts/lcb.py` (`hook-zcode-pretool` and `hook-zcode-stop`).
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

Register the packed directory in a local `marketplace.json` catalog and install it through ZCode **Settings → Plugin Management**.
