# Commands
- Dev deps: `python3 -m pip install -r requirements-dev.txt` (P0.U1 creates it; before that: `pip install pytest jsonschema pyyaml ruff`)
- All tests: `HOME=$(mktemp -d) python3 -m pytest -q -p no:cacheprovider tests --ignore=tests/acceptance`
- One acceptance file: `HOME=$(mktemp -d) python3 -m pytest -q -p no:cacheprovider tests/acceptance/phase0/test_u3_policy.py`
- Lint: `ruff check scripts tests`
- Self-check: `python3 scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions`
- Approval tests need `ssh-keygen` on PATH.

# Process
- Take the first unchecked unit in [the progress log](docs/PROGRESS.md). Its phase heading names the specification. Work on one unit per session.
- A unit is done when its acceptance file passes and the Stop hook is clean. Then one commit `feat(p0.uN): ...` that also ticks its line in `docs/PROGRESS.md`.
- Before `/clear`: `mkdir -p .review && git show HEAD > .review/unit.diff`, then ask the `reviewer` subagent to review the unit. Fix what it reports in a follow-up commit.
- Frozen for you: `tests/acceptance/`, `docs/specs/`, `.claude/`, this file. If a frozen test looks wrong, write why in `docs/FOLLOWUPS.md` and stop. Do not work around it.
- Anything outside the current unit goes into `docs/FOLLOWUPS.md` as one line, not into the code.
- Existing tests in `tests/unit/` may change only where the unit's contract changes the behavior they pin. Never delete an assertion to get green; list changed tests and the reason in the commit body.

# Not obvious from the code
- `scripts/**/*.py` must stay stdlib-only (`validate` enforces it). Test-only deps belong in `requirements-dev.txt`.
- No root `AGENTS.md` or `GEMINI.md` (`validate` rejects them). `.claude/` and this file are not shipped by `pack`.
- Skill bodies have a word budget under `validate --strict`; re-run it after touching `skills/`.
- Claude Code hook payloads (`tool_name` / `tool_input`) use `guard --mode hook-claude-pretool`. Antigravity uses `hook-pretool`.
- When a unit changes a gate (hook, CI, verify), show it catching a planted failure and show the collected test count.
