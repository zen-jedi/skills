# P10.U2 — Specify `Lane: Plan` in triage and `lcb-triage-gate`

Round 2 draft for owner review. Read the shared contracts and owner decisions in `docs/drafts/phase-10.md`. Repository evidence below refers to `aa3f783`.

**Dependencies.** Independent. `U2` alone owns `scripts/lib/triage.py` and `skills/lcb-triage-gate/SKILL.md` (disjoint from `U1` and `U3–U7`).

**May touch.** `scripts/lib/triage.py` and `skills/lcb-triage-gate/SKILL.md`. Zero lines in `scripts/lib/guard.py`. `schemas/scope.schema.json` and `schemas/triage_result.schema.json` remain unchanged.

## Contract

Retain `"plan"` in `schemas/scope.schema.json:52` and `schemas/triage_result.schema.json:37` and specify concrete `Lane: Plan` behavior in both `scripts/lib/triage.py` and `skills/lcb-triage-gate/SKILL.md` per Owner Decision 4 (8 December 2026):

1. **Structured lane contract in `scripts/lib/triage.py`.** Define `PLAN_LANE_MIN_FILES = 2`, `PLAN_LANE_MAX_FILES = 3`, and `_lane_guidance(lane, verification_cmd=...)`, preserving `RELEASABLE_LANES = frozenset({"direct", "plan", "wave"})` so `plan` scopes remain releasable on a clean tree via `scope release`. Emit additive top-level fields `plan_required` (`bool`) and `next_steps` (`list[str]`) in every `triage` JSON result (valid against `schemas/triage_result.schema.json`, which permits additive properties):
   - **`plan`** (`2–3` impacted non-test files in `1` package, including via temporal coupling, with no unapproved hard stop): `plan_required: true`, `scope.wave_id: null`, and explicit `next_steps` requiring a brief single-package edit plan (impacted files, edit order, verification oracle) before editing source files (no multi-wave slicing), optional `scope lock-tests` when refactoring shared behavior, staying within `allowed_paths`, running `verify` and `guard --mode cli`, and releasing on a clean tree via `scope release`.
   - **`direct`** (`<= 1` impacted non-test file in `1` package, no unapproved hard stop): `plan_required: false`, `scope.wave_id: null`, direct edit inside `allowed_paths`, `verify`, `guard`, and `scope release`.
   - **`wave`** (`>= 4` impacted non-test files or `>= 2` packages, no unapproved hard stop): `plan_required: false`, `scope.wave_id: 1`, bounded waves (`<= 10` non-test files/wave), `scope lock-tests`, `verify`, `guard`, and `scope release`.
   - **`stop_for_human`** (any unapproved hard stop, overriding `plan`): `plan_required: false`, `scope.allowed_paths: []`, no edits, report triggered criteria and `approval_request.message` for human signing (`--approval <tag>`).
2. **Skill contract in `skills/lcb-triage-gate/SKILL.md`.** Add the explicit `Lane: Plan` rule (`2-3 non-test files in 1 package` -> `Lane: Plan`, `plan_required: true`, `wave_id: null`, brief single-package edit plan before editing, `scope lock-tests` when refactoring shared behavior, `verify`, `guard`, `scope release`) and reference `plan_required` / `next_steps` in Step 3 (`Scope Contract`). Preserve frontmatter `description` (`234 <= 245` chars) and keep body within both `validate --strict` (`<= 450` words, `<= 400` target) and `tests/scenarios/test_scenarios.yaml` (`max_words: 280`; final body count **`275` words**).

## Evidence and acceptance

FOLLOWUPS `L199`. Verified code sites at `aa3f783`: `scripts/lib/triage.py:1424,1980-1989,2070-2098`, `skills/lcb-triage-gate/SKILL.md:19-28`, `schemas/scope.schema.json:52`, `schemas/triage_result.schema.json:37`, and `tests/scenarios/test_scenarios.yaml:6` (`max_words: 280`).

Owner Decision 4 (8 December 2026). On `aa3f783 + U2`, `tests/unit/test_triage.py`, `tests/unit/test_scenarios_yaml.py`, `tests/unit/test_adapter_parity.py`, and `validate --strict --require-skills --builtin-collisions` all pass with 0 errors and 0 warnings; `ruff check` is clean; `scripts/lib/guard.py` remains untouched (`2,433` lines, `+0`). Combined `aa3f783 + U1 + U2` applies cleanly with zero conflicts and passes all acceptance and unit checks together.

Acceptance file: `docs/drafts/acceptance/phase10/test_u2_plan_lane.py`. Move the entire acceptance directory when the owner freezes the phase.

| Control | Result |
|---|---|
| Unchanged implementation (`aa3f783`) | 9 failed, 0 passed, 0 skipped |
| With `p10u2-prototype.diff` | 9 passed, 0 skipped |
| Prototype size | 57 added and 18 removed lines (`+0` in `scripts/lib/guard.py`) |
| `skills/lcb-triage-gate/SKILL.md` budget | `275` body words (`<= 280` scenario cap, `<= 400` target, `<= 450` strict), `234`-char description |
| Mutant M1: disable `"plan"` branch in `triage.py:_lane_guidance` | 9 collected / 4 failed (`test_u2_plan_lane.py:153`, `:193`, `:279`) |
| Mutant M2: drop `Lane: Plan` rule from `skills/lcb-triage-gate/SKILL.md` | 9 collected / 1 failed (`test_u2_plan_lane.py:297`: `assert "Lane: Plan" in body`) |
