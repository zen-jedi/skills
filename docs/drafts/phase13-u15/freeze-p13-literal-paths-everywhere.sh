#!/usr/bin/env bash
# Phase 13 literal-paths-everywhere freeze (P13.U15 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u15/phase-13-literal-paths-everywhere.md` to the new
#      `docs/specs/phase-13-literal-paths-everywhere.md` (one normative section, P13.U15);
#   2. applies the "Frozen spec sentences amended" of `docs/drafts/phase13-u15/unit-u15.md` to
#      `docs/specs/phase-13-debt.md` (P13.U9's section) — each old text must occur exactly once in
#      the file at 8f3a687, and the edits are old-text-occurs-exactly-once replacements (no
#      whole-file blob pin), so this freeze and the P13.U16 freeze (which amends P13.U7's section
#      of the same file) can run in either order;
#   3. moves the acceptance file `docs/drafts/phase13-u15/acceptance/test_u15_literal_paths_everywhere.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 literal paths everywhere (docs/specs/phase-13-literal-paths-everywhere.md)`
#      with one unticked line to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U15 is not implemented yet, and every failure must
#      be a planted item whose assertion message starts with today's exact answer — an allowed
#      traversal or today's stored non-literal scope — never a control and never a fixture error), and the base test set plus every ticked acceptance file, as the Stop hook selects them);
#   6. commits, then moves `spec-frozen` to the new commit and runs `.claude/hooks/stop_check.py`
#      (skipped when `LCB_REHEARSAL=1`).
#
# Knobs (environment; unset before any child runs): LCB_REPO, LCB_PY, LCB_BRANCH, LCB_WORKERS,
# LCB_REHEARSAL=1 (no tag step, no Stop hook), LCB_FROZEN_BASE (the ref the frozen paths must still
# equal; default spec-frozen — a rehearsal in a clone whose spec-frozen tag is stale passes HEAD),
# LCB_GATE_SUITE=0 (rehearsal only: skip the base-suite pytest gate, for agents that must not run the
# whole suite).
set -euo pipefail

REPO="${LCB_REPO:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}"
cd "$REPO"
PY="${LCB_PY:-$REPO/.venv/bin/python3}"
BRANCH="${LCB_BRANCH:-claude/p13-literal-paths-everywhere-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u15"
DRAFT_SPEC="$DRAFT_DIR/phase-13-literal-paths-everywhere.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u15.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u15_literal_paths_everywhere.py"
SPEC="docs/specs/phase-13-literal-paths-everywhere.md"
FROZEN_ACC="tests/acceptance/phase13/test_u15_literal_paths_everywhere.py"
EXPECTED_COUNT=10
RED_EXPECTED=3  # the planted items; every one fails before P13.U15
COMMIT_MSG="chore(phase13): freeze P13.U15 literal-paths-everywhere unit (FOLLOWUPS 327, 328)"

die() { echo "freeze-p13-literal-paths-everywhere: $*" >&2; exit 1; }

# --- 0. Preflight ---------------------------------------------------------------------------------
[ "$GATE_SUITE" = "1" ] || [ "$REHEARSAL" = "1" ] || die "LCB_GATE_SUITE=0 is allowed only with LCB_REHEARSAL=1"
[ -x "$PY" ] || die "interpreter $PY not found (set LCB_PY or create .venv)"
"$PY" -c 'import sys; assert sys.version_info >= (3, 11)' || die "$PY is older than 3.11"
"$PY" -c 'import pytest, yaml, jsonschema' || die "$PY lacks dev deps (pip install -r requirements-dev.txt)"
"$PY" -c 'import xdist' 2>/dev/null || [ "$WORKERS" = "0" ] || die "$PY lacks pytest-xdist (or set LCB_WORKERS=0)"
RUFF=""
if [ -x "$REPO/.venv/bin/ruff" ]; then
  RUFF="$REPO/.venv/bin/ruff"
elif [ -x "$(dirname "$PY")/ruff" ]; then
  RUFF="$(dirname "$PY")/ruff"
