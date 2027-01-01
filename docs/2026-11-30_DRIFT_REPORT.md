# EGM Drift Report

## adapters/git-hooks/README.md

No drift detected.

## adapters/opencode/README.md

- **Uncovered internal helper/fallback details in `adapters/opencode/index.mjs`:**
  - `ADAPTER_DIR` is defined in `adapters/opencode/index.mjs`, and `SKILLS_DIR` falls back from `<PACKAGE_ROOT>/skills` to `<ADAPTER_DIR>/skills` (`existsSync`), which is omitted from `adapters/opencode/README.md` (lines 10, 14).
  - `runGuard` in `adapters/opencode/index.mjs` catches execution errors and parses `err.stdout` when trimmed stdout starts with `{` to extract a JSON `{ decision }` object before falling back to `{ decision: "deny" }`; `adapters/opencode/README.md` describes only the execution error / malformed output `{ decision: "deny" }` fallback (line 23).
  - `adapters/opencode/README.md` omits `cwd` fallback precedence (`ctx?.directory || ctx?.worktree || process.cwd()` in `"tool.execute.before"` vs `ctx?.directory || ctx?.worktree || baseCwd` in `event`) and `sessionID` fallback (`event?.properties?.sessionID || event?.sessionID || "default"`).
- **Omitted manifest key coverage in `adapters/opencode/package.json`:**
  - `adapters/opencode/README.md` (line 17) enumerates `name`, `version`, `type`, `main`, and `license`, omitting the `description` key present in `adapters/opencode/package.json`.

## adapters/README.md

No drift detected.

## scripts/README.md

No drift detected.

## scripts/lib/README.md

- **Missing public constant & fallback extractor coverage in `scripts/lib/ground.py`:**
  - Public extension constants defined in `scripts/lib/ground.py` (`PY_EXTENSIONS`, `TS_EXTENSIONS`, `TSX_EXTENSIONS`, `MD_EXTENSIONS`, `JSON_EXTENSIONS`, `SOURCE_EXTENSIONS`) are not referenced in `scripts/lib/README.md`.
  - `scripts/lib/README.md` (line 19) omits `_extract_regex_fallback_symbols`, which `_extract_symbols_for_text` invokes as its fifth symbol extractor for non-Python/TS/Markdown/JSON files.
- **Incomplete CLI flag/choice coverage in `scripts/lib/guard.py`, `worktree.py` (same directory), and `scripts/lib/pack.py`:**
  - `scripts/lib/README.md` (line 15) omits flag lists for `scope lock-tests` (`--scope`, `--ref`, `--paths`/`--tests`), `scope show` (`--scope`), and positional `cmd` (`REMAINDER`) on `verify`.
  - `scripts/lib/README.md` (line 21) omits flags for `worktree` subcommands (`create`: positional `name` / `--name`, `--base`, `--path`; `status`: `--path`; `land-check` and `remove`: required `--path`, `--into`).
  - `scripts/lib/README.md` (line 23) omits explicit choices for `pack` (`--target`: `bare|antigravity|gemini|opencode|zcode|claude|codex|all`; `--format`: `dir|zip|tar.gz`), and line 34 omits `broken_symlink` validation plus `.json` parsing and embedded `"Use when"` frontmatter checks in `_validate_adapters_single_source`.

## README.md

- **`Skills` table `Body Bytes` off by 1 byte vs `_parse_frontmatter` + `len(body.encode("utf-8"))` (`scripts/lib/pack.py:832`):**
  - `skills/lcb-triage-gate/SKILL.md`: `README.md` (line 39) lists `2,152` vs `2,153` actual (`Body Words` `276` and `SHA-256` match).
  - `skills/lcb-characterize-refactor/SKILL.md`: `README.md` (line 40) lists `3,036` vs `3,037` actual (`Body Words` `372` and `SHA-256` match).
  - `skills/lcb-state-audit/SKILL.md`: `README.md` (line 41) lists `2,747` vs `2,748` actual (`Body Words` `351` and `SHA-256` match).
  - `skills/lcb-harness-ratchet/SKILL.md`: `README.md` (line 42) lists `2,160` vs `2,161` actual (`Body Words` `288` and `SHA-256` match).
- **Top-level non-code directory index coverage:**
  - `README.md` `## Subdirectories & System Boundaries` (lines 13–20) indexes `scripts/`, `adapters/`, and `skills/lcb-*`; top-level directories `schemas/` (`6` JSON schema files), `docs/`, and `tests/` are referenced only in `### Tier Architecture`, `## System Overview`, and `## Clean-Room Evaluation Summary`.
