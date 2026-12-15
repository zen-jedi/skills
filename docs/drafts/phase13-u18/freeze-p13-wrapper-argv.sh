#!/usr/bin/env bash
# Phase 13 wrapper-argv freeze (P13.U18 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u18/phase-13-wrapper-argv.md` to the new
#      `docs/specs/phase-13-wrapper-argv.md` (one normative section, P13.U18);
#   2. amends no frozen spec sentence (this unit adds a new spec file only);
#   3. moves the acceptance file `docs/drafts/phase13-u18/acceptance/test_u18_wrapper_argv.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 wrapper argv (docs/specs/phase-13-wrapper-argv.md)` with one
#      unticked line to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U18 is not implemented yet, and every failure must
#      be a planted item whose assertion message is today's exact observable answer — never a control
#      and never a fixture error), and the base test set plus every ticked acceptance file, as the
#      Stop hook selects them);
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
BRANCH="${LCB_BRANCH:-claude/p13-wrapper-argv-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u18"
DRAFT_SPEC="$DRAFT_DIR/phase-13-wrapper-argv.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u18.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u18_wrapper_argv.py"
SPEC="docs/specs/phase-13-wrapper-argv.md"
FROZEN_ACC="tests/acceptance/phase13/test_u18_wrapper_argv.py"
EXPECTED_COUNT=23
RED_EXPECTED=6  # the planted items; every one fails before P13.U18
COMMIT_MSG="chore(phase13): freeze P13.U18 wrapper-argv unit (FOLLOWUPS 312, 313, 52)"

die() { echo "freeze-p13-wrapper-argv: $*" >&2; exit 1; }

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
compgen -G "tests/acceptance/phase13/test_u18_*.py" >/dev/null && die "tests/acceptance/phase13/test_u18_*.py already exists"
! grep -qE 'P13\.U18\b' docs/specs/phase-0.md docs/specs/phase-1.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md \
  || die "docs/specs already mentions P13.U18 (a file this freeze does not write)"
! grep -qE 'P13\.U18\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U18"
! grep -q '^## Phase 13 wrapper argv' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 wrapper argv section"
[ "$(grep -c '^### P13\.U18 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U18 section"
# The line budgets the contract states: guard.py untouched within its frozen cap, shell_guard.py
# within this unit's stated budget (2192 on f305711; the implementing session may not grow it past
# 2312).
[ "$(wc -l < scripts/lib/guard.py)" -le 2433 ] || die "scripts/lib/guard.py is over the 2433-line cap"
[ "$(wc -l < scripts/lib/shell_guard.py)" -le 2312 ] || die "scripts/lib/shell_guard.py is over the 2312-line budget"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 3. Append the Phase 13 wrapper argv section to docs/PROGRESS.md --------------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 wrapper argv (docs/specs/phase-13-wrapper-argv.md)

- [ ] P13.U18 Wrapper-prefix argv parsing: the false blocks of the deny-only checks are lifted, the wrapper option gaps closed (FOLLOWUPS 312, 313, 52)
EOF

# --- 4. Pre-commit gates --------------------------------------------------------------------------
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
# item whose assertion records today's exact observable answer (a refusal text main prints today, or
# an allow where the contract denies); no error, and no control test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U18 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

# The controls and paired true blocks, excluded by name: a failure in any of them is never "red as
# intended".
CONTROLS = (
    "test_a_state_deleting_script_under_an_o_cluster",
    "test_a_protected_write_under_an_o_cluster",
    "test_an_o_cluster_with_c_inside",
    "test_other_shells_keep_today_s_cluster_refusal",
    "test_tar_options_with_an_absolute_names_tar",
    "test_cpio_without_no_absolute_filenames",
    "test_an_or_or_reversed_find",
    "test_a_find_pattern_the_reader_cannot_narrow",
    "test_a_find_with_exec",
    "test_a_bare_find_over_a_big_directory",
    "test_a_find_over_a_protected_directory",
    "test_the_spelled_out_wrapper_forms",
    "test_an_in_scope_wrapper_chdir",
    "test_env_s_quoting_is_kept_through_the_re_parse",
    "test_main_s_own_denials",
    "test_guard_py_stays_within_its_line_cap",
    "test_shell_guard_py_stays_within_its_line_budget",
)
# Each RED failure must show today's exact observable answer (the U13/U16 gate's strictness),
# matched per test as a substring of the whitespace-normalized message: today's refusal text for
# the lifted false blocks, today's allow for the gap items. A fixture failure (a non-JSON stdout, a
# missing repo) never matches, so it cannot count as "red as intended".
TODAY = {
    "test_a_benign_script_under_an_o_cluster_is_allowed":
        "Blocked `bash` with a shell option cluster",
    "test_tar_options_with_cpio_no_absolute_filenames_is_allowed":
        "Blocked `cpio` extraction with options from TAR_OPTIONS",
    "test_a_narrow_find_predicate_over_a_big_directory_is_allowed":
        "Blocked write to 'big/",
    "test_a_value_option_inside_a_cluster_or_abbreviated_is_read":
        "('env -iu X -C src rm ../README.md', '') assert 'allow' == 'deny'",
    "test_sudo_a_and_c_values_are_skipped":
        "('sudo -a /tmp/x -D src rm ../README.md', '') assert 'allow' == 'deny'",
    "test_the_attached_env_s_form_is_read":
        "AssertionError: assert 'allow' == 'deny' - deny + allow",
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
    if name.startswith(CONTROLS) or expected is None or expected not in message:
        bad.append(f"unexpected failure: {name}: {message[:200]}")
if red != int(sys.argv[2]):
    bad.append(f"{red} failures, expected {sys.argv[2]}")
if bad:
    raise SystemExit("not red as intended:\n" + "\n".join(bad))
print(f"red as intended: {red} failures, each today's exact answer where the contract changes it")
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

# --- 5. Commit, optional tag & Stop hook ----------------------------------------------------------
git commit -m "$COMMIT_MSG" \
  -m "New docs/specs/phase-13-wrapper-argv.md (P13.U18, draft in docs/drafts/phase13-u18/unit-u18.md): the deny-only checks read wrapper and shell argv exactly (o/O clusters, TAR_OPTIONS scoped to tar/bsdtar/gtar, find predicate-aware nontest charging, wrapper clusters/abbreviations/sudo -a -c/env -S quoting), no new allow of anything main denies for a real write; acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md. Paired true blocks pin the shapes a wrong cluster reading would mis-parse (-eou/-oo with a protected write), the -co/-oc shapes, the non-bash shells, and the four full-charge find shapes (-o, reversed -delete, bracket pattern, -exec). Not closed (each needs a P13.U12-pinned definition or main's own flow): env -C inner-command-from-outer-cwd, the whole-line state check hiding scripts, xargs -0/-r/-n1/-I{}, git config abbreviations." \
  -- "$SPEC" "$DRAFT_SPEC" docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-wrapper-argv: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-wrapper-argv,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U18 is the first unchecked line of its own docs/PROGRESS.md section; it composes with the
     P13.U12 shell-words freeze in either order (disjoint functions of shell_guard.py).
EOF