elif command -v ruff >/dev/null; then
  RUFF="$(command -v ruff)"
else
  die "ruff not found"
fi
XDIST=()
[ "$WORKERS" = "0" ] || XDIST=(-n "$WORKERS")

[ "$(git symbolic-ref --short HEAD)" = "$BRANCH" ] || die "not on branch $BRANCH"
[ -z "$(git status --porcelain --untracked-files=normal -- . ':!.venv')" ] || die "working tree is not clean"
git rev-parse -q --verify "$FROZEN_BASE^{commit}" >/dev/null || die "ref $FROZEN_BASE is missing"
[ -z "$(git diff --name-only "$FROZEN_BASE" -- tests/acceptance docs/specs .claude CLAUDE.md)" ] \
  || die "frozen paths already differ from $FROZEN_BASE"

for f in "$DRAFT_SPEC" "$DRAFT_UNIT" "$DRAFT_ACC"; do
  [ -f "$f" ] || die "draft file $f missing"
  git ls-files --error-unmatch "$f" >/dev/null 2>&1 || die "$f is not committed"
done
[ ! -e "$SPEC" ] || die "$SPEC already exists"
compgen -G "tests/acceptance/phase13/test_u15_*.py" >/dev/null && die "tests/acceptance/phase13/test_u15_*.py already exists"
# No whole-file blob pin on docs/specs/phase-13-debt.md: the P13.U16 freeze amends another section of
# the same file, so the two freezes must be able to run in either order. Each edit below checks its
# own old text occurs exactly once.
! grep -qE 'P13\.U15\b' docs/specs/phase-0.md docs/specs/phase-1.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md \
  || die "docs/specs already mentions P13.U15 (a file this freeze does not write)"
