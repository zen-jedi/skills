# P13.U15 — Every place a scope path is matched honours `literal_paths`

Status: draft for the owner's review and freeze (2026-12-15). Spec section staged as
`docs/drafts/phase13-u15/phase-13-literal-paths-everywhere.md` (becomes `docs/specs/phase-13-literal-paths-everywhere.md`); acceptance
file staged as `docs/drafts/phase13-u15/acceptance/test_u15_literal_paths_everywhere.py` (becomes
`tests/acceptance/phase13/test_u15_literal_paths_everywhere.py`); freeze script `docs/drafts/phase13-u15/freeze-p13-literal-paths-everywhere.sh`.
Repository line references are to `8f3a687` (origin/main).

**Closes.** `docs/FOLLOWUPS.md` line 327 (2026-12-14 P13.U9 review): "`shell_guard._symlink_own_path_denial` still matches `allowed_paths` entries
with `_matches_glob`, so a destructive `find` that unlinks a committed symlink whose path is a class sibling of a `literal_paths` entry is still
allowed by the hook; `scripts/lib/shell_guard.py` is on P13.U9's Not-touched list, so the gap stays open for a later unit." And line 328
(2026-12-15 P13.U9 review): "`literal_paths` covers only targets that are existing tracked files. An untracked file target whose name holds `[`
(e.g. a newly created `app/users/[id]/page.tsx`) is not in `repo_files`, so `_resolve_targets` takes its glob branch and stores it as a non-literal
glob that still admits a tracked class sibling; a planned target under a symlinked directory whose name holds `[` is stored non-literal too. Closing
both needs a change to how `_resolve_targets` resolves targets, which the P13.U9 contract left unchanged."

