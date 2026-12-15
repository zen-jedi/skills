#!/usr/bin/env bash
# P13.U4 amendment freeze (the installer check moves to scripts/lib/ci_install.py) — run by the owner, never by an
# agent.
#
# What it does, in one commit on the target branch:
#   1. replaces the "May touch" and "Acceptance" paragraphs of `### P13.U4` in `docs/specs/phase-13-debt.md`
#      with the amended text of `docs/drafts/phase13-debt/unit-u4-amendment.md` (each old text must occur
#      exactly once in the file at 52fece5);
#   2. moves `docs/drafts/phase13-debt/acceptance/test_u4_ci_install_module.py` to `tests/acceptance/phase13/`;
#   3. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`, `lcb ground --check-links`,
#      `pytest --collect-only` on the moved file with its exact count, the moved file itself (it must fail on
#      exactly its seven module checks, because P13.U4 is not implemented yet, while the `ci_guard.py` line cap
#      already holds), and the base test set plus every ticked acceptance file, as the Stop hook selects them);
#   4. commits, then moves `spec-frozen` to the new commit and runs `.claude/hooks/stop_check.py`
#      (skipped when `LCB_REHEARSAL=1`).
# `docs/PROGRESS.md` is unchanged: the P13.U4 line stays unticked and its stop-hook selection
# (`tests/acceptance/phase13/test_u4_*.py`) picks up the new file once the line is ticked.
#
# Knobs (environment; unset before any child runs): LCB_REPO, LCB_PY, LCB_BRANCH, LCB_WORKERS,
# LCB_REHEARSAL=1 (no tag step, no Stop hook), LCB_FROZEN_BASE (the ref the frozen paths must still equal;
# default spec-frozen), LCB_GATE_SUITE=0 (rehearsal only: skip the base-suite pytest gate).
set -euo pipefail

REPO="${LCB_REPO:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}"
cd "$REPO"
PY="${LCB_PY:-$REPO/.venv/bin/python3}"
BRANCH="${LCB_BRANCH:-claude/p13-u4-amendment-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-debt"
DRAFT_UNIT="$DRAFT_DIR/unit-u4-amendment.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u4_ci_install_module.py"
SPEC="docs/specs/phase-13-debt.md"
FROZEN_ACC="tests/acceptance/phase13/test_u4_ci_install_module.py"
EXPECTED_COUNT=8
RED_EXPECTED=7  # every check except the ci_guard.py line cap fails before P13.U4 is implemented
# Blobs this freeze relies on, at 52fece5 (unchanged on main through 837ed86).
BLOBS=(
  "docs/specs/phase-13-debt.md:3118e615c2ee73b775ab8d06d9971dc70b81743a"
  "tests/acceptance/phase13/test_u4_ci_self_install.py:6d89213bed86b94255cdfa0133957dc8ffc74d15"
)
CI_GUARD_CAP=1030
COMMIT_MSG="chore(phase13): freeze the P13.U4 amendment (installer check in scripts/lib/ci_install.py)"

die() { echo "freeze-p13-u4-amendment: $*" >&2; exit 1; }

check_blob() {
  local got
  got="$(git hash-object "$1")"
  [ "$got" = "$2" ] || die "$1 is $got, expected $2"
}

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

for f in "$DRAFT_UNIT" "$DRAFT_ACC"; do
  [ -f "$f" ] || die "draft file $f missing"
  git ls-files --error-unmatch "$f" >/dev/null 2>&1 || die "$f is not committed"
done
[ ! -e "$FROZEN_ACC" ] || die "$FROZEN_ACC already exists"
for entry in "${BLOBS[@]}"; do
  check_blob "${entry%%:*}" "${entry#*:}"
done
grep -qxF -- "- [ ] P13.U4 One supported way to install the change's own package in CI (FOLLOWUPS 24)" docs/PROGRESS.md \
  || die "docs/PROGRESS.md does not have P13.U4 unticked (amend before the unit lands)"
[ ! -e scripts/lib/ci_install.py ] || die "scripts/lib/ci_install.py already exists"
[ "$(wc -l < scripts/lib/ci_guard.py)" -le "$CI_GUARD_CAP" ] || die "scripts/lib/ci_guard.py is over $CI_GUARD_CAP lines"
! grep -q 'ci_install\.py' "$SPEC" || die "$SPEC already mentions ci_install.py"

