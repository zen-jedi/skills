# P11.U5 — Canonical skills 4 -> 7 and an honest `run_eval.py`

Status: draft for owner review. Base is `6fa79f7` plus the P11.U0 replacements. Line references are to the tree at `fdb0ca7` (identical to `6fa79f7` outside `docs/`).

**Closes.** Owner decision D3 (seven orthogonal lifecycle skills, `docs/FOLLOWUPS.md:240`), FOLLOWUPS line 207 (`lcb-state-audit` needs a scope-free goldfish bundle), line 235 (`lcb_calls` and the t1 `cross_package_importers` criterion over-count) and the offline half of line 236 (discovery must score every canonical skill and report an exact single-skill match rate). The live discovery re-run that line 236 asks for needs model access and stays a human check.

**Dependencies.** `P11.U2` (`door_kind` exists for `lcb-spec-plan` and `lcb-triage-gate` to name), `P11.U3` (`prove-test` must exist, because acceptance checks that every lcb command a skill names is a real subcommand and every long flag a real flag), `P11.U4` (owns `scripts/lib/pack.py`: the `245`-character description limit and the agentskills.io name rule in `validate`). U5 does not rely on U4's code: its acceptance file checks the 245-character and name rules itself. Ordered after `P11.U3` and `P11.U4` on `README.md`.

**May touch.** `skills/lcb-spec-plan/SKILL.md` (new), `skills/lcb-greenfield-build/SKILL.md` (new), `skills/lcb-deep-review/SKILL.md` (new), `skills/lcb-triage-gate/SKILL.md`, `skills/lcb-characterize-refactor/SKILL.md`, `skills/lcb-state-audit/SKILL.md`, `skills/lcb-harness-ratchet/SKILL.md`, `README.md` (the `## Skills` section and the per-skill layout bullets only), `tests/scenarios/test_scenarios.yaml`, `tests/scenarios/tasks.json`, `tests/scenarios/run_eval.py`, `tests/unit/test_scenarios_yaml.py`, `tests/unit/test_eval_runner.py`. Not touched: `scripts/**` (no CLI change; `scripts/lib/guard.py` `+0`), `SUPPORT.md`, `scripts/lib/README.md` (`0` words), `adapters/**` (every adapter points at the `skills/` directory as a whole, `tests/unit/test_adapter_parity.py:29`, so new skills need no adapter file).

## Contract

### 1. Seven canonical skills

`skills/` holds exactly `lcb-spec-plan`, `lcb-triage-gate`, `lcb-greenfield-build`, `lcb-characterize-refactor`, `lcb-state-audit`, `lcb-deep-review` and `lcb-harness-ratchet`, one lifecycle phase each (outline section 2). Every `SKILL.md`:

- is at most `45` lines and at most `400` body words (the `validate` target, so `validate --strict` stays at `0` warnings), and at most its `max_words` in `tests/scenarios/test_scenarios.yaml` (`<= 400`; `lcb-triage-gate` keeps `335`, which frozen `tests/acceptance/phase10/test_u2_plan_lane.py:342` reads);
- has a frontmatter `name` equal to its directory and matching `^[a-z0-9]+(?:-[a-z0-9]+)*$`;
- has a `description` of at most `245` characters that starts with `Use when` and contains `Do NOT use for`; the text after `Do NOT use for` differs between all seven skills;
- keeps the four-step CLI resolution sentence in this order on one line: `../../scripts/lcb.py`, `./scripts/lcb.py`, `$LCB_ROOT/scripts/lcb.py`, `$LCB_BIN`, plus `python3 <lcb_root>/scripts/lcb.py --repo .`;
- has no match of `_ANCHOR_HARDCODES_RE` (`tests/unit/test_scenarios_yaml.py:190`; the acceptance file holds a literal copy so the unit test cannot loosen it);
- names only lcb commands that exist: for every backticked `... lcb.py [--repo X] [--pretty] <subcommand> [<action>] [--flag ...]`, the subcommand is in `lcb.py --help`, the action (when the subcommand has actions) is one of them, and every long flag before `--` appears in that command's `--help`.

