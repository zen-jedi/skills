# P11.U4 — First-class Antigravity + Claude + headless OpenCode 2.4 conformance and an honest `pack.py`

**Closes.** Owner decision D4 and FOLLOWUPS L229 (`_KEBAB_RE`), L230 (`_WORKFLOW_LEAK_RE` false positive), L231 (`_DESC_STRICT_LEN`), L233 (OpenCode 2.x plugin reported as `probed`), L234 and L239 (Gemini adapter: no `AfterAgent`, `BeforeTool` short-circuit).

**Dependencies.** `P11.U0` only for code. `README.md` and `SUPPORT.md` edits are ordered after `P11.U3` (U3 edits `README.md` line 9 and `SUPPORT.md` lines 59-60; U4 edits `README.md` lines 68-69 and the `SUPPORT.md` host-matrix rows 70-72 plus note 2 at line 84, so the hunks are disjoint). `P11.U5` (seven skills) comes after U4 and must meet U4's name and 245-character rules. `P11.U6` depends on U4 for the driver matrix.

**May touch.** `adapters/antigravity/hooks.json`, `adapters/antigravity/README.md` (new), `adapters/opencode/README.md`, `adapters/gemini/README.md`, `adapters/zcode/README.md`, `adapters/README.md`, `scripts/lib/pack.py`, `scripts/lib/pack_validate.py` (new), `README.md` (pack examples at lines 68-69 only), `SUPPORT.md` (host-matrix status cells at lines 70-72 and note 2 at line 84 only), `tests/unit/test_validate_pack.py` and `tests/unit/test_adapter_parity.py` (only the assertions that pin `probed` for `zcode`, `gemini` or `opencode`, or pack those targets without `--allow-unverified`). `scripts/lib/guard.py`, `scripts/lib/opencode.py`, `scripts/lcb.py` and `scripts/lib/README.md` are not touched (`0` words added to `scripts/lib/README.md`).

## Contract

### 1. Antigravity hooks resolve lcb in a foreign workspace

`adapters/antigravity/hooks.json` keeps its `lcb-guard` key, its `PreToolUse` matcher (`write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|sed_file|notebook_edit|run_command`) and both timeouts. Each of the two `command` strings becomes a POSIX `sh` chain that `pack --target antigravity` stages byte-for-byte as the bundle-root `hooks.json` (`scripts/lib/pack.py:1578`, unchanged staging):