**Dependencies.** After the P13.U9 freeze (the unit amends P13.U9's frozen section in `docs/specs/phase-13-debt.md`) and after the P13.U4 amendment
freeze (`docs/drafts/phase13-debt/freeze-p13-u4-amendment.sh` pins the whole-file blob of `docs/specs/phase-13-debt.md`, so any later edit of that
file — this unit's amendment included — must come after it). Independent of P13.U16 (disjoint files: this unit touches `scripts/lib/shell_guard.py`
and `scripts/lib/triage.py`, P13.U16 touches `scripts/lib/guard.py`); the U15 and U16 freeze scripts amend different sections of
`docs/specs/phase-13-debt.md` (P13.U9's and P13.U7's) by old-text-occurs-exactly-once replacements, so they can run in either order. Also independent
of the P13.U12 shell-words freeze (that draft does not touch `_symlink_own_path_denial` or `_resolve_targets`).

## Problem (measured on `8f3a687`)

P13.U9 made `scope_rules.allowed_by_scope` (scope_rules.py:102) the matcher that honours `literal_paths`, and converted exactly two call sites in
`guard.py` (`_evaluate_guard` at guard.py:1005, `_check_proposed_write` at guard.py:1352). Two gaps remain:

1. **`shell_guard._symlink_own_path_denial` (shell_guard.py:1381).** A `find -delete` traversal unlinks a symlink at its own path; the write check
   resolves *through* the link, so this function matches the link's own relative path against the scope. Its `allowed_paths` arm
   (shell_guard.py:1405) is still `any(_matches_glob(rel, pat) for pat in allowed)`. Measured (scratch repo, `guard --mode hook-zcode-pretool` as a
   subprocess): scope with `allowed_paths: ["app/users/[id]/page.tsx"]`, `literal_paths: ["app/users/[id]/page.tsx"]`, a committed symlink
   `app/users/d/page.tsx -> ../[id]/page.tsx` (the link's own path is a class sibling of the literal entry; its target is the allowed file itself, so
   the resolution check passes) — `find app/users/d -delete` is **allowed** (decision `allow`), although the same traversal over the literal entry's
   own directory is denied for the sibling `app/users/i/page.tsx`. The unlink destroys a committed path the scope never admitted.
2. **`triage._resolve_targets` (triage.py:382).** `literal_files` is populated only on the existing-file branch (triage.py:460-462:
   `resolved.is_file() or rel in repo_file_set`). A file-path target that is not an existing tracked file takes the glob branch when its text holds a
   metacharacter (`has_glob` at triage.py:425 is `any(ch in raw for ch in "*?[") and _normalize_rel(raw) not in repo_file_set`). Measured:
   - A **planned** bracket target `app/users/newdir/[id]/page.tsx` (the file does not exist; the parent directory exists) with a tracked class sibling
     `app/users/newdir/i/page.tsx`: the glob branch matches the sibling, and the scope stores `allowed_paths: ["app/users/newdir/[id]/page.tsx"]`
     with **no** `literal_paths` — the sibling is in scope and writable, and the path the developer meant to create is admitted only as a glob class.
   - The same planned target **without** a class sibling: exit `2` `missing_target` ("Target glob matched no repository files") — a plain planned
     target (no metacharacter) in the same shape is accepted through the planned-target branch (triage.py:465-471), so the metacharacter alone
     changes the decision.
   - An untracked-but-existing bracket file in an ignored directory (`ignored/app/users/[id]/page.tsx`, `.gitignore`d): `missing_target` too — the
     file is not in `repo_files`, so the existing-file branch does not admit it.
   - A bracket file under a symlinked in-repo directory (`linkdir -> realdir`, target `linkdir/app/users/[id]/page.tsx`): the target *resolves* to
     `realdir/app/users/[id]/page.tsx`, which is tracked, so it is stored literal under its resolved path (correct); the unresolved spelling is not
     stored at all. A *planned* target under such a link (`linkdir/app/users/[id]/new.tsx`) is not in `repo_files` and takes the glob branch.

## Contract

The normative text is the staged spec section (`phase-13-literal-paths-everywhere.md`, P13.U15). In short:

1. **The one matcher, everywhere a scope path is matched.** Every place a scope's `allowed_paths` is matched against a repository path routes through
   `scope_rules.allowed_by_scope` (P13.U9's matcher, unchanged). The survey (grep `_matches_glob` over `scripts/lib/`, then check what each site's
   patterns are):

   | Site | Patterns | After P13.U15 |
   |---|---|---|
   | `guard.py:1005` `_evaluate_guard` | scope `allowed_paths` | already `allowed_by_scope` (P13.U9) |
   | `guard.py:1352` `_check_proposed_write` | scope `allowed_paths` | already `allowed_by_scope` (P13.U9) |
   | `shell_guard.py:1405` `_symlink_own_path_denial` | scope `allowed_paths` | **converted** (this unit) |
   | `shell_guard.py:1398` same function | scope `locked_test_paths` | unchanged (P13.U9 froze the literal-or-class reading for `locked_test_paths`) |
   | `ci_guard.py:264,274,287,635,995` | policy `locked_tests` / `protected_paths` | unchanged (never a scope) |
   | `driver_adapters.py:148` `readonly_match` | policy readonly globs | unchanged (never a scope) |
   | `policy.py:129,132` | the policy file path | unchanged |
   | `sandbox.py:556` | Claude Code `Edit` rules | unchanged (host rules, not a scope) |
   | `scope_rules.py:119` `allowed_by_scope` itself | scope `allowed_paths` | the matcher (unchanged) |
   | `scope_rules.py:287,599,755,807` | `locked_test_paths` / locked patterns | unchanged |
   | `triage.py:425,1432,2230` | glob targets / matched tests / locked tests | unchanged |

   The one conversion is `shell_guard.py:1405`: the `allowed_paths` arm of `_symlink_own_path_denial` becomes `if not allowed_by_scope(rel, scope)`,
   with the same denial text and `Next:` hint as today. The function's `locked_test_paths` arm and stop-lane arm are untouched.
2. **A file-path target is literal whether or not the file is tracked.** In `_resolve_targets`, the `literal_files.add(rel)` that today sits on the
   existing-file branch (triage.py:460-462) moves to cover every branch that stores the target as a file path in `allowed_paths`:
   - existing tracked file (unchanged behaviour);
   - **planned target** (triage.py:465-471: the file does not exist, the parent directory exists inside the repository and does not resolve through a
     symlink that leaves it): the target is stored in `allowed_paths` and, when its normalized text holds `*`, `?` or `[`, in `literal_paths`. A
     planned bracket target therefore admits only the path it names; a tracked class sibling is `out_of_scope`, and the pretool hook denies writing
     it. A planned target without metacharacters writes no `literal_paths` entry (byte-identical).
   - The planned-target safety rules are unchanged: a missing ancestor directory still refuses `missing_target` (exit `2`); a target that escapes
     the repository still refuses `path_escapes_repo` (exit `3`); a parent reached through a symlink that leaves the repository still refuses
     `path_escapes_repo` (exit `3`). A planned bracket target with **no** tracked class sibling now takes the planned-target branch and is accepted
     (today it refuses `missing_target` through the glob branch) — that is the intended fix, not a regression: the plain planned target in the same
     shape is already accepted.
3. **Untracked existing files keep today's branch test.** The existing-file branch's test stays `resolved.is_file() or rel in repo_file_set`
   (owner decision 2): an untracked bracket file in an ignored directory, or created after the listing, keeps refusing `missing_target` when no
   tracked file matches its class, and keeps matching class siblings when one does. Widening the existing-file test to the working tree is a separate
   decision (owner decision 2 lists it) because it changes what `repo_files` means for churn, coupling and matched tests too.
4. **Byte-identical without metacharacters or `literal_paths`.** `allowed_by_scope` with an empty `literal_paths` list is exactly
   `_matches_glob(rel, pat)` over `allowed_paths` (the loop falls through to the same call), so every scope with no `literal_paths` keeps every
   decision byte for byte. The planned-target change only adds a `literal_paths` entry when the planned path holds a metacharacter. A human-written
   `--allowed-paths` value is never literal (P11.U2); glob targets and directory targets are never literal (P13.U9).
5. **Line budgets.** `scripts/lib/shell_guard.py` is 2192 lines with no frozen cap (P13.U9's Not-touched list was the only constraint, and this unit
   lifts it for the one arm); the change is one import line and one condition. `scripts/lib/triage.py` is 2370 lines with no frozen cap; the change
   is moving one `literal_files.add` call to cover the planned branch. Neither file needs a budget clause in May touch.

## Compatibility

- **By construction:** every decision for a scope with no `literal_paths` (the matcher is unchanged for that case); every `find` traversal whose
  start point holds no symlink at a class-sibling path of a literal entry; every triage whose targets hold no `*`, `?` or `[`; every
  `--allowed-paths` value; `locked_test_paths`, `protected_paths` and `readonly_paths` matching; `_matches_glob` itself; the planned-target safety
  refusals (`missing_target` for a missing ancestor, `path_escapes_repo` for escapes).
- **Intended narrowing (both planted in the acceptance file, both measured on `8f3a687`):**
  1. a `find -delete` that unlinks a committed symlink whose own path is a class sibling of a `literal_paths` entry is now denied with the existing
     "Blocked write outside allowed_paths" reason (today: allowed);
  2. a planned bracket target with a tracked class sibling no longer admits that sibling (today: the sibling is in `allowed_paths`' glob class and
     writable; after: `out_of_scope` in `guard`, denied by the pretool hook).
- **Intended widening (one, deliberate):** a planned bracket target with **no** tracked class sibling is now accepted as a planned target (today:
  `missing_target`, exit `2`). The plain planned target in the same shape is already accepted, so this removes a metacharacter-only difference; the
  acceptance file plants it as a RED item.
- **Frozen acceptance files:** `tests/acceptance/phase13/test_u9_literal_target_paths.py` uses tracked targets only, so no assertion changes. No other
  frozen acceptance file drives `_symlink_own_path_denial` with a `literal_paths` scope or a bracket planned target.
- **Unit tests whose pinned behaviour changes:** none flips. `tests/unit/test_debt_w1ba.py:512`
  (`test_find_start_point_symlink_outside_scope_is_denied`) uses `SCOPE` with `allowed_paths: ["src/**", "tests/**"]` and no `literal_paths`, so its
  symlink's own path stays outside the scope and denied — unchanged; the implementing session adds the class-sibling-of-a-literal-entry case beside
  it. `tests/unit/test_triage.py:427` (`test_triage_planned_nonexistent_targets_and_safety`) plans `store.ts` (no metacharacter), so every assertion
  including `planned_targets`, `target_details.exists` and the three refusal cases is unchanged; the implementing session adds the bracket planned
  case beside it. `tests/unit/test_scope_rules.py` (P13.U9 cases at 1009+) tests `allowed_by_scope` directly and is unchanged. CLAUDE.md's rule
  ("existing tests may change only where the unit's contract changes the behavior they pin") is met: no existing test pins the two narrowed or the
  one widened behaviour.
- **Frozen spec sentences amended** (the freeze script applies them, each old text exactly once at `8f3a687`):
  1. `docs/specs/phase-13-debt.md` P13.U9, the matcher's call-site sentence:
     "`_check_proposed_write`). An entry listed in `literal_paths` matches `rel`"
     becomes
     "`_check_proposed_write`, and the `allowed_paths` arm of
     `shell_guard._symlink_own_path_denial` (P13.U15; the `locked_test_paths`
     arm keeps `_matches_glob`)). An entry listed in `literal_paths` matches `rel`"
  2. `docs/specs/phase-13-debt.md` P13.U9, the "Never literal" sentence:
     "reading even when they name an existing file),
     glob targets, directory targets (`<dir>/**`)."
     becomes
     "reading even when they name an existing file),
     glob targets, directory targets (`<dir>/**`). A planned file-path target
     (the file does not exist yet) is literal under the same rule: its
     metacharacter-bearing text goes to `allowed_paths` and `literal_paths`
     together, so it admits only the path it names (P13.U15)."
  No other frozen sentence changes: P13.U9's matcher semantics, its widening rule and its schema clause stay as frozen; P13.U7's section is
  untouched (P13.U16 amends it, independently).