Minimum lifecycle anchors (a skill may name more):

| Skill | Must name |
|---|---|
| `lcb-spec-plan` | `project spec-check` |
| `lcb-triage-gate` | `triage` |
| `lcb-greenfield-build` | `project init`, `project accept` |
| `lcb-characterize-refactor` | `scope lock-tests`, `prove-test` |
| `lcb-state-audit` | `goldfish pack` (every occurrence with `--no-scope`), `prove-test` |
| `lcb-deep-review` | `review`, `ground` |
| `lcb-harness-ratchet` | `ground` |

`lcb-deep-review` is read-only: its description or body says `read-only`, the body names `unverified_extra`, and it never names `git commit`, `git push`, `git add`, `scope lock-tests`, `worktree create`, `run start`, `project init` or `project build`.

`lcb-triage-gate` keeps every property frozen `tests/acceptance/phase10/test_u2_plan_lane.py` reads (`Lane: Plan`, `plan_required`, `not enforced`, `non_hotspot`, `Lane: Direct`, `## Rationalization Red Flags` and both red-flag sentences). Any skill that mentions `goldfish_bundle` keeps naming `goldfish pack` (frozen `tests/acceptance/phase0/test_u8_false_blocks.py:52`).

### 2. Docs and scenario sync

- `README.md` `## Skills` says `7` canonical skills and its table lists exactly the seven `skills/<name>/SKILL.md` rows, with no volatile byte or SHA-256 column. `validate --strict --require-skills --builtin-collisions` exits `0` with `errors: []`, `warnings: []`, `skills_checked: 7`. A README whose table lacks the `lcb-deep-review` row exits `3` with `doc_skill_count_drift` on `README.md` (existing check, `scripts/lib/pack.py:_validate_doc_drift`).
- `tests/scenarios/test_scenarios.yaml` lists all seven skills. Each has `>= 2` positive triggers (`expected_skill` = the skill) and `>= 2` negative triggers. A negative trigger's `expected_skill` is `null` (nothing fires) or another canonical skill: a **cross-boundary trap** that the neighbouring skill owns. Every skill has at least one trap. Trigger ids are unique.
- `tests/scenarios/tasks.json`: the full-eval `tasks` (`t1`..`t4`) are unchanged and target a subset of the seven skills. `discovery_prompts` has `>= 2` positives for each of the seven skills and `>= 4` null negatives, unique ids, and no prompt contains `lcb-`.
- `tests/unit/test_scenarios_yaml.py` checks seven skills, accepts cross-boundary negatives, requires `task targets <= yaml skills`, requires the discovery targets to equal the yaml skills, and expects `skills_checked == 7`.

### 3. `tests/scenarios/run_eval.py` honesty