! grep -qE 'P13\.U15\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U15"
! grep -q '^## Phase 13 literal paths everywhere' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 literal paths everywhere section"
[ "$(grep -c '^### P13\.U15 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U15 section"
grep -q '^### P13\.U9 — ' docs/specs/phase-13-debt.md || die "docs/specs/phase-13-debt.md has no P13.U9 section (freeze after the P13 debt freeze)"
# freeze-p13-u4-amendment.sh pins the whole-file blob of docs/specs/phase-13-debt.md, so this freeze
# (which edits the same file) must run after it.
grep -q 'ci_install\.py' docs/specs/phase-13-debt.md \
  || die "docs/specs/phase-13-debt.md does not mention ci_install.py: freeze after freeze-p13-u4-amendment.sh"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file (at 8f3a687 and after the U4 amendment).
EDITS = [
    # P13.U15: phase-13-debt P13.U9, the matcher's call-site sentence (the helper now replaces
    # every allowed_paths check, not just the two in guard.py)
    ("docs/specs/phase-13-debt.md", "P13.U15",
     "One helper,\n"
     "  `scope_rules.allowed_by_scope(rel, scope)`, replaces the two\n"
     "  `any(_matches_glob(rel, pat) for pat in allowed_paths)` checks in `guard.py`\n"
     "  (`rel` and its resolution in `_evaluate_guard`; the write target in\n"
     "  `_check_proposed_write`).",
     "One helper,\n"
     "  `scope_rules.allowed_by_scope(rel, scope)`, replaces every\n"
     "  `any(_matches_glob(rel, pat) for pat in allowed_paths)` check that matches a\n"
     "  scope's `allowed_paths` (P13.U15): the two in `guard.py` (`rel` and its\n"
     "  resolution in `_evaluate_guard`; the write target in `_check_proposed_write`)\n"
     "  and the `allowed_paths` arm of `shell_guard._symlink_own_path_denial` (the\n"
     "  `locked_test_paths` arm keeps `_matches_glob`)."),
    # P13.U15: phase-13-debt P13.U9, the "Never literal" sentence
    ("docs/specs/phase-13-debt.md", "P13.U15",
     "reading even when they name an existing file),\n  glob targets, directory targets (`<dir>/**`).",
     "reading even when they name an existing file),\n"
     "  glob targets, directory targets (`<dir>/**`). A planned file-path target\n"
     "  (the file does not exist yet) is literal under the same rule: its\n"
     "  metacharacter-bearing text goes to `allowed_paths` and `literal_paths`\n"
     "  together, so it admits only the path it names (P13.U15)."),
]

text = Path("docs/specs/phase-13-debt.md").read_text(encoding="utf-8")
for rel, unit, old, new in EDITS:
    n = text.count(old)
    if n != 1:
        raise SystemExit(f"{rel} ({unit}): expected the old text exactly once, found {n}: {old!r}")
    text = text.replace(old, new, 1)
    if text.count(new) != 1:
        raise SystemExit(f"{rel} ({unit}): the new text does not occur exactly once after the edit")
Path(rel).write_text(text, encoding="utf-8")
print(f"amended {len(EDITS)} sentences in {rel}")
PY

# --- 3. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 4. Append the Phase 13 literal paths everywhere section to docs/PROGRESS.md -------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 literal paths everywhere (docs/specs/phase-13-literal-paths-everywhere.md)

- [ ] P13.U15 Every place a scope path is matched honours `literal_paths` (FOLLOWUPS 327, 328)
EOF

# --- 5. Pre-commit gates --------------------------------------------------------------------------
export PATH="$(dirname "$PY"):$PATH"
"$RUFF" check scripts tests
"$PY" scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions >/dev/null
"$PY" scripts/lcb.py --repo . ground --check-links \
  --docs README.md SUPPORT.md "adapters/**/README.md" "scripts/**/README.md" \
  "skills/**/SKILL.md" "tests/**/README.md" "docs/*.md" "$SPEC" >/dev/null

TMP_HOME="$(mktemp -d)"
TICKED_LIST="$(mktemp)"
RED_LOG="$(mktemp)"
RED_XML="$(mktemp)"
cleanup_tmp() { rm -rf "$TMP_HOME" "$TICKED_LIST" "$RED_LOG" "$RED_XML"; }
trap cleanup_tmp EXIT

collected="$(HOME="$TMP_HOME" "$PY" -m pytest -q --collect-only -p no:cacheprovider "$FROZEN_ACC" | tail -n 1)"
echo "collected $FROZEN_ACC: $collected"
echo "$collected" | grep -qx "$EXPECTED_COUNT tests collected.*" \
  || die "expected $EXPECTED_COUNT tests collected in $FROZEN_ACC, got: $collected"

# The frozen file must be red on this tree for the intended reason only: every failure is a planted
# item whose assertion records today's allowed traversal, today's non-literal scope or today's
# missing_target refusal; no error, and no control test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U15 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

# The controls, excluded by name: a failure in any of them is never "red as intended".
CONTROLS = (
    "test_find_delete_over_the_literal_target",
    "test_find_delete_of_a_symlink_at_an_admitted_path",
    "test_find_delete_of_an_unrelated_symlink",
    "test_a_planned_bracket_target_without_a_class_match",
    "test_a_plain_planned_target",
    "test_a_planned_target_s_safety_refusals",
    "test_an_untracked_bracket_file",
)
# Each RED failure must show today's exact observable answer (the U13 gate's strictness), matched
# per test: the whitespace-normalized message starts with today's decision or today's stored shape.
# A fixture failure ("lcb ... exited N, expected M") or an error never matches, so it cannot count
# as "red as intended".
TODAY = {
    # the find-delete over the class-sibling symlink is allowed today
    "test_find_delete_refuses_a_symlink_at_a_literal_entry_s_class_sibling":
        "AssertionError: assert 'allow' == 'deny'",
    # today's stored scope has no literal_paths key
    "test_a_planned_bracket_target_is_stored_literal":
        "AssertionError: {'schema_version': '1.0', 'allowed_paths'",
    # today's guard admits the sibling write (ok: True, no violations)
    "test_a_planned_bracket_target_no_longer_admits_its_class_sibling":
        "AssertionError: {'schema_version': '1.0', 'ok': True",
}
bad, red = [], 0
for case in ET.parse(sys.argv[1]).getroot().iter("testcase"):
    name = case.get("name", "")
    if case.find("error") is not None:
        bad.append(f"error: {name}")
    failure = case.find("failure")
    if failure is None:
        continue
    red += 1
    message = " ".join((failure.get("message") or "").split())
    expected = TODAY.get(name)
    if name.startswith(CONTROLS) or expected is None or not message.startswith(expected):
        bad.append(f"unexpected failure: {name}: {message[:200]}")
if red != int(sys.argv[2]):
    bad.append(f"{red} failures, expected {sys.argv[2]}")
if bad:
    raise SystemExit("not red as intended:\n" + "\n".join(bad))
print(f"red as intended: {red} failures, each an allowed traversal or a non-literal scope where the contract refuses")
PY

# The Stop hook's selection: everything outside tests/acceptance, plus the acceptance file of every
# unit ever ticked in docs/PROGRESS.md since spec-frozen (stop_check.ticked_units, imported as is).
"$PY" - "$TICKED_LIST" <<'PY'
import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("stop_check", ".claude/hooks/stop_check.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)
out = []
for phase, unit in sorted(mod.ticked_units()):
    files = sorted((mod.ROOT / "tests" / "acceptance" / f"phase{phase}").glob(f"test_u{unit}_*.py"))
    if not files:
        raise SystemExit(f"P{phase}.U{unit} is ticked in docs/PROGRESS.md but has no acceptance file")
    out += [str(f.relative_to(mod.ROOT)) for f in files]
Path(sys.argv[1]).write_text("".join(f"{p}\n" for p in out), encoding="utf-8")
PY
mapfile -t acceptance <"$TICKED_LIST"
! grep -qxF "$FROZEN_ACC" "$TICKED_LIST" || die "$FROZEN_ACC is selected as ticked before it was implemented"
base=()
for p in tests/*; do
  name="${p##*/}"
  if { [ -d "$p" ] && [ "$name" != acceptance ] && [ "$name" != __pycache__ ]; } || [[ "$name" == test_* ]]; then
    base+=("$p")
  fi
done
echo "pre-commit pytest: ${#base[@]} base paths + ${#acceptance[@]} ticked acceptance files"
if [ "$GATE_SUITE" = "1" ]; then
  HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -x -p no:cacheprovider "${XDIST[@]}" \
    "${base[@]}" "${acceptance[@]}"
else
  echo "rehearsal: base-suite gate skipped (LCB_GATE_SUITE=0)"
fi

# --- 6. Commit, optional tag & Stop hook ----------------------------------------------------------
git commit -m "$COMMIT_MSG" \
  -m "New docs/specs/phase-13-literal-paths-everywhere.md (P13.U15, draft in docs/drafts/phase13-u15/unit-u15.md); amended two sentences of ### P13.U9 in docs/specs/phase-13-debt.md (the matcher's call sites gain _symlink_own_path_denial's allowed_paths arm; a planned file-path target is literal under the same rule); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md." \
  -- "$SPEC" "$DRAFT_SPEC" docs/specs/phase-13-debt.md docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
echo "freeze commit: $(git rev-parse HEAD)"
[ -z "$(git status --porcelain --untracked-files=normal -- . ':!.venv')" ] \
  || die "working tree not clean after the commit: $(git status --porcelain -- . ':!.venv')"

if [ "$REHEARSAL" = "1" ]; then
  echo "rehearsal: spec-frozen not moved, Stop hook not run"
  exit 0
fi

git tag -f spec-frozen HEAD
printf '{}' | CLAUDE_PROJECT_DIR="$REPO" HOME="$TMP_HOME" "$PY" .claude/hooks/stop_check.py
cat <<EOF
freeze-p13-literal-paths-everywhere: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-literal-paths-everywhere,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U15 is the first unchecked line of its own docs/PROGRESS.md section; it may be implemented
     before or after P13.U16 (the two units touch disjoint files).
EOF
