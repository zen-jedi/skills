# Phase 13 pack CI hookup — every bundle ships the Tier 0 git hooks and the CI workflow

Status: **draft** (2026-12-16), waiting for the owner's review and freeze. One debt unit,
`P13.U19`. It is numbered in Phase 13 because the Stop hook and CI run only `P<n>.U<k>`
units; it is not F11 work. The rules of `CLAUDE.md` apply unchanged: one unit per session;
the unit is done when its acceptance file passes and the Stop hook is clean; then one commit
`feat(p13.u19): ...` that ticks its line in `docs/PROGRESS.md` under
`## Phase 13 pack CI hookup (docs/specs/phase-13-pack-ci-hookup.md)`.

The section below is normative. The full draft (problem with measurements, RED evidence,
known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u19/unit-u19.md`. The draft is background, not frozen: where the draft
and this file differ, this file decides, and the implementing session never edits the draft.

## Units

### P13.U19 — Every `pack` bundle ships `adapters/git-hooks/` and `adapters/github-actions/lcb-guard.yml`, and `validate` refuses a Tier 0 claim the bundle does not back up

**Closes.** The roadmap's step G row (`docs/autonomy-roadmap.ru.md`, «Конкретные места
отказа», item 1): the packed `bare.zip` carries the sensors but not the authors' workflow —
the reviewer, the progress registry, the per-unit specifications and the CI workflow are not
in the archive. This unit closes the CI-workflow half of that row for every host target; the
reviewer and the progress registry stay out (owner decision 2). No `docs/FOLLOWUPS.md` line
is recorded by the drafts' own `docs/FOLLOWUPS.md` line (2026-12-16); the freeze appends nothing there.

**Contract.**

- **Every target ships the Tier 0 workflow files.** `_collect_pack_entries`
  (`scripts/lib/pack.py:1298`) stages, for **every** `--target` (`bare`, `antigravity`,
  `gemini`, `opencode`, `zcode`, `claude`, `codex`, `all`), the three shipped Tier 0 files
  byte-identical at their repository-relative paths, with the executable bit preserved for
  the two hook scripts:
  - `adapters/git-hooks/pre-commit` (mode `0o755`),
  - `adapters/git-hooks/pre-push` (mode `0o755`),
  - `adapters/git-hooks/README.md` (mode `0o644`, when the file exists),
  - `adapters/github-actions/lcb-guard.yml` (mode `0o644`).
  The staging uses the existing `_stage_adapter_dir_preserving_subpath`
  (`scripts/lib/pack.py:1278`) — the same helper `--target opencode` and `--target codex`
  already use for their adapter directories — called unconditionally with
  `root/adapters/git-hooks` and `root/adapters/github-actions`, so a repository without
  those directories stages nothing (the helper returns early) and every other entry is
  unchanged. `pack_manifest.json`'s `files` list therefore grows by exactly those paths
  (sorted by UTF-8 bytes as today), and the manifest schema needs no change
  (`additionalProperties: true` at the top level; `files[*]` is unconstrained beyond
  `path`/`sha256`/`mode`).
- **`validate` refuses a Tier 0 claim the bundle does not back up.**
  `pack.validate_repository` (`scripts/lib/pack.py:1185`) gains one strict-mode check with
  an exactly stated file list: when `strict=True` and `README.md`'s Tier 0 bullet (the
  first `**Tier 0` list item) names `adapters/github-actions/lcb-guard.yml`, that file
  must exist as a regular file; when the bullet names `adapters/git-hooks/`, both
  `adapters/git-hooks/pre-commit` and `adapters/git-hooks/pre-push` must exist as regular
  files. Each missing or non-regular file is one `tier0_hookup_missing` error naming the
  path. Nothing else is checked — not the other backticked names the bullet carries
  (`python3`, `3.11+`, `git`, `sh`, `schemas/`, `skills/lcb-*/SKILL.md`), which are
  program names, versions or directories other checks own, and not any other section of
  `README.md`. A `README.md` without the bullet adds no error. Non-strict `validate`
  never runs the check. This repository's own `README.md` names both, and its files
  exist, so `lcb.py --repo . validate --strict` stays green (pinned by the acceptance
  file).
- **The check also gates `pack`.** `handle_pack` calls
  `validate_repository(root, strict=True)` before staging (`pack.py:1664`), so the new
  check runs on every `pack` invocation too: a repository whose README claims a Tier 0
  hookup it does not have refuses to pack until the claim or the files are fixed. That is
  the pack self-check the roadmap's G step asks for.
- **No `.claude/` in the bundle.** The bundle never stages `.claude/`, `CLAUDE.md`,
  `docs/`, `tests/` or `.review/`: the staging is the two adapter directories above, and
  `_EXCLUDED_BUNDLE_SEGMENTS` (`scripts/lib/pack.py:77`) plus `_has_excluded_segment`
  (`scripts/lib/pack.py:1259`) already refuse `tests`, `dist`, `.lcb`, `.git`,
  `__pycache__`, `.pytest_cache`, `.venv` and `node_modules` segments. This unit adds no
  exception. The acceptance file pins it.
- **Line budget.** `scripts/lib/pack.py` is 1788 lines on `f305711` against the frozen cap
  `< 1957` (`tests/acceptance/phase11/test_u4_host_conformance_and_pack.py:327`): 168 lines
  of headroom. The staging is two calls plus the strict check (~15 lines); the implementing
  session must keep the file under the cap or move the check to
  `scripts/lib/pack_validate.py` (already on P11.U4's May-touch list) and only call it.

**Compatibility.** Byte-identical: every bundle entry other than the new Tier 0 paths
(same bytes, same modes, same manifest ordering rule); every `validate` result for a
repository whose `README.md` Tier 0 bullet names only existing files; non-strict
`validate`; every subcommand other than `validate --strict` and `pack` (both run the new
check). Intended refusals: `validate --strict` and `pack` on a repository whose Tier 0
bullet names a missing file — the self-enforcing claim, and the reason the check gates
both entry points. Intended additions, measured on `f305711` and planted
in the acceptance file: `bare` grows from 98 to 102 files (the three hook files plus the
workflow; the README is already shipped at the bundle root, so `adapters/git-hooks/README.md`
is the fourth new path), and every host target grows by the same four paths. No frozen
acceptance assertion pins a bundle's file count or the absence of `adapters/` from `bare`
(`tests/acceptance/phase11/test_u4_host_conformance_and_pack.py` pins the `probed` /
`unverified` split and the skill-hash parity, not the entry set; `SUPPORT.md`'s "`23` files"
`bare.zip` note predates Phase 11 and is updated by the implementing session). Amends no
frozen spec sentence: `docs/specs/phase-11.md` P11.U4's contract says "`bare`, `antigravity`
and `claude` stay `probed`" (unchanged) and never lists the `bare` entry set;
`docs/specs/phase-0.md` P0.U7's May-touch already names `adapters/github-actions/lcb-guard.yml`.

**May touch.** `scripts/lib/pack.py` (`_collect_pack_entries` staging and the strict
`validate` check; `< 1957` lines), `scripts/lib/pack_validate.py` (the strict check, if it
moves there), `tests/unit/test_adapter_parity.py` and `tests/unit/test_validate_pack.py`
(new assertions only), `SUPPORT.md` (the `bare.zip` file-count note only), `README.md`
(no change expected; the Tier 0 bullet already names the files), `docs/FOLLOWUPS.md`
(the drafts' own 2026-12-16 line already records the gap; the freeze appends nothing there),
`docs/PROGRESS.md`. Not touched:
`adapters/git-hooks/*` and `adapters/github-actions/lcb-guard.yml` (shipped as-is — their
content is parked P13.U4 territory, owner decision 3), `adapters/README.md`,
`schemas/pack_manifest.schema.json`, `scripts/lcb.py`, `.claude/`, `CLAUDE.md`.

**Acceptance.** `tests/acceptance/phase13/test_u19_pack_ci_hookup.py` (12 tests).

Full detail: `docs/drafts/phase13-u19/unit-u19.md`.
