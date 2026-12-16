# P13.U19 — Every `pack` bundle ships the Tier 0 git hooks and the CI workflow

Status: draft for the owner's review and freeze (2026-12-16). Spec section staged as
`docs/drafts/phase13-u19/phase-13-pack-ci-hookup.md` (becomes `docs/specs/phase-13-pack-ci-hookup.md`); acceptance
file staged as `docs/drafts/phase13-u19/acceptance/test_u19_pack_ci_hookup.py` (becomes
`tests/acceptance/phase13/test_u19_pack_ci_hookup.py`); freeze script
`docs/drafts/phase13-u19/freeze-p13-pack-ci-hookup.sh`.
Repository line references are to `f305711` (origin/main, the merge of PR #79).

**Closes.** The roadmap's step G row (`docs/autonomy-roadmap.ru.md`, «Конкретные места отказа», item 1, line 33):
"В самом репозитории есть поштучные спецификации, `PROGRESS.md`, Stop hook и read-only reviewer. Автор вручную
готовит `.review/unit.diff` и вызывает reviewer перед очисткой сессии. В собранном `bare.zip` 31 файл и 4 навыка.
Этот reviewer, реестр прогресса, проектные спецификации и workflow CI в архив не входят." — the CI-workflow half.
A team that installs LCB into its own repository gets the sensors but not the CI hookup the authors used; this unit
puts the POSIX git hooks and the GitHub Actions workflow into every bundle. The reviewer, the progress registry and
the per-unit specifications stay out (owner decision 2). No `docs/FOLLOWUPS.md` line exists for this gap yet; the
freeze script appends one.

**Dependencies.** None for the staging (the unit touches `_collect_pack_entries`, which no frozen unit owns
exclusively; P11.U4 froze the `probed`/`unverified` split, not the entry set). The unit does **not** depend on the
parked P13.U4 amendment: P13.U4's installer check lives in `scripts/lib/ci_guard.py` and its amendment moves it to a
new `scripts/lib/ci_install.py` (`docs/drafts/phase13-debt/unit-u4-amendment.md:81-89`), both run from the CI
policy path, never from `validate_repository` — so this unit's strict check (in `pack.py` or `pack_validate.py`,
reading `README.md`'s Tier 0 bullet) and P13.U4's touch disjoint modules and can be implemented and frozen in either
order. The one shared file is `adapters/github-actions/lcb-guard.yml`: P13.U4's amendment changes a comment in it,
this unit ships it byte-identical — the composition is stated as open question 3. Independent of P13.U13–U16 (none
touches `pack.py`).

## Problem (measured on `f305711`)

`README.md:9` (the Tier 0 bullet) claims: "**Tier 0 (Bare Host)**: Python 3 stdlib-only CLI (`scripts/lcb.py`), 17
JSON schemas (`schemas/`), POSIX Git hooks (`adapters/git-hooks/`), CI workflow
(`adapters/github-actions/lcb-guard.yml`), and canonical `skills/lcb-*/SKILL.md` (`skills/`). Requires only
`python3` (`3.11+`), `git`, and POSIX `sh`." — but `_collect_pack_entries` (`scripts/lib/pack.py:1298-1539`) never
stages either directory. Measured (real `pack` runs on this checkout, `--format dir`):

| Target | Files | `adapters/git-hooks/` | `adapters/github-actions/lcb-guard.yml` |
|---|---|---|---|
| `bare` | 98 | absent | absent |
| `antigravity`, `claude` (probed) | 100/101 | absent | absent |
| `gemini`, `opencode`, `zcode`, `codex`, `all` (`--allow-unverified`) | — | absent | absent |

`bundle-all/adapters/` holds only the claude/codex/gemini/opencode/zcode subdirectories (`pack.py:1396-1536` stages
each host's own adapter dir under `adapters/<host>/`); nothing ever stages `adapters/git-hooks/` or
`adapters/github-actions/`. So the installed bundle's `README.md` — which **is** shipped (`pack.py:1323`, the
optional-doc loop) — names two Tier 0 components the bundle does not contain, and a team that installs the bundle
into a foreign repository has no `pre-commit`/`pre-push` scripts and no CI workflow file, exactly the roadmap's
failure item 1. `SUPPORT.md:106-107` lists both as Verified Tier 0 components, and `SUPPORT.md:108` records the
`bare.zip` as "`23` files" (a Phase 10-era count; the file is 98 entries at `f305711` — the note is stale either way
and the implementing session refreshes it).

The gap is invisible to every gate: `validate --strict` checks skills, scripts stdlib-only, adapters single-source
and doc budgets (`pack.py:1185-1230`) but never that the README's Tier 0 bullet is backed by the bundle; the frozen
phase-11 acceptance pins the `probed`/`unverified` split and skill-hash parity
(`tests/acceptance/phase11/test_u4_host_conformance_and_pack.py:327` pins only `pack.py < 1957` lines), not the
entry set.

## Contract

The normative text is the staged spec section (`phase-13-pack-ci-hookup.md`, P13.U19). In short:

1. **The staging.** `_collect_pack_entries` calls `_stage_adapter_dir_preserving_subpath` twice unconditionally —
   once with `root/adapters/git-hooks`, once with `root/adapters/github-actions` — for every target. The helper
   (`pack.py:1278-1295`) already: skips a missing directory, skips `__pycache__`, preserves the subpath under the
   given bundle prefix, refuses excluded segments, and keeps the executable bit for executable files (mode `0o755`
   when `item.stat().st_mode & 0o100`). The two hook scripts are committed executable (`git ls-files -s
   adapters/git-hooks/` shows `100755`), so they ship `0o755`; the workflow and the README ship `0o644`.
2. **The strict validate check.** `validate_repository` with `strict=True` reads `README.md`'s first `**Tier 0`
   list item and checks an exactly stated file list: `adapters/github-actions/lcb-guard.yml` when the bullet names
   it, and `adapters/git-hooks/pre-commit` + `adapters/git-hooks/pre-push` when the bullet names
   `adapters/git-hooks/`. Each missing or non-regular file is one `tier0_hookup_missing` error naming the path.
   Nothing else is checked — the bullet's other backticked names are program names, versions or directories other
   checks own (`python3`, `3.11+`, `git`, `sh`, `schemas/`, `skills/lcb-*/SKILL.md`), so this repository's own
   `lcb.py --repo . validate --strict` stays green (pinned). The check is additive: `errors` grows, `ok` flips to
   `false` only when a listed file is missing, and the report gains no new top-level key. Non-strict `validate`
   never runs it. Because `handle_pack` calls `validate_repository(root, strict=True)` (`pack.py:1664`), the check
   also gates every `pack` invocation — the pack self-check the roadmap's G step asks for. This is what makes the
   README's Tier 0 claim self-enforcing for the repository itself (the bundle side is covered by the staging).
3. **No `.claude/`, no `CLAUDE.md`, no `docs/`, no `tests/` in the bundle.** The staging adds only the two adapter
   directories; `_EXCLUDED_BUNDLE_SEGMENTS` (`pack.py:77`) refuses `tests`/`dist`/`.lcb`/`.git`/`__pycache__`/
   `.pytest_cache`/`.venv`/`node_modules` segments, and `.claude`/`CLAUDE.md`/`docs/` are simply never staged. The
   acceptance file pins that the `bare` and `all` bundles contain no `.claude/` entry, no `CLAUDE.md` and no
   `docs/` entry.
4. **The line budget.** `pack.py` is 1788 lines against the frozen `< 1957`
   (`tests/acceptance/phase11/test_u4_host_conformance_and_pack.py:327`): 168 lines of headroom. The staging is
   ~4 lines (two calls); the strict check is ~15; both fit. If a review round grows them past the cap, the check
   moves to `pack_validate.py` (P11.U4's May-touch list already names it) and `pack.py` only calls it.

## Compatibility

- **By construction:** every manifest entry other than the four new paths (same bytes, modes and ordering rule —
  `sorted(entries.keys(), key=lambda p: p.encode("utf-8"))` at `pack.py:1691` is unchanged); every `validate`
  result for a repository whose Tier 0 bullet names only existing files; non-strict `validate`; every subcommand
  other than `validate --strict` and `pack` (both run the new check); the `probed`/`unverified` split and
  `--allow-unverified` gate (untouched).
- **Intended additions:** every bundle gains `adapters/git-hooks/pre-commit` (`0o755`),
  `adapters/git-hooks/pre-push` (`0o755`), `adapters/git-hooks/README.md` (`0o644`) and
  `adapters/github-actions/lcb-guard.yml` (`0o644`); `bare` goes from 98 to 102 files. Byte-reproducibility is
  preserved (the staging is deterministic and the zip timestamps stay pinned).
- **Frozen acceptance files:** `tests/acceptance/phase11/test_u4_host_conformance_and_pack.py` pins
  `pack.py < 1957` lines, the unverified-target refusal and the skill-hash parity — none changes.
  `tests/acceptance/phase9/*` builds a `pack --target bare` bundle for its own fixtures (its own throwaway
  repository with its own `plugin.json`), so the new paths appear there only when the fixture repository has the
  directories (it does not — the helper stages only what it lists), and no assertion pins the count.
- **Unit tests whose pinned behaviour changes:** `tests/unit/test_adapter_parity.py::test_pack_stages_all_adapters_preserving_canonical_skill_hashes`
  builds a stage-repo without `adapters/git-hooks/` (the helper returns early; nothing changes) and asserts
  `list((oc_out / "adapters").rglob("SKILL.md")) == []` — still true (the new directories hold no SKILL.md).
  `tests/unit/test_validate_pack.py` may pin manifest file sets; the implementing session adds the four paths to
  any such pin (a listed change, no assertion deleted). `SUPPORT.md:108`'s "`23` files" note is refreshed by the
  implementing session (a listed May touch).
- **Frozen spec sentences amended:** none. `docs/specs/phase-11.md` P11.U4 never lists the `bare` entry set;
  `docs/specs/phase-0.md` P0.U7's May-touch already names `adapters/github-actions/lcb-guard.yml`. The freeze
  script therefore amends nothing and only moves the new spec file in.

## May touch

`scripts/lib/pack.py` (`_collect_pack_entries` staging and the strict `validate` check; the file stays `< 1957`
lines), `scripts/lib/pack_validate.py` (the strict check, if it moves there), `tests/unit/test_adapter_parity.py`
and `tests/unit/test_validate_pack.py` (new assertions and the four-path addition to any file-set pin),
`SUPPORT.md` (the `bare.zip` file-count note only), `README.md` (no change expected), `docs/FOLLOWUPS.md` (the
freeze appends the unit's line), `docs/PROGRESS.md`. Not touched: `adapters/git-hooks/*` and
`adapters/github-actions/lcb-guard.yml` (shipped byte-identical — their content is parked P13.U4 territory, owner
decision 3), `adapters/README.md`, `schemas/pack_manifest.schema.json`, `scripts/lcb.py`, `.claude/`, `CLAUDE.md`,
`docs/specs/*` (the freeze script only adds the new file).

## Acceptance

`tests/acceptance/phase13/test_u19_pack_ci_hookup.py`, 12 items, all through the public `lcb.py pack` and
`validate` CLIs as subprocesses on a copy of this repository's own packing inputs (a synthetic committed
repository holding `plugin.json`, `scripts/lcb.py`, one skill, the schemas the manifest needs, and the real
`adapters/git-hooks/` + `adapters/github-actions/` trees copied from the checkout), built with `p13_helpers`:

| Test | Kind | Checks |
|---|---|---|
| `test_bare_ships_the_tier0_git_hooks_and_the_ci_workflow` | RED | `pack --target bare`: the bundle holds `adapters/git-hooks/pre-commit`, `pre-push`, `README.md` and `adapters/github-actions/lcb-guard.yml`, bytes equal to the source files |
| `test_the_hook_scripts_keep_the_executable_bit` | RED | the two hook entries' `mode` in `pack_manifest.json` is `0755`, the workflow's is `0644` |
| `test_every_host_target_ships_the_same_four_paths` | RED | `antigravity` and `claude` (probed) and `gemini`/`opencode`/`zcode`/`codex`/`all` (with `--allow-unverified`) each hold all four paths with equal bytes |
| `test_the_manifest_lists_the_new_paths` | RED | `pack_manifest.json`'s `files` holds the four paths with correct `sha256` |
| `test_the_bundle_stays_free_of_claude_and_docs` | control | the `bare` and `all` bundles hold no `.claude/` entry, no `CLAUDE.md`, no `docs/` entry, no `tests/` entry |
| `test_a_repository_without_the_directories_stages_nothing` | control | a stage-repo without `adapters/git-hooks/` packs exactly as before the unit (no new paths, exit 0) |
| `test_validate_strict_refuses_a_tier0_claim_without_the_files` | RED | a copy whose `adapters/github-actions/lcb-guard.yml` is deleted: `validate --strict` exits 3 with exactly one `tier0_hookup_missing` error naming the path |
| `test_validate_strict_refuses_a_missing_git_hook` | RED | a copy whose `adapters/git-hooks/pre-commit` is deleted (the workflow intact): `validate --strict` exits 3 with exactly one `tier0_hookup_missing` error naming `pre-commit` |
| `test_validate_strict_passes_when_the_claim_is_backed` | control | the intact copy: `validate --strict` reports no `tier0_hookup_missing` error |
| `test_validate_non_strict_never_runs_the_check` | control | the copy with the deleted workflow: `validate` (non-strict) reports no `tier0_hookup_missing` error |
| `test_this_repository_s_own_strict_validate_stays_green` | control | the real repo: `lcb.py --repo <repo> validate --strict --require-skills --builtin-collisions` exits 0 with no `tier0_hookup_missing` error (the exact-list rule keeps the bullet's other backticked names out of the check) |
| `test_pack_py_stays_under_the_frozen_cap` | control | `scripts/lib/pack.py` is `< 1957` lines (the frozen phase-11 pin, restated so the implementing session cannot miss it) |

The no-`.claude` control's fixture commits `.claude/agents/reviewer.md`, `CLAUDE.md`, `docs/PROGRESS.md`,
`tests/test_x.py` and `.review/unit.diff` into the stage repository, so the pin actually observes the staging
refusing them (a fixture without them is vacuous).

## Evidence (RED on `f305711`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not
committed), `TMPDIR=/var/tmp/lcb-glm-tmp/d4 HOME=/var/tmp/lcb-glm-tmp/d4 .venv/bin/python3 -m pytest -q -p
no:cacheprovider tests/acceptance/phase13/test_u19_pack_ci_hookup.py` (CPython 3.14):

- **`6 failed, 6 passed in 23.04s`.** The 6 failures are exactly the planted items: the four staging tests fail
  on their first assertion (`AssertionError: ... is not in the bare bundle` / the manifest's mode lookup returns
  `None` — today the bundle and its manifest hold none of the four Tier 0 paths), and the two strict-validate
  tests fail on the missing refusal (`lcb validate --strict` exited 0 with `ok: True` where the contract wants
  exit 3 and exactly one `tier0_hookup_missing` error — once for the deleted workflow, once for the deleted
  `pre-commit` hook). The 6 passes are the controls (no-`.claude`/`docs/`/`tests/`/`CLAUDE.md`/`PROGRESS.md`/
  `.review/` entries — the fixture now commits all of them so the pin observes the staging refusing them, the
  no-directories repository, the non-strict run, the intact-claim run, the real repository's own
  `validate --strict --require-skills --builtin-collisions` staying green — the exact-list rule keeps the
  README bullet's other backticked names out of the check, and the line cap).
- The same run under `--junitxml` confirms no error and no other failure kind, and every RED failure's
  whitespace-normalized junit message starts with the exact today-observable the freeze gate's `TODAY` table
  records (verified entry by entry against the run).
- Python 3.11 was not run for this draft (the changes are stdlib file reads and one argparse flag; the owner's
  freeze gate runs the suite on both).

## Known limits

- **The workflow's own semantics are not re-verified per target.** `lcb-guard.yml` runs `guard --mode ci` from the
  base commit; whether a foreign repository's CI can use it is the owner's live check (the same status
  `SUPPORT.md:107` already records: "Static / CI Stub"). This unit ships the file; it does not claim a live
  GitHub Actions run.
- **`adapters/README.md` is not staged** (only the two directories the Tier 0 bullet names). A bundle consumer
  reading `adapters/git-hooks/README.md` gets the hook-local instructions; the top-level adapter index stays a
  repository document. Open question 4 asks whether to stage it too.
- **The strict check reads only the Tier 0 bullet.** A README that names a Tier 0 file in prose outside the
  bullet is not checked; the check is deliberately narrow so a reworded README cannot silently widen it.
- **The `SUPPORT.md` "23 files" note** is refreshed by the implementing session to the measured count; this draft
  does not pin the number in the acceptance file (only the four new paths), so a later additive staging does not
  break the unit.

## Owner decisions

1. **Where the strict check lives.** *Recommended: in `pack.validate_repository`* (the contract above): it is one
   guard among the others it already runs, and `pack.py` has 168 lines of headroom. The alternative —
   `pack_validate.py`, next to the skill rules — keeps `pack.py` smaller but splits the validate report across
   two modules for one check.
2. **What ships.** *Recommended: the CI-workflow half of the roadmap row only* (the git hooks and
   `lcb-guard.yml`): they are the components a foreign repository can use unmodified, and both are already
   Verified/Static in `SUPPORT.md`. The reviewer (`.claude/agents/reviewer.md`), the progress registry
   (`docs/PROGRESS.md`) and the per-unit specifications (`docs/specs/`) are the authors' own workflow — shipping
   them would fork the development process into every consumer repository and needs its own design (the roadmap's
   G step names them together; splitting is this unit's scope decision).
3. **The adapter files' content.** *Recommended: ship `adapters/git-hooks/*` and
   `adapters/github-actions/lcb-guard.yml` byte-identical, unchanged.* Their content is parked P13.U4 territory
   (the amendment's May-touch names `adapters/github-actions/lcb-guard.yml` for a comment-only change); changing
   them here would race that freeze. The alternative — folding the P13.U4 comment change in — couples two units
   the owner has kept separate.
4. **`adapters/README.md`.** *Recommended: do not stage it* (the Tier 0 bullet does not name it). The alternative
   — staging the whole `adapters/` index — is one more `_stage_adapter_dir_preserving_subpath` call but adds a
   document whose links (`./git-hooks/README.md`, `./github-actions/lcb-guard.yml`) resolve only inside the
   repository layout.
5. **The manifest schema.** *Recommended: no change.* `files[*]` is unconstrained beyond
   `path`/`sha256`/`mode` and the top level is `additionalProperties: true`, so the four new entries validate as
   they are. The alternative — pinning an enum of allowed bundle paths — would freeze the entry set against
   future additive staging (exactly what P11.U7's profile files did later).