## May touch

`scripts/lib/shell_guard.py` (the `allowed_paths` arm of `_symlink_own_path_denial`; one import line), `scripts/lib/triage.py`
(`_resolve_targets`: the `literal_files.add` covers the planned-target branch), `tests/unit/test_debt_w1ba.py` (new cases beside the find
start-point symlink tests at ~512), `tests/unit/test_triage.py` (new cases beside the planned-target tests at ~427),
`tests/unit/test_scope_rules.py` (new cases only, if any), `docs/FOLLOWUPS.md` (resolve lines 327 and 328), `docs/PROGRESS.md`. Not touched:
`scripts/lib/scope_rules.py` (`allowed_by_scope` is already correct), `scripts/lib/guard.py`, `scripts/lib/policy.py`,
`scripts/lib/driver_adapters.py`, `scripts/lib/ci_guard.py`, `scripts/lib/sandbox.py`, `_matches_glob`, `_glob_to_regex`, the schemas,
`docs/specs/phase-13-debt.md` (amended only by the freeze script).

## Acceptance

`tests/acceptance/phase13/test_u15_literal_paths_everywhere.py`, 9 items, all through the public `lcb.py` CLI as subprocesses on synthetic repos
built with `p13_helpers` (a hand-written `.lcb/scope.json` where the test needs a `literal_paths` scope without triage's own rules, exactly as the
P13.U7 unit tests build scopes; otherwise `triage` itself):

