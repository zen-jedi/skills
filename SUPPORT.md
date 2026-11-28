# lcb Support Matrix

Verified against clean-room probes on Linux (`Python 3.14.4`, `git 2.53.0`). Every host status below reflects live binary probes run in isolated `$HOME` / `/tmp` workspaces.

## Tier 0 Runtime Baseline

| Component | Requirement | Status | Notes |
|---|---|---|---|
| `scripts/lcb.py` | Python 3.10+ stdlib only, `git`, POSIX `sh` | Verified | `8` subcommands (`triage`, `scope`, `verify`, `guard`, `ground`, `worktree`, `validate`, `pack`); AST-checked stdlib-only |
| `schemas/` | JSON Schema drafts (`6` files) | Verified | Covers `scope`, `triage_result`, `verify_receipt`, `guard_result`, `ground_result`, `pack_manifest` |
| `adapters/git-hooks/` | POSIX `sh` (`pre-commit`, `pre-push`) | Verified | Delegates to `scripts/lcb.py guard --mode pre-commit\|pre-push`; tested with real `git commit` / `git push` hooks |
| `adapters/github-actions/` | GitHub Actions workflow (`lcb-guard.yml`) | Static / CI Stub | Runs `guard --mode ci --no-require-verify` and `ground --diff ... --check-links` |
| Reproducible `bare.zip` | `lcb.py pack --target bare --format zip` | Verified | `23` files; byte-reproducible (`mtime=0`, `1980-01-01` zip timestamps); archive SHA-256 recorded in [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md) |

## Tier 1 & Tier 2 Host Matrix

| Host / Harness | Version | Tier 1 (Goldfish Spawn) | Tier 2 (Host Hooks / Bundle) | Status | Verified Capabilities & Limits |
|---|---|---|---|---|---|
| `agy` (Antigravity CLI) | `1.5.18` | Verified (`NOT_AVAILABLE` parent isolation; **inherits workspace `AGENTS.md` `#237`**) | Verified (`hooks.json` `PreToolUse` + `Stop`) | **PROBED** | Clean `$TMP_HOME` `agy plugin install .` installs all `4` `lcb-*` skills. `agy plugin validate --strict --json` passes `0` errors / `0` warnings on repo root and packed `--target antigravity` bundle (`24` files; deterministic `antigravity.zip` SHA-256 recorded in [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md)). Parent-only canary passes (`secret_leaked: false`), **but `#237` confirmed**: `agy -p` injects workspace `AGENTS.md` into Goldfish context without file-read tool calls (`agents_md_inherited: true`, `read_agents_via_tool: false`). Tier 2 `--tier2-hooks` (`hooks.json`) passed `t2` gates cleanly at `+9.4%` vs the 3-run Tier 0+1 mean (`+31.4%` vs paired r1). |
| `opencode` | `1.19.3` | Verified (`NOT_VISIBLE` parent isolation; inherits workspace `AGENTS.md`) | Thin bundle (`opencode.json` + `index.mjs`); no native `PreToolUse` hook parity | **PROBED** | `opencode debug skill --pure` discovers all `4` `lcb-*` skills from both in-repo `.agents/skills/` and packed `--target opencode` (`skills.paths: ["./skills"]`). Live free model (`opencode/deepseek-v4.1-flash-free`) executed in-repo `lcb.py triage` (`exit 4`, `stop_for_human`) and `--pure` Goldfish canary returned `NOT_VISIBLE` (while inheriting workspace `AGENTS.md`). **Caveat (`external_directory`)**: if `scripts/` is outside the project directory, headless `opencode run --pure` auto-rejects read calls (`permission requested: external_directory ... auto-rejecting`). |
| `gemini` (Gemini CLI) | `0.47.0` | Untested live (blocked on clean-`$HOME` auth) | Validated bundle (`gemini-extension.json` + `hooks/hooks.json`) | **PARTIAL (PROBED)** | Packed `--target gemini` bundle passes `gemini extensions validate`. Clean `$HOME` `gemini extensions link <bundle> --consent`, `gemini -l`, and `gemini skills list` enable `lcb` and discover all `4` `lcb-*` skills. **Caveats**: untrusted `/tmp` workspaces disable project hooks/agents unless trusted or `--skip-trust` is passed; clean-`$HOME` execution without credentials exits with code `41` requiring `GEMINI_API_KEY`, `GOOGLE_GENAI_USE_VERTEXAI`, `GOOGLE_GENAI_USE_GCA`, or `~/.gemini/settings.json` auth. |
| `pi` | `1.6.0` | Untested live (blocked on clean-`$HOME` auth) | — | **PARTIAL (BLOCKED ON AUTH)** | Clean-`$HOME` invocation (`pi --no-session --no-extensions --skill ./skills -p ...`) exits immediately with `Warning: No models available` and `No API key found for the selected model. Use /login...`. |
| `claude` | — | `UNVERIFIED` | `UNVERIFIED` (`adapters/claude/` thin stub) | **`UNVERIFIED`** | Binary absent on verification host. `pack --target claude` requires `--allow-unverified`. |
| `codex` | — | `UNVERIFIED` | `UNVERIFIED` (`.codex-plugin/plugin.json` generated stub) | **`UNVERIFIED`** | Binary absent on verification host. `pack --target codex` requires `--allow-unverified`. |
| `cursor` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |
| `aider` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |
| `omp` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |
| `muse` | — | `UNVERIFIED` | `UNVERIFIED` | **`UNVERIFIED`** | Binary absent on verification host. |

## Host-Specific Notes & Fail-Closed Guarantees

1. **Tier 1 Goldfish Fail-Closed Rule**: Because both `agy 1.5.18` (`#237`) and `opencode 1.19.3 --pure` automatically load workspace `AGENTS.md` into fresh sessions, `lcb` skills never assume host instruction exclusion. Goldfish bundles (`.lcb/goldfish_bundle.json`) must exclude parent rationalizations, and when no fresh-context spawn mechanism is available or succeeds, skills must report `GOLDFISH_UNAVAILABLE` or `NOT_RUN` (never `"PASS"`).
2. **`agy` `hooks.json` Path Rule**: `adapters/antigravity/hooks.json` intentionally invokes `python3 ./scripts/lcb.py guard --mode hook-pretool|hook-stop` because `agy plugin validate --strict` emits warnings if `$PLUGIN_ROOT` is used.
3. **`opencode` `external_directory` Workaround**: Keep `scripts/` and `schemas/` inside the target repository or explicitly allow the external scripts path in `opencode.json` (`permission.external_directory` / `references`) so headless runs do not auto-reject tool reads.
4. **Verification Evidence**: Raw canary and eval logs live under [`tests/scenarios/results/`](tests/scenarios/results/) (specifically [`canaries.jsonl`](tests/scenarios/results/canaries.jsonl) and [`canaries_agy.jsonl`](tests/scenarios/results/canaries_agy.jsonl)). See [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md) for the full benchmark, discovery confusion matrix, and canary breakdown.
