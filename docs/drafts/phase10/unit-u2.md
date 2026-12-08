# P10.U2 — Specify `Lane: Plan` in triage and `lcb-triage-gate`

Round 3 draft for owner review. Read the shared contracts and owner decisions in `docs/drafts/phase-10.md`. Repository evidence below refers to `aa3f783`.

**Dependencies.** Independent. `U2` alone owns `scripts/lib/triage.py`, `skills/lcb-triage-gate/SKILL.md`, and `tests/scenarios/test_scenarios.yaml` (disjoint from `U1` and `U3–U7`).

**May touch.** `scripts/lib/triage.py`, `skills/lcb-triage-gate/SKILL.md`, and `tests/scenarios/test_scenarios.yaml`. Zero lines in `scripts/lib/guard.py`. `schemas/scope.schema.json` and `schemas/triage_result.schema.json` remain unchanged.

## Contract

Retain `"plan"` in `schemas/scope.schema.json:52` and `schemas/triage_result.schema.json:37` and specify concrete `Lane: Plan` behavior in both `scripts/lib/triage.py` and `skills/lcb-triage-gate/SKILL.md` per Owner Decision 4 (8 December 2026) and Claude Round-2 Issue 11:

1. **Structured lane contract and prefixed hints in `scripts/lib/triage.py`.** Define `PLAN_LANE_MIN_FILES = 2`, `PLAN_LANE_MAX_FILES = 3`, and `_lane_guidance(lane, verification_cmd=..., root=...)`, preserving `RELEASABLE_LANES = frozenset({"direct", "plan", "wave"})` so `plan` scopes remain releasable on a clean tree via `scope release`. Route every `next_steps` string through `sandbox.name_lcb_commands` (recording `root` via `sandbox.set_hint_root` so every backticked lcb command starts with the exact `lcb_prefix(root)` = `python3 <abs lcb.py> --repo <abs root>`, matching `docs/specs/phase-5.md:34` and never emitting bare `lcb.py ...`). Emit additive top-level fields `plan_required` (`bool`) and `next_steps` (`list[str]`) in every `triage` JSON result (valid against `schemas/triage_result.schema.json`, which permits additive properties):
   - **`plan`** (`2–3` impacted non-test files in `1` package, including via temporal coupling, with no unapproved hard stop): `plan_required: true`, `scope.wave_id: null`, and explicit `next_steps` directing a short single-package edit plan in the reply (impacted files, edit order, verification oracle) before editing source files (no multi-wave slicing; noting `plan_required` is advisory and not enforced by `guard.py`), optional prefixed `scope lock-tests` when refactoring shared behavior, staying within `allowed_paths`, running prefixed `verify` and `guard --mode cli`, and releasing on a clean tree via prefixed `scope release`.
   - **`direct`** (`<= 1` impacted non-test file in `1` package, no unapproved hard stop): `plan_required: false`, `scope.wave_id: null`, direct edit inside `allowed_paths`, prefixed `verify`, `guard`, and `scope release`.
   - **`wave`** (`>= 4` impacted non-test files or `>= 2` packages, no unapproved hard stop): `plan_required: false`, `scope.wave_id: 1`, bounded waves (`<= 10` non-test files/wave), prefixed `scope lock-tests`, `verify`, `guard`, and `scope release`.
   - **`stop_for_human`** (any unapproved hard stop, overriding `plan`): `plan_required: false`, `scope.allowed_paths: []`, no edits, report triggered criteria and `approval_request.message` for human signing (`lcb-approve <id>`), and re-run prefixed `triage --approval <tag>` or `scope release --approval <tag>`.
2. **Additive skill contract in `skills/lcb-triage-gate/SKILL.md` (no unrelated rewrites).** Starting from `aa3f783`, leave every unrelated rule intact (`CLI Resolution`, Step 1, `stop_for_human`, `IF non_hotspot OR (<3 coupled states AND linear dataflow): set Lane: Direct.`, `Stop-for-Human`, `Wave`, Verdict items 1–3, and all three `## Rationalization Red Flags`). Add one concise `Lane: Plan` bullet under Step 2 stating that `triage`'s `lane` field wins when rules overlap, that the short edit plan goes in the reply before editing, and that `plan_required` is advisory and not enforced by `guard.py`, and mention `plan_required` / `next_steps` in Step 3 (`Scope Contract`). Preserve frontmatter `description` (`234 <= 245` chars) and update `tests/scenarios/test_scenarios.yaml:6` `max_words` from `280` (which left 1 word above `aa3f783`'s `279`-word body) to `335` so the skill stays cleanly within both `tests/scenarios/test_scenarios.yaml` (`331 <= 335` words) and `validate --strict` (`<= 400` target, `<= 450` strict).

## Evidence and acceptance

FOLLOWUPS `L199`. Verified code sites at `aa3f783`: `scripts/lib/triage.py:1424,1980-1989,2070-2098`, `scripts/lib/sandbox.py:78-97`, `skills/lcb-triage-gate/SKILL.md:19-34` (`279` words), `schemas/scope.schema.json:52`, `schemas/triage_result.schema.json:37`, and `tests/scenarios/test_scenarios.yaml:6` (`max_words: 280`).

On `aa3f783 + U2`, `tests/unit/test_triage.py`, `tests/unit/test_scenarios_yaml.py`, `tests/unit/test_sandbox.py`, and `tests/unit/test_adapter_parity.py` (`121` tests) plus `validate --strict --require-skills --builtin-collisions` all pass with 0 errors, 0 warnings, and 0 skips; `ruff check` is clean; `scripts/lib/guard.py` remains untouched (`2,433` lines, `+0`). Combined `aa3f783 + U1 + U2` applies cleanly with zero conflicts and passes all `23` acceptance tests (`14` U1 + `9` U2) and strict validation together.

Acceptance file: `docs/drafts/acceptance/phase10/test_u2_plan_lane.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 9 failed, 0 passed, 0 skipped |
| With `p10u2-prototype.diff` | 9 passed, 0 skipped |
| Prototype size | 52 added and 4 removed lines (`+0` in `scripts/lib/guard.py`) |
| `skills/lcb-triage-gate/SKILL.md` budget | `331` body words (`<= 335` scenario cap, `<= 400` target, `<= 450` strict), `234`-char description, zero unrelated rules altered |
| Mutant `U2-M1`: disable `"plan"` guidance branch in `triage.py:_lane_guidance` | 9 collected / 4 failed (`test_u2_plan_lane.py:182`, `:225`, `:319`) |
| Mutant `U2-M2`: emit bare unprefixed `next_steps` (bypass `sandbox.name_lcb_commands`) | 9 collected / 8 failed (`test_u2_plan_lane.py:101` via `:153`, `:187`, `:227`, `:258`, `:284`, `:320`) |
| Mutant `U2-M3`: drop `Lane: Plan` rule from `skills/lcb-triage-gate/SKILL.md` | 9 collected / 1 failed (`test_u2_plan_lane.py:345`: `assert "Lane: Plan" in body`) |