| Test | Kind | Checks |
|---|---|---|
| `test_find_delete_refuses_a_symlink_at_a_literal_entry_s_class_sibling` | RED | scope `allowed_paths`/`literal_paths` = `app/users/[id]/page.tsx`, committed symlink `app/users/d/page.tsx -> ../[id]/page.tsx`: `find app/users/d -delete` via `hook-zcode-pretool` denies with "Blocked write outside allowed_paths: 'app/users/d/page.tsx'" |
| `test_find_delete_over_the_literal_target_itself_stays_allowed` | control | `find 'app/users/[id]' -delete` with only the literal file under it: allowed (the literal entry admits its own path) |
| `test_find_delete_of_an_unrelated_symlink_keeps_today_s_decision` | control | no `literal_paths` in the scope, symlink at `notes/link -> ../src/app.py` with `allowed_paths: ["src/**"]`: denied by the link's own path exactly as today |
| `test_a_planned_bracket_target_is_stored_literal` | RED | `triage --targets app/users/newdir/[id]/page.tsx` (parent exists, file does not, tracked sibling `.../i/page.tsx`): scope holds the target in `allowed_paths` **and** `literal_paths`, `planned_targets` names it |
| `test_a_planned_bracket_target_no_longer_admits_its_class_sibling` | RED | the same triage, then a write to `app/users/newdir/i/page.tsx`: `guard --mode cli` reports `out_of_scope`, the pretool hook denies it |
| `test_a_planned_bracket_target_without_a_class_sibling_is_accepted` | RED | no tracked sibling: triage exits `0` (today `missing_target`, exit `2`), the target is in `allowed_paths` and `literal_paths` |
| `test_a_plain_planned_target_writes_no_literal_paths_key` | control | `store.ts` planned target: no `literal_paths` key, `planned_targets` and `target_details.exists` as today |
| `test_a_planned_target_s_safety_refusals_are_unchanged` | control | missing ancestor dir: exit `2` `missing_target`; `../escape.ts`: exit `3` `path_escapes_repo` |
| `test_an_untracked_bracket_file_in_an_ignored_dir_keeps_missing_target` | control | `ignored/app/users/[id]/page.tsx` with no tracked class sibling: exit `2` `missing_target` (owner decision 2 keeps `repo_files` as the test) |

