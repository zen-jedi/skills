# Phase 13 literal paths everywhere — every scope-path match honours `literal_paths`

Status: **frozen** (2026-12-15). One debt unit, `P13.U15`, that closes
`docs/FOLLOWUPS.md` lines 327 and 328 (line numbers as of `8f3a687`). It is
numbered in Phase 13 because the Stop hook and CI run only `P<n>.U<k>` units;
it is not F11 work. The rules of `docs/specs/phase-13.md` and `CLAUDE.md`
apply unchanged: one unit per session; the unit is done when its acceptance
file passes and the Stop hook is clean; then one commit
`feat(p13.u15): ...` that ticks its line in `docs/PROGRESS.md` under
`## Phase 13 literal paths everywhere (docs/specs/phase-13-literal-paths-everywhere.md)`.
It extends P13.U9's frozen contract in `docs/specs/phase-13-debt.md` (the
matcher's call sites and the `literal_paths` writing rule), so it depends on
the P13.U9 freeze and on the P13.U4 amendment freeze (that freeze pins the
whole-file blob of `docs/specs/phase-13-debt.md`, so this unit's amendment of
the same file must come after it). It is independent of P13.U16 (disjoint
files: P13.U15 touches `scripts/lib/shell_guard.py` and
`scripts/lib/triage.py`, P13.U16 touches `scripts/lib/guard.py`), and its
freeze may run before or after the P13.U16 freeze (each amends a different
section of `docs/specs/phase-13-debt.md` by an old-text-occurs-exactly-once
replacement).

The section below is normative. The full draft (problem with measurements, RED
evidence, known limits, the open questions and the owner's answers) is
`docs/drafts/phase13-u15/unit-u15.md`. The draft is background, not frozen:
where the draft and this file differ, this file decides, and the implementing
session never edits the draft. The frozen spec sentences this unit changes are
amended by the freeze commit and carry the unit id.

## Units

### P13.U15 — Every place a scope path is matched honours `literal_paths`

**Closes.** `docs/FOLLOWUPS.md` line 327 (P13.U9 review):
`shell_guard._symlink_own_path_denial` still matches `allowed_paths` entries
with `_matches_glob`, so a destructive `find` that unlinks a committed symlink
whose path is a class sibling of a `literal_paths` entry is still allowed by
the hook. And line 328 (2026-12-15 P13.U9 review): `literal_paths` covers only
targets that are existing tracked files, so an untracked or planned file
target whose name holds a glob metacharacter is stored as a non-literal glob
that still admits a tracked class sibling.

**Contract.**

- **The one matcher, everywhere a scope path is matched.** P13.U9's
  `scope_rules.allowed_by_scope(rel, scope)` is the only way an
  `allowed_paths` entry of a scope is matched against a repository path. The
  call sites after this unit, each found by grepping `scripts/lib/` for
  `_matches_glob` and checking what its patterns are (owner decision 1 lists
  the survey):
  - `guard.py` `_evaluate_guard` (rel and its resolution) and
    `_check_proposed_write` — already converted by P13.U9; unchanged.
  - `shell_guard.py` `_symlink_own_path_denial` (the `allowed_paths` arm only):
    a `find -delete` traversal that unlinks a symlink at its own path is
    allowed only when `allowed_by_scope(rel, scope)` admits the link's own
    path, so a link at a class sibling of a `literal_paths` entry (e.g.
    `app/users/d/page.tsx` beside `app/users/[id]/page.tsx`) is denied with
    the existing "Blocked write outside allowed_paths" reason. The
    `locked_test_paths` arm of that function keeps `_matches_glob`
    (P13.U9 froze that `locked_test_paths` keeps the literal-or-class
    reading); the stop-lane arm is unchanged.
  - No other site matches a scope's `allowed_paths` against a repository
    path: `ci_guard.py` matches the policy's `locked_tests` /
    `protected_paths` (never a scope), `driver_adapters.py` `readonly_match`
    and `sandbox.py` match policy/readonly globs, `policy.py` matches the
    policy file path, and the remaining `scope_rules.py` /
    `triage.py` sites match `locked_test_paths`, matched tests or the
    coverage helper (which already routes through `allowed_by_scope`). Each
    of these is named in the draft's survey and stays unchanged.
- **A file-path target is literal whether or not it is tracked.** In
  `triage._resolve_targets`, a target that resolves (through
  `realpath_in_repo`) to a path whose normalized text holds `*`, `?` or `[`
  is added to `literal_files` on every branch that stores it as a file path
  in `allowed_paths`:
  - the existing tracked-file branch (P13.U9, unchanged);
  - the planned-target branch (the file does not exist, its parent directory
    exists inside the repository and does not resolve through a symlink that
    leaves it): a planned target such as `app/users/[id]/page.tsx` for a file
    about to be created is stored in `allowed_paths` **and**
    `literal_paths`, so the scope admits that path only and never a tracked
    class sibling. The planned-target safety rules are unchanged: a parent
    directory that does not exist, a target that escapes the repository, or
    a parent reached through a symlink that leaves the repository still
    refuse as today (`missing_target`, `path_escapes_repo`).
  - A target that exists in the working tree but is not in `repo_files`
    (an ignored directory, a file created after the listing, a path under a
    symlinked directory) keeps today's branch decisions: it is a file target
    when `_resolve_targets`'s existing-file test admits it, and then it is
    literal under the same rule; when the existing-file test does not admit
    it, the glob branch's behaviour is unchanged (owner decision 2 keeps
    `repo_files` as the test for the existing-file branch, so such a target
    still refuses `missing_target` when no tracked file matches its class).
