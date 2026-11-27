# lcb

Autonomous, harness-independent large-codebase CLI sensors and skills.

## Tier Architecture

- **Tier 0 (Bare Host)**: Python 3 stdlib-only CLI (`scripts/lcb.py`), JSON schemas (`schemas/`), Git hooks (`adapters/git-hooks/`), CI gates, and canonical `skills/lcb-*/SKILL.md`. Requires only `python3`, `git`, and POSIX `sh`.
- **Tier 1 (Portable Goldfish)**: Fresh-context verification and audit protocol over file-mediated bundles and grounded `[file:symbol]` / `[file:line]` citations. Fails closed (`GOLDFISH_UNAVAILABLE`) when no fresh-context child spawn exists.
- **Tier 2 (Host Hook Enforcement)**: Optional host-specific `PreToolUse` / `Stop` wrappers (`adapters/`) backed by Tier 0 `lcb.py guard`, Git hooks, and CI.

## CLI Quickstart

```bash
python3 scripts/lcb.py --help
python3 scripts/lcb.py --repo /path/to/repo triage --targets src/foo.py
python3 scripts/lcb.py verify -- pytest -v
python3 scripts/lcb.py guard --mode cli
python3 scripts/lcb.py ground --citations src/foo.py:bar
python3 scripts/lcb.py worktree status
python3 scripts/lcb.py validate --strict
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

## Running Tests

```bash
HOME=$(mktemp -d) pytest -v
```