# --- 1. Amend the frozen P13.U4 section -----------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

SPEC = Path("docs/specs/phase-13-debt.md")
# (old, new): `old` must occur exactly once in the file at 52fece5.
EDITS = [
    (
        "**May touch.** `scripts/lib/ci_guard.py` (`_run_ci_commands` preflight and a\n"
        "new `_installer_problem(argv, root)`; net `<= +90` lines), `scripts/lib/junit.py`\n",
        "**May touch.** `scripts/lib/ci_guard.py` (only `_run_ci_commands`'s preflight,\n"
        "the `skipped` handling in `_evaluate_ci_policy` and their imports; net `<= +12`\n"
        "lines, and the file stays `<= 1030` lines), new `scripts/lib/ci_install.py`\n"
        "(stdlib only, `<= 200` lines; it exposes `ci_install_violations(policy, root)`\n"
        "and `installer_problem(argv, root)` and holds every helper of the installer\n"
        "check), `scripts/lib/junit.py`\n",
    ),
    (
        "**Acceptance.** `tests/acceptance/phase13/test_u4_ci_self_install.py` (26 tests).\n",
        "**Acceptance.** `tests/acceptance/phase13/test_u4_ci_self_install.py` (26 tests)\n"
        "and `tests/acceptance/phase13/test_u4_ci_install_module.py` (8 tests: the module,\n"
        "its two entry points, `ci_guard.py` delegating to it, and both line caps).\n"
        "Amended on the owner's decision of 2026-12-15 (the first implementation needed\n"
        "net +271 lines in `ci_guard.py`); full detail:\n"
        "`docs/drafts/phase13-debt/unit-u4-amendment.md`.\n",
    ),
]
text = SPEC.read_text(encoding="utf-8")
for old, new in EDITS:
    n = text.count(old)
    if n != 1:
        raise SystemExit(f"{SPEC}: expected the old text exactly once, found {n}: {old!r}")
    text = text.replace(old, new, 1)
    if text.count(new) != 1:
        raise SystemExit(f"{SPEC}: the new text does not occur exactly once after the edit")
SPEC.write_text(text, encoding="utf-8")
print(f"amended {len(EDITS)} paragraphs in {SPEC}")
PY

# --- 2. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 3. Pre-commit gates --------------------------------------------------------------------------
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

# The frozen file must be red on this tree for the intended reason only: the module does not exist yet, and the
# ci_guard.py line cap already holds.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U4 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

bad, red = [], 0
for case in ET.parse(sys.argv[1]).getroot().iter("testcase"):
    name = case.get("name", "")
    if case.find("error") is not None:
        bad.append(f"error: {name}")
    failed = case.find("failure") is not None
    if name == "test_ci_guard_stays_within_its_line_cap":
        if failed:
            bad.append("the ci_guard.py line cap fails already")
        continue
    if failed:
        red += 1
    else:
        bad.append(f"passes before the module exists: {name}")
if red != int(sys.argv[2]):
    bad.append(f"{red} failures, expected {sys.argv[2]}")
if bad:
    raise SystemExit("not red as intended:\n" + "\n".join(bad))
print(f"red as intended: {red} module checks fail, the ci_guard.py line cap holds")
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

# --- 4. Commit, optional tag & Stop hook ----------------------------------------------------------
git commit -m "$COMMIT_MSG" \
  -m "Amended the May touch and Acceptance paragraphs of ### P13.U4 in docs/specs/phase-13-debt.md (draft: docs/drafts/phase13-debt/unit-u4-amendment.md): the installer check moves to a new stdlib module scripts/lib/ci_install.py (<= 200 lines), ci_guard.py keeps only the preflight (net <= +12, <= 1030 lines). New acceptance file tests/acceptance/phase13/test_u4_ci_install_module.py (8 tests). docs/PROGRESS.md unchanged." \
  -- "$SPEC" "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-u4-amendment: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: point spec-frozen at the merge commit and push it to origin (-f);
  4. unpark claude/p13-u4 per docs/drafts/phase13-debt/unit-u4-amendment.md ("Unparking the branch").
EOF