- **Byte-identical without metacharacters or `literal_paths`.** Every scope
  with no `literal_paths`, and every target, link path or traversal whose
  text holds no `*`, `?` or `[`, keeps today's decisions byte for byte:
  `allowed_by_scope` with an empty `literal_paths` is exactly
  `_matches_glob`, and the planned-target branch only adds a
  `literal_paths` entry. A human-written `--allowed-paths` value is never
  literal (P11.U2, unchanged); glob targets and directory targets are never
  literal (P13.U9, unchanged).
- **Line budget.** `scripts/lib/shell_guard.py` (2192 lines) has no frozen
  cap; the change there is one import line and one call. `scripts/lib/triage.py`
  (2370 lines) has no frozen cap; the change there is one `literal_files.add`
  moved to cover the planned branch. Neither file needs a budget clause.

**Compatibility.** Byte-identical: every decision for scopes with no
`literal_paths`; every `find` traversal whose start point holds no symlink at
a class-sibling path; every triage whose targets hold no glob metacharacter;
every planned target without metacharacters (`planned_targets`,
`target_details.exists`, the `missing_target` / `path_escapes_repo`
refusals). Intended narrowing, each measured on `8f3a687` and planted in the
acceptance file: a `find -delete` that unlinks a committed symlink at a class
sibling of a `literal_paths` entry is now denied (today allowed); a planned
bracket target with a tracked class sibling no longer admits that sibling
(today the sibling is in scope and writable). Existing unit tests whose
pinned behaviour changes, named with file:line in the draft:
`tests/unit/test_debt_w1ba.py:512`
(`test_find_start_point_symlink_outside_scope_is_denied` — its symlink's own
path is outside `allowed_paths` today and stays denied; the test itself is
unchanged, and the draft plants the new sibling case beside it) and
`tests/unit/test_triage.py:427`
(`test_triage_planned_nonexistent_targets_and_safety` — its planned target
`store.ts` holds no metacharacter, so it is unchanged; the draft plants the
bracket case beside it). No frozen acceptance assertion changes
(`tests/acceptance/phase13/test_u9_literal_target_paths.py` uses tracked
targets only). Amends `docs/specs/phase-13-debt.md` P13.U9 (the matcher's
call-site sentence and the "Never literal" sentence).

**May touch.** `scripts/lib/shell_guard.py` (the `allowed_paths` arm of
`_symlink_own_path_denial`; one import), `scripts/lib/triage.py`
(`_resolve_targets`: the planned-target branch adds to `literal_files`),
`tests/unit/test_debt_w1ba.py` (new cases beside the symlink start-point
tests), `tests/unit/test_triage.py` (new cases beside the planned-target
tests), `tests/unit/test_scope_rules.py` (new cases only, if any),
`docs/FOLLOWUPS.md` (resolve lines 327 and 328), `docs/PROGRESS.md`. Not
touched: `scope_rules.allowed_by_scope` (P13.U9's matcher is already
correct), `_matches_glob`, `_glob_to_regex`, `scripts/lib/guard.py`,
`scripts/lib/policy.py`, `scripts/lib/driver_adapters.py`,
`scripts/lib/ci_guard.py`, `scripts/lib/sandbox.py`, the schemas,
`docs/specs/phase-13-debt.md` (amended only by the freeze script).

**Acceptance.** `tests/acceptance/phase13/test_u15_literal_paths_everywhere.py` (9 tests).

Full detail: `docs/drafts/phase13-u15/unit-u15.md`.