## Evidence (RED on `8f3a687`)

The draft file copied temporarily to `tests/acceptance/phase13/` in this working tree (deleted afterwards, not committed),
`TMPDIR=/var/tmp/lcb-glm-tmp/d2 HOME=/var/tmp/lcb-glm-tmp/d2 .venv/bin/python3 -m pytest -q -p no:cacheprovider
tests/acceptance/phase13/test_u15_literal_paths_everywhere.py` (CPython 3.14):

- **`4 failed, 5 passed in 23.76s`.** The 4 failures are exactly the planted items above: the find-delete over the class-sibling symlink is
  **allowed** today (`AssertionError: assert 'allow' == 'deny'`); the planned bracket target is stored without `literal_paths`
  (`AssertionError: {'schema_version': ..., 'allowed_paths': ['app/users/newdir/[id]/page.tsx'], ...}` — no `literal_paths` key); the sibling
  write is admitted (`AssertionError: ... 'violations': [] ... assert 0 == 3`); the sibling-free planned target refuses `missing_target`
  (`AssertionError: {'ok': False, 'error': 'Target glob matched no repository files: app/users/newdir/[id]/page.tsx', 'code':
  'missing_target', 'exit_code': 2} / assert 2 == 0`). The 5 passes are the controls (the literal target's own traversal, the unrelated
  symlink, the plain planned target, the safety refusals, the ignored-directory case).
- The same run under `--junitxml` confirms no error and no other failure kind.
- Python 3.11 was not run for this draft (the changes are version-independent stdlib; the owner's freeze gate runs the suite on both).

## Known limits

- **`_symlink_own_path_denial`'s `locked_test_paths` arm keeps `_matches_glob`** (P13.U9 froze the literal-or-class reading for locked tests), so a
  symlink at a class sibling of a *locked* bracket pattern is still judged as a class member — that is the frozen reading, not a gap.
- **An untracked existing bracket file outside `repo_files`** (ignored directory, created after the listing, under a symlinked directory) still takes
  the glob branch and refuses `missing_target` or matches class siblings (owner decision 2). Closing it means widening the existing-file test to the
  working tree, which changes `repo_files`'s meaning for churn, coupling and matched tests too.
- **A target under a symlinked directory is stored under its resolved path** (today's behaviour, kept): `linkdir/app/users/[id]/page.tsx` resolves to
  `realdir/app/users/[id]/page.tsx` and is literal under that path; the unresolved spelling is never stored.
- **The stop-lane arm of `_symlink_own_path_denial`** denies everything before the `allowed_paths` arm is reached, so a stop-for-human scope is
  unchanged.

## Owner decisions

1. **The survey's conversion set.** *Recommended: convert exactly the `allowed_paths` arm of `shell_guard._symlink_own_path_denial`* (the table under
   Contract). The alternative — also converting the `locked_test_paths` arm, or the policy-matching sites in `ci_guard.py` — would change what
   P13.U9 froze (`locked_test_paths` keeps the literal-or-class reading) or match policy patterns that have no `literal_paths` counterpart at all.
2. **The existing-file branch's test.** *Recommended: keep `resolved.is_file() or rel in repo_file_set`* (an untracked existing file outside
   `repo_files` keeps today's glob-branch behaviour). The alternative — admitting any existing file in the working tree — would also change churn,
   coupling and matched-test selection (they all read `repo_files`), a much larger unit; the FOLLOWUPS line 328 sentence "a newly created
   `app/users/[id]/page.tsx`" is fully served by the planned-target branch (the file is about to be created, so it does not exist at triage time).
3. **The planned bracket target without a class sibling.** *Recommended: accept it as a planned target* (the intended widening above): the plain
   planned target in the same shape is already accepted, so refusing the bracket spelling is a metacharacter-only difference. The alternative —
   keeping the `missing_target` refusal and storing the entry literal only when a class sibling exists — leaves the developer unable to name the
   file they are about to create.