1. If `LCB_ROOT` is set and non-empty: when `$LCB_ROOT/scripts/lcb.py` is a file, `exec python3 "$LCB_ROOT/scripts/lcb.py" guard --mode hook-pretool` (resp. `hook-stop`). When it is not, the workspace copy is **not** tried; the hook fails closed (step 3) with a reason that names `LCB_ROOT`.
2. Else, if `./scripts/lcb.py` exists in the workspace (the hook's working directory), `exec python3 ./scripts/lcb.py guard --mode hook-pretool` (resp. `hook-stop`). This keeps today's in-repo behaviour and the substring that `tests/unit/test_verify_guard.py:504` pins.
3. Else print one JSON object without starting Python and exit `0`: `{"decision": "deny", "reason": "... LCB_ROOT ... Next: ..."}` for `PreToolUse`, and `{"decision": "continue", "reason": "... LCB_ROOT ... Next: ..."}` for `Stop` (the same decisions `guard`'s own `_hook_failure` gives a crashed `hook-pretool` / `hook-stop`).

The commands never use `$PLUGIN_ROOT` (`SUPPORT.md` note 2: `agy plugin validate --strict` warns on it). `LCB_ROOT` set by the operator takes precedence over a workspace `./scripts/lcb.py`, so a foreign repository cannot substitute its own guard once `LCB_ROOT` is configured. New `adapters/antigravity/README.md` documents the chain and its two limits (a POSIX shell is required; with no resolvable lcb every edit is denied).

### 2. Honest verification status

In `scripts/lib/pack.py`, `_PROBED_TARGETS` (line 91) becomes `{"bare", "antigravity", "claude"}` and `_UNVERIFIED_TARGETS` (line 92) becomes `{"codex", "gemini", "opencode", "zcode", "all"}`. The existing mechanics are reused unchanged (`scripts/lib/pack.py:1824`): without `--allow-unverified`, `pack --target opencode|gemini|zcode` exits `3` with `{"ok": false, "code": "unverified_target", "details": {"target": <target>}}` and writes nothing; with it, both the stdout payload and `pack_manifest.json` carry `"verification_status": "unverified"` and `"unverified": true`. `bare`, `antigravity` and `claude` keep `"probed"`; `codex` keeps `unverified_target`. Every bundle still ships `scripts/lib/opencode.py`, the verified headless OpenCode `2.4.3` HTTP driver, whose behaviour U4 does not change.

Docs: `adapters/opencode/README.md` starts with a status block separating the verified headless driver (`scripts/lib/opencode.py`, OpenCode `2.4.3`) from the unverified `1.19.3` plugin and quoting the two 2.4.3 load errors from FOLLOWUPS L233. `adapters/gemini/README.md` states `unverified`, that only `BeforeTool` is registered and `AfterAgent` is not, and the `.lcb/scope.json` short-circuit from L239. `adapters/zcode/README.md` states `unverified`. `adapters/README.md` marks the `opencode`, `gemini` and `zcode` bullets **Unverified** and points the `antigravity` bullet at its new README. `SUPPORT.md` host-matrix status cells for `opencode`, `gemini` and `zcode` become `UNVERIFIED` with a short reason (`agy` and `claude` stay `PROBED`). Every documented `pack --target ...` command in `README.md` and `adapters/*/README.md` must run as written, so the `zcode`, `opencode` and `gemini` examples gain `--allow-unverified`.

### 3. Skill name, description window and workflow-leak rules

- **Names (L229):** `KEBAB_RE = ^[a-z0-9]+(?:-[a-z0-9]+)*$` (Agent Skills / `skills-ref`). `-a`, `a-` and `a--b` give `invalid_skill_dir_name` (path `skills/<dir>`) and `skill_name_mismatch` (path `skills/<dir>/SKILL.md`) under `validate`; `a`, `a1`, `0-9` and `lcb-state-audit` pass. Length stays `<= 64`.
- **Description window (L231):** `DESC_STRICT_LEN = 245`. A 245-character description passes `validate --strict`; 246 characters gives exactly `description_exceeds_strict_limit` as an error under `--strict` and as a warning without it. `_DESC_HARD_LEN` stays `1024` (`description_too_long`, always an error).
- **Workflow leak (L230):** the `after (running|executing|completing)` alternative of `_WORKFLOW_LEAK_RE` (`scripts/lib/pack.py:65`) only fires when, in the same sentence, a comma is followed (optionally after `then`) by one of the imperative verbs the `then <verb>` alternative already lists (`run`, `execute`, `call`, `edit`, `commit`, `write`, `create`, `delete`, `dispatch`, `invoke`, `check`, `verify`, `apply`, `output`). "Use when a regression shows up after running benchmarks on a large repo." passes; "After running triage, write the scope file." still gives `description_workflow_leak`, as do the unchanged `then <verb>`, `step <n>`, `phase <n>`, `workflow:`, numbered-list, `first ... then` and `followed by` alternatives.

### 4. Flat `scripts/lib/pack_validate.py`

The skill frontmatter rules move out of `scripts/lib/pack.py` (1,957 lines at HEAD) into the new flat module `scripts/lib/pack_validate.py` (stdlib-only, no subpackage): the name and length constants, `_FIRST_PERSON_RE`, `_WORKFLOW_LEAK_RE`, `_unquote_yaml_scalar` and `_parse_frontmatter` (now `scripts/lib/pack.py:218` and `scripts/lib/pack.py:248`), plus a new `description_issues(desc, *, strict)` that `_validate_skills` (`scripts/lib/pack.py:697`) calls. Public names `KEBAB_RE` and `DESC_STRICT_LEN` are what acceptance reads; `pack.py` re-imports the old private names, so `from lib.pack import _parse_frontmatter` (`tests/unit/test_scenarios_yaml.py:12`) keeps working. No cited symbol moves: every bracketed `scripts/lib/pack.py` reference in `README.md`, `SUPPORT.md` and `scripts/lib/README.md` (`handle_pack`, `validate_repository`, `_discover_cli_subcommands`, `LIB_README_WORD_CEILING`, `_validate_doc_*`, `_validate_adapters_single_source`, ...) stays in `pack.py`. `pack.py` must end below 1,957 lines; `pack` still stages every `scripts/lib/*.py` through `lib_dir.glob("*.py")`.

## Code sites at HEAD

- `scripts/lib/pack.py:31` (`_KEBAB_RE`), `scripts/lib/pack.py:33` (`_DESC_STRICT_LEN = 500`), `scripts/lib/pack.py:56` (`_WORKFLOW_LEAK_RE`), `scripts/lib/pack.py:65` (the `after running` alternative).
- `scripts/lib/pack.py:91` (`_PROBED_TARGETS`), `scripts/lib/pack.py:92` (`_UNVERIFIED_TARGETS`), `scripts/lib/pack.py:1824` (refusal), `scripts/lib/pack.py:1844` (`verification_status`).
- `adapters/antigravity/hooks.json:9` and `adapters/antigravity/hooks.json:18` (`python3 ./scripts/lcb.py ...`, unresolvable in a foreign workspace: `python3: can't open file .../foreign/./scripts/lcb.py`, exit 2, no JSON, so the host fails open).
- `README.md:68` and `README.md:69` (pack examples); `SUPPORT.md:70`, `SUPPORT.md:71` and `SUPPORT.md:72` (host-matrix rows); `SUPPORT.md:84` (note 2).
- Unit tests that pin the old status and change with this contract: `tests/unit/test_adapter_parity.py:194` (zcode `probed`), `tests/unit/test_validate_pack.py:445`, `tests/unit/test_validate_pack.py:455`, `tests/unit/test_validate_pack.py:466` (zcode `probed`), plus the `pack --target gemini|opencode|zcode` calls without `--allow-unverified` in those two files. No frozen acceptance test packs `opencode`, `gemini` or `zcode` (frozen packs use `bare` and `claude` only).

## Acceptance

`test_u4_host_conformance_and_pack.py` (23 items):

| Test | Kind | Base |
|---|---|---|
| `test_packed_antigravity_pretool_enforces_in_foreign_repo_via_lcb_root` | foreign repo, `LCB_ROOT` = bundle: protected write `deny` with `Next:`, `src/app.py` `allow` | fail |
| `test_packed_antigravity_stop_enforces_in_foreign_repo_via_lcb_root` | foreign repo with a triage scope: out-of-scope `README.md` edit gives `continue` naming the file | fail |
| `test_packed_antigravity_hooks_fail_closed_without_a_resolvable_lcb[unset\|empty_dir]` | planted: no `LCB_ROOT` / `LCB_ROOT` without `scripts/lcb.py` gives `deny` / `continue` naming `LCB_ROOT` | fail |
| `test_antigravity_hook_keeps_the_in_repo_scripts_fallback` | positive control: workspace with its own `./scripts/lcb.py` | pass |
| `test_packed_claude_bundle_enforces_in_foreign_repo` | positive control: `${CLAUDE_PLUGIN_ROOT}` + explicit `CLAUDE_PROJECT_DIR` | pass |
| `test_unverified_host_targets_need_the_flag_and_say_unverified[opencode\|gemini\|zcode]` | planted: `unverified_target` exit 3; flagged pack says `unverified`; headless driver still shipped | fail |
| `test_first_class_targets_stay_probed[bare\|antigravity\|claude]` | positive control; `codex` still refused | pass |
| `test_every_documented_pack_command_runs_as_written` | every `pack --target` line in `README.md` and `adapters/*/README.md` exits 0 | pass |
| `test_adapter_docs_state_the_honest_host_matrix` | adapter READMEs and `SUPPORT.md` status cells | fail |
| `test_skill_names_follow_the_agent_skills_kebab_rule` | planted `-a`, `a-`, `a--b` | fail |
| `test_valid_kebab_skill_name_raises_no_name_error` | positive control | pass |
| `test_description_strict_limit_is_245_characters` | 245 passes; planted 246 errors (strict) / warns (loose) | fail |
| `test_trigger_only_after_running_phrase_is_not_a_workflow_leak` | L230 trigger text | fail |
| `test_genuine_workflow_leaks_are_still_refused[3 cases]` | planted leaks, incl. "After running triage, write ..." | pass |
| `test_skill_rules_live_in_a_flat_pack_validate_module` | module, `KEBAB_RE`, `DESC_STRICT_LEN == 245`, `pack.py < 1957` lines, `guard.py <= 2433`, facade import | fail |
| `test_this_file_collects_expected_count` | collects exactly 23 | pass |

No test runs a model, a host binary or the network; the hooks are run with `sh -c` in the workspace, as Antigravity and Claude Code do.

## Mutants

Each is applied to the prototype and must be killed by the named test(s).

| ID | Mutation | Killing test |
|---|---|---|
| `U4-M1` | restore `python3 ./scripts/lcb.py guard --mode hook-pretool\|hook-stop` in `adapters/antigravity/hooks.json` | `..._pretool_enforces_in_foreign_repo_via_lcb_root`, `..._stop_enforces_...`, `..._fail_closed_...[unset]`, `[empty_dir]` |
| `U4-M2` | `LCB_ROOT` set without `scripts/lcb.py` prints `allow` instead of `deny` | `..._fail_closed_...[empty_dir]` |
| `U4-M3` | the no-lcb `Stop` fallback prints `{"decision": "allow"}` | `..._fail_closed_...[unset]`, `[empty_dir]` |
| `U4-M4` | drop `gemini` from `_UNVERIFIED_TARGETS` | `test_unverified_host_targets_...[gemini]` |
| `U4-M5` | `KEBAB_RE` back to `^[a-z0-9-]+$` | `test_skill_names_follow_...`, `test_skill_rules_live_in_a_flat_pack_validate_module` |
| `U4-M6` | `DESC_STRICT_LEN = 500` | `test_description_strict_limit_is_245_characters`, `test_skill_rules_live_...` |
| `U4-M7` | restore the bare `after (running\|executing\|completing)` alternative | `test_trigger_only_after_running_phrase_is_not_a_workflow_leak` |
| `U4-M8` | delete the `after running ..., <verb>` alternative | `test_genuine_workflow_leaks_are_still_refused[...After running triage...]` |
| `U4-M9` | drop `--allow-unverified` from the `README.md` `zcode` example | `test_every_documented_pack_command_runs_as_written` |
| `U4-M10` | `SUPPORT.md` `opencode` status back to `**PROBED**` | `test_adapter_docs_state_the_honest_host_matrix` |

## Evidence

Measured on 2026-12-09 in standalone clones of `claude/p11-draft` (`fdb0ca7` tree) with `P11.U0` applied (`project_cli.py`, both `Owner.pin` copies, `review_cells.py`), the acceptance file copied to `tests/acceptance/phase11/`, repo `.venv` (Python 3.14.4, pytest with xdist), short `TMPDIR`, disposable `HOME`.

| Run | Collected | Failed | Passed | Skipped |
|---|---:|---:|---:|---:|
| Base (U0 only) | 23 | 12 | 11 | 0 |
| Prototype (`docs/drafts/phase11/p11u4-prototype.diff`) | 23 | 0 | 23 | 0 |
| Prototype, `CLAUDE_PROJECT_DIR` exported to the main checkout | 23 | 0 | 23 | 0 |
| Python 3.11.x `--collect-only` | 23 | | | |

The 11 base passes are the intended regression controls (in-repo fallback, Claude bundle, `probed` x3, documented pack commands, valid kebab name, genuine leaks x3) plus the collect-count check. Every base failure is an assertion on the new contract (empty hook stdout from `python3: can't open file .../foreign/./scripts/lcb.py`, `pack` exit 0 instead of 3, missing `invalid_skill_dir_name`, no strict error at 246 characters, `description_workflow_leak` on the trigger-only text, missing `scripts/lib/pack_validate.py`, `1.19.3`-only OpenCode README); none is a fixture error.

Frozen and unit regression on the prototype with `CLAUDE_PROJECT_DIR` exported: `tests/acceptance/phase1`, `tests/acceptance/phase5`, `tests/acceptance/phase10/test_u1_doc_ratchet.py`, `tests/acceptance/phase7/test_u6_lib_readme.py`, `tests/unit/test_validate_pack.py`, `tests/unit/test_adapter_parity.py`, `tests/unit/test_scenarios_yaml.py`, `tests/unit/test_verify_guard.py`, `tests/unit/test_false_blocks.py` plus this file: **348 passed, 0 failed, 0 skipped** (`-n 12`). `validate --strict --require-skills --builtin-collisions`: `ok: true`, `0` errors, `0` warnings (`4` skills, `36` scripts, `20` adapters; `scripts/lib/README.md` `8,264` words, unchanged). `ruff check` clean on the prototype's `scripts/lib/pack.py`, `scripts/lib/pack_validate.py` and the two unit files.

All ten mutants were killed exactly by the tests named in the table (`U4-M1` 4 failed; `U4-M2` 1; `U4-M3` 2; `U4-M4` 1; `U4-M5` 2; `U4-M6` 2; `U4-M7` 1; `U4-M8` 1; `U4-M9` 1; `U4-M10` 1; every other test passed in each run).

Prototype size: `12` files, `+319 / -275` (`scripts/lib/pack.py` 1,957 to 1,737 lines; new `scripts/lib/pack_validate.py` 230 lines; `scripts/lib/guard.py` untouched at 2,433). Word deltas: `README.md` +2, `SUPPORT.md` +30, `scripts/lib/README.md` 0.

Unit tests changed by this contract (to be listed in the U4 commit body): `tests/unit/test_adapter_parity.py::test_pack_stages_all_adapters_preserving_canonical_skill_hashes` (gemini/opencode/zcode now refused without the flag, then packed with `--allow-unverified`; zcode status `probed` -> `unverified`), `tests/unit/test_validate_pack.py::test_pack_zcode_dir_zip_parity_and_target_all_preserves_gemini_hooks` (three `probed` -> `unverified` pins, flag added) and `tests/unit/test_validate_pack.py::test_pack_real_repo_zcode_passes_zcode_plugin_validator` (flag added). No assertion is deleted.

Not verified here: a live `agy` session with the new command string (whether Antigravity 1.5.18 runs hook commands through a POSIX shell and whether `agy plugin validate --strict` accepts `${LCB_ROOT:-}`); that stays a human check.
