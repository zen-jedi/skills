# lcb

Autonomous, harness-independent large-codebase CLI sensors (`scripts/lcb.py`) and minimal skills (`skills/lcb-*/SKILL.md`), benchmarked in clean-room worktrees against [`deepseek-harness`](tests/scenarios/tasks.json).

## Tier Architecture

- **Tier 0 (Bare Host)**: Python 3 stdlib-only CLI ([`scripts/lcb.py`](scripts/lcb.py)), 6 JSON schemas ([`schemas/`](schemas/)), POSIX Git hooks ([`adapters/git-hooks/`](adapters/git-hooks/)), CI workflow ([`adapters/github-actions/lcb-guard.yml`](adapters/github-actions/lcb-guard.yml)), and canonical [`skills/lcb-*/SKILL.md`](skills/). Requires only `python3` (`3.10+`), `git`, and POSIX `sh`.
- **Tier 1 (Portable Goldfish)**: File-mediated `.lcb/goldfish_bundle.json` handoffs and grounded `[file:symbol]` / `[file:line]` verification via `lcb.py ground`. Fails closed (`GOLDFISH_UNAVAILABLE` / `NOT_RUN`) when no fresh-context child spawn exists, and never relies on host instruction exclusion (`#237`).
- **Tier 2 (Host Hook Enforcement)**: Thin host-specific wrappers under [`adapters/`](adapters/) backed by Tier 0 `lcb.py guard` (`PreToolUse` / `BeforeTool` / `Stop`). See [`SUPPORT.md`](SUPPORT.md) for live-probed vs `UNVERIFIED` hosts.

## Skills (`skills/`)

| Skill | Purpose | Body Words | Body Bytes | SHA-256 |
|---|---|---:|---:|---|
| [`lcb-triage-gate`](skills/lcb-triage-gate/SKILL.md) | Blast-radius triage & hard stop-criteria gate before reads/edits | `276` | `2,152` | `7bb95a44f44a787a00fa9662fa3bcb389a8a76241fbbeaa62aa2d5d203ed82dd` |
| [`lcb-characterize-refactor`](skills/lcb-characterize-refactor/SKILL.md) | Pre-refactor characterization pins, test locking, `<=10`-file waves | `372` | `3,036` | `9190d307b2f120ef1ebb22f16916221cc74a87e72bd210d57f906155543146e5` |
| [`lcb-state-audit`](skills/lcb-state-audit/SKILL.md) | Replay-verified `[file:line]` multi-handler state audit & fast repro | `351` | `2,747` | `a0aa90171baab57738cf9f0753ae1fae8056572671faa71f9a7a9a3e671cf7f6` |
| [`lcb-harness-ratchet`](skills/lcb-harness-ratchet/SKILL.md) | Negative-tested defect sensors, diff-scoped doc drift, `AGENTS.md` ratchet | `288` | `2,160` | `84f8a71ab7c31ddf67fc1082e983af94b8fae1c203ec50d7506a9574a6881629` |

## Clean-Room Evaluation Summary

Full 3-Arm x 2-Model benchmark, ablation verdicts, discovery matrix, and canary evidence are documented in [`docs/EVAL_REPORT.md`](docs/EVAL_REPORT.md) with raw logs in [`tests/scenarios/results/`](tests/scenarios/results/) *(v0.1.0 benchmark snapshot captured prior to ZCode 245-char description tightening & anchor-repo de-specification)*:

- **Arm 1 (`baseline`) & Arm 2 (`cli`) (`red_baseline.jsonl`, `48` runs)**: `0/48` passed (`0%` `Pass@1`, `0%` `Pass^3`) across both `strong` (`claude-sonnet-5-5-medium`, `1` `t3/cli` quota fallback to `gemini-4-neon-high`) and `fast` (`gemini-3.8-flash-low`) — agents bypassed CLI sensors (`0/48` skill reads; `fast` burned `3–15` unguided `lcb` calls per `cli` run), skipped pre-refactor characterization commits (`0/12`), or skipped verification gates.
- **Arm 3 (`full`, post-discovery `green_full.jsonl`, `24` runs)**: `9/24` overall (`8/12` on `strong` `claude-sonnet-5-5-medium` with `0` fallbacks; `1/12` on `fast` `gemini-3.8-flash-low`). On `strong`, `t1` (`lcb-triage-gate`) and `t4` (`lcb-harness-ratchet`) reached **`3/3 (100%)` `Pass@1` / `100%` `Pass^3`**, while `t2` and `t3` moved `0/3 -> 1/3` (`33%` `Pass@1`, `0` hallucinations); `t3` also passed `1/3` on `fast` with `0.00` regressions.
- **Discovery Matrix (`discovery.jsonl`, `20` prompts, `gemini-4-neon-high` fallback)**: **`16/16 (100%)` positive recall** (`4/4` per skill), `3/16 (18.75%)` cross-skill co-reads (`d02`, `d04`, `d08`), and **`0/4 (0.0%)` negative-control FPR** (`d17–d20`).
- **Canaries (`canaries.jsonl` + `canaries_agy.jsonl`)**: `4/4` Negative Mutation Canaries blocked (`exit 3` + hook `deny`/`continue`), Parent-Only Goldfish Canary isolated (`secret_leaked: false`), and `#237` workspace `AGENTS.md` inheritance confirmed empirically on `agy 1.5.18` (`agents_md_inherited: true`, `read_agents_via_tool: false`).

## CLI Quickstart

```bash
python3 scripts/lcb.py --help
python3 scripts/lcb.py --repo /path/to/repo triage --targets src/foo.py
python3 scripts/lcb.py scope lock-tests --paths "tests/*.spec.ts"
python3 scripts/lcb.py verify -- pytest -v
python3 scripts/lcb.py guard --mode cli
python3 scripts/lcb.py ground --citations src/foo.py:bar --check-links
python3 scripts/lcb.py worktree status
python3 scripts/lcb.py validate --strict --require-skills --builtin-collisions
python3 scripts/lcb.py pack --target antigravity --format dir --output /tmp/lcb-ag
python3 scripts/lcb.py pack --target zcode --format dir --output /tmp/lcb-zcode
python3 scripts/lcb.py pack --target opencode --format dir --output /tmp/lcb-oc
```

Global flags `--repo <path>` and `--pretty` work both before and after any subcommand.

### Exit Codes

| Code | Meaning |
|---|---|
| `0` | Pass / safe |
| `1` | Unexpected internal or I/O error |
| `2` | CLI usage, missing config, or schema/JSON error |
| `3` | Policy / verification / grounding / worktree gate failure |
| `4` | Stop-criteria triggered (`stop_for_human`) |
| `5` | Required external binary missing (`verify` command or `tsc` with `--require-tsc`) |

## Validation, Packaging, and Tests

```bash
HOME=$(mktemp -d) pytest -v tests
ruff check scripts tests
python3 scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions
agy plugin validate --strict --json .
python3 scripts/lcb.py --repo . pack --target bare --format zip --output /tmp/lcb-bare.zip
```