- New `lcb_subcommands(cmd_line: str) -> list[str]`: splits the line with `shlex` (punctuation-aware) at `&&`, `||`, `;`, `|`, `&`, and returns the top-level subcommand of every argv segment that runs lcb, either as `python* [interpreter options] <path>/lcb.py ...` or as `<path>/lcb.py ...` in argv[0]. Global `--repo X` and `--pretty` are skipped. A segment whose argv[0] is anything else (`ls`, `find`, `grep`, `cat`, `echo`), a `--help`/`-h` before `--`, or a line shlex cannot split counts nothing.
- `parse_agy_run_artifacts` records a `run_command` line in `lcb_calls` only when `lcb_subcommands(line)` is non-empty (replaces the substring test at `tests/scenarios/run_eval.py:666`).
- New `t1_cross_package_importers(text: str) -> bool`, used for the t1 criterion `cross_package_importers` (replaces `tests/scenarios/run_eval.py:779`): true only when the text names the session package (`packages/core/session` or `dsh-session`) and holds a count bound to an importer noun, either `<N> [up to two words] importers|consumers|callers|dependents` or `fan-in|importers|consumers [of|is|=|:] <N>`. A 4-digit year (`1900`..`2039`, matching `tests/scenarios/run_eval.py`; the narrower ceiling keeps the anchor's real count `2058` a count and must rise as real dates approach it), a number preceded by `#`, or a bare number does not count.
- `run_discovery_eval` scores the skills found under `<lcb_repo>/skills/*/SKILL.md` instead of the hardcoded four (`tests/scenarios/run_eval.py:1531`), and its summary adds `exact_single_skill_match` (share of positive prompts whose triggered skills are exactly `[expected_skill]`, rounded to 4 places) next to `positive_recall` (`tests/scenarios/run_eval.py:1629`).

No new CLI subcommand, schema, exit code or `lcb` error code; the README gate reuses `doc_skill_count_drift`.

## Acceptance

`test_u5_seven_skills_and_eval.py` (`60` items). Planted controls inside the file:

- a synthetic well-formed skill passes the shape checker, and eight planted defects (46 lines, 401 body words, 246-character description, missing `Do NOT use for`, no `Use when`, reversed resolution order, `vitest` hardcode, `lcb--planted-skill` name) each produce exactly their own code;
- a planted text naming `triage --no-such-flag`, `frobnicate` and `scope unlock-everything` yields exactly those three problems while `goldfish pack --no-scope` passes;
- a README copy without the `lcb-deep-review` table row fails `validate --strict` with exit `3` and `doc_skill_count_drift`;
- the `lcb-deep-review` body plus a planted `git commit` is caught by the read-only rule;
- seven non-invocations (`ls`, `find`, `ps | grep`, `cat`, `echo "..."`, `lcb.py --help`, `lcb.py scope --help`) are not lcb calls, and three real invocations (absolute path, `cd && python3 -I ... --pretty --repo ... verify -- ...`, direct `./scripts/lcb.py guard`) are, in order;
- t1 rejects a date (`2026-12-09`), an issue number (`#237`), a bare `237` and a year followed by an unrelated count, through both the function and the public `evaluate_task_oracle` dispatcher;
- a discovery run where the `lcb-spec-plan` prompt reads two skills scores recall `1.0` but `exact_single_skill_match == 0.5` and misfire rate `0.5`.

Positive regression controls that pass on base: the four existing skills keep the canonical shape and name only existing commands; `goldfish pack --no-scope` works without a scope while plain `goldfish pack` exits `2` `missing_scope`; the shape and reference checkers accept good input.

There is no test-running gate in this unit; `test_this_file_collects_expected_count` asserts the file collects `60` items.

## Mutants

Each mutant applied alone to the prototype (`p11u5-prototype.diff` on `6fa79f7` + U0 + a U3 stand-in that only registers the `prove-test` parser):

| ID | Mutation | Expected killing test |
|---|---|---|
| U5-M1 | `lcb_calls` back to the `"lcb.py" in cmd_line` substring test | `test_lcb_calls_count_only_real_subcommand_invocations` |
| U5-M2 | t1 accepts the old bare numbers `167`, `237`, ... | `test_t1_cross_package_importers_needs_a_bound_count` |
| U5-M3 | `lcb_subcommands` counts `--help` | `test_lcb_subcommands_parses_argv_with_shlex` |
| U5-M4 | discovery back to the four hardcoded skill names | `test_discovery_scores_every_canonical_skill_and_exact_single_match` |
| U5-M5 | drop `exact_single_skill_match` | `test_discovery_scores_every_canonical_skill_and_exact_single_match` |
| U5-M6 | `lcb-state-audit` back to plain `goldfish pack` | `test_state_audit_packs_goldfish_without_a_scope` |
| U5-M7 | `lcb-spec-plan` description 246+ characters | `test_skill_keeps_the_canonical_shape` |
| U5-M8 | `lcb-deep-review` names `git commit` | `test_deep_review_is_read_only` |
| U5-M9 | `lcb-greenfield-build` resolution order reversed | `test_skill_keeps_the_canonical_shape` |
| U5-M10 | `lcb-spec-plan` names `project frobnicate` | `test_every_lcb_command_a_skill_names_exists` |
| U5-M11 | `lcb-characterize-refactor` drops `prove-test` | `test_skill_names_its_lifecycle_anchors` |
| U5-M12 | README table drops the `lcb-deep-review` row | `test_readme_skills_section_lists_all_seven` |
| U5-M13 | `lcb-spec-plan` scenario negatives lose their traps | `test_scenarios_yaml_covers_seven_skills_with_cross_boundary_traps` |

## Evidence

Measured on 2026-12-09 in standalone clones of `fdb0ca7` with the four P11.U0 replacements committed, using the repo `.venv` (Python 3.14, `-n 8`) and a disposable `HOME`:

| Tree | Collected | Failed | Passed | Skipped |
|---|---:|---:|---:|---:|
| Base (`6fa79f7` + U0) | 60 | 39 | 21 | 0 |
| Base, `CLAUDE_PROJECT_DIR` set to the main checkout | 60 | 39 | 21 | 0 |
| Prototype (base + U3 stand-in + `p11u5-prototype.diff`) | 60 | 0 | 60 | 0 |
| Prototype, `CLAUDE_PROJECT_DIR` set | 60 | 0 | 60 | 0 |

The `21` base passes are intended controls: the canonical shape of the four existing skills (`4`), the eight planted shape defects (`8`), the planted unknown command/action/flag (`1`), the existing commands named by the four existing skills (`4`), the `triage` and `ground` anchors of `lcb-triage-gate` and `lcb-harness-ratchet` (`2`), the scope-free `goldfish pack --no-scope` control (`1`), and the collection count (`1`). Every base failure is an assertion failure (missing skills, missing `prove-test`, missing `run_eval` functions or metric), not a collection or fixture error. Python 3.11 (`uv`-installed `3.11`) collects the same `60` items.

All `13` mutants above were killed on real assertions, each by exactly the test named (U5-M2, U5-M3 and U5-M12 by two tests each).

On the prototype: `ruff check scripts tests` clean; `validate --strict --require-skills --builtin-collisions` exit `0`, `0` errors, `0` warnings, `skills_checked: 7`; `ground --check-links --docs README.md "skills/**/SKILL.md"` ok. Skill sizes (body words / description characters / lines): `lcb-spec-plan` 249 / 216 / 27, `lcb-triage-gate` 331 / 239 / 35, `lcb-greenfield-build` 218 / 226 / 27, `lcb-characterize-refactor` 390 / 240 / 36, `lcb-state-audit` 372 / 242 / 37, `lcb-deep-review` 231 / 199 / 31, `lcb-harness-ratchet` 295 / 241 / 42. The prototype changes 11 files (+308 / −43); `scripts/` is untouched.

**Not yet measured:** the full `tests/` run on the prototype (frozen `phase10/test_u1_doc_ratchet.py`, `phase10/test_u2_plan_lane.py`, `phase0/test_u8_false_blocks.py`, `tests/unit/test_scenarios_yaml.py`, `tests/unit/test_eval_runner.py`, `tests/unit/test_validate_pack.py`, `tests/unit/test_adapter_parity.py` included) was started but did not finish: the `/tmp` volume ran out of inodes under the concurrent drafting load. Run it before freezing.

The U3 stand-in only registers a `prove-test` parser with `--test` from `worktree.register_subparsers` and moves `SUPPORT.md` to `14` subcommands; it exists so this file's command-existence check can pass, and it is not part of the U5 diff.

## Human checks

1. Run `python3 tests/scenarios/run_eval.py --discovery --models strong` against the anchor repo with model access and confirm `positive_recall == 1.0`, `exact_single_skill_match >= 0.85` and `negative_false_trigger_rate == 0.0` over all 26 discovery prompts. If a pair of skills collides, reword the two descriptions (within 245 characters) before freezing, not after.
2. Read the three new skills once as an agent would: `lcb-spec-plan` asks one question per turn, `lcb-greenfield-build` refuses a `partial` receipt, `lcb-deep-review` never edits.

## Notes for the phase spec

- `lcb-harness-ratchet` and `lcb-characterize-refactor` still run plain `goldfish pack` (they work under a scope); only `lcb-state-audit` is required to use `--no-scope`.
- The outline's `goldfish align-pack` does not exist; the real commands are `project align-pack --spec` and `goldfish pack --spec`, which `lcb-spec-plan` uses.
