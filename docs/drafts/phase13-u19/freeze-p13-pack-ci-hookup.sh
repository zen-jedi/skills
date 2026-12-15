#!/usr/bin/env bash
# Phase 13 pack-CI-hookup freeze (P13.U19 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u19/phase-13-pack-ci-hookup.md` to the new
#      `docs/specs/phase-13-pack-ci-hookup.md` (one normative section, P13.U19);
#   2. amends no frozen spec sentence (P11.U4 never listed the `bare` entry set; P0.U7's May-touch already
#      names `adapters/github-actions/lcb-guard.yml`), so this freeze only adds the new spec file;
#   3. moves the acceptance file `docs/drafts/phase13-u19/acceptance/test_u19_pack_ci_hookup.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 pack CI hookup (docs/specs/phase-13-pack-ci-hookup.md)` with one
#      unticked line to `docs/PROGRESS.md`, and appends the unit's `docs/FOLLOWUPS.md` line;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U19 is not implemented yet, and every failure must be a
#      planted item whose assertion records today's missing Tier 0 paths or today's clean strict validate —
#      never a control and never a fixture error), and the base test set plus every ticked acceptance
#      file, as the Stop hook selects them);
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
BRANCH="${LCB_BRANCH:-claude/p13-pack-ci-hookup-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u19"
DRAFT_SPEC="$DRAFT_DIR/phase-13-pack-ci-hookup.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u19.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u19_pack_ci_hookup.py"
SPEC="docs/specs/phase-13-pack-ci-hookup.md"
FROZEN_ACC="tests/acceptance/phase13/test_u19_pack_ci_hookup.py"
EXPECTED_COUNT=10
RED_EXPECTED=5  # the planted items; every one fails before P13.U19
COMMIT_MSG="chore(phase13): freeze P13.U19 pack-CI-hookup unit (roadmap G, CI-workflow half)"

die() { echo "freeze-p13-pack-ci-hookup: $*" >&2; exit 1; }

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
compgen -G "tests/acceptance/phase13/test_u19_*.py" >/dev/null && die "tests/acceptance/phase13/test_u19_*.py already exists"
! grep -qE 'P13\.U19\b' docs/specs/phase-0.md docs/specs/phase-1.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-13-debt.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md \
  || die "docs/specs already mentions P13.U19 (a file this freeze does not write)"
! grep -qE 'P13\.U19\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U19"
! grep -q '^## Phase 13 pack CI hookup' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 pack CI hookup section"
[ "$(grep -c '^### P13\.U19 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U19 section"
# The frozen pack.py cap (pinned by the phase-11 acceptance): the implementing unit must keep the file
# within it or move the strict check to pack_validate.py.
[ "$(wc -l < scripts/lib/pack.py)" -lt 1957 ] || die "scripts/lib/pack.py is at or over the 1957-line cap"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
# None: P11.U4's frozen contract never lists the `bare` entry set and P0.U7's May-touch already names
# `adapters/github-actions/lcb-guard.yml`, so this freeze adds a spec file and amends nothing.

# --- 3. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 4. Append the Phase 13 pack CI hookup section to docs/PROGRESS.md and the FOLLOWUPS line ------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 pack CI hookup (docs/specs/phase-13-pack-ci-hookup.md)

- [ ] P13.U19 Every `pack` bundle ships the Tier 0 git hooks and the CI workflow (roadmap G, failure item 1)
EOF
cat >> docs/FOLLOWUPS.md <<'EOF'
- 2026-12-16 roadmap G: the packed `bare.zip` (98 files at f305711) ships the sensors and the README whose Tier 0 bullet names `adapters/git-hooks/` and `adapters/github-actions/lcb-guard.yml`, but neither directory is staged for any `--target`, and `validate --strict` never checks the claim — the roadmap's failure item 1 (the CI workflow is not in the archive). Drafted as P13.U19 (every target stages the two adapter directories byte-identical; `validate --strict` refuses a Tier 0 claim whose named files are missing) under docs/drafts/phase13-u19/, waiting for the owner's freeze.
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
# item whose assertion records today's missing Tier 0 paths or today's clean strict validate; no error,
# and no control test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U19 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

# The controls, excluded by name: a failure in any of them is never "red as intended".
CONTROLS = (
    "test_the_bundle_stays_free_of_claude_and_docs",
    "test_a_repository_without_the_directories_stages_nothing",
    "test_pack_py_stays_under_the_frozen_cap",
    "test_validate_strict_passes_when_the_claim_is_backed",
    "test_validate_non_strict_never_runs_the_check",
)
# Each RED failure must show today's exact observable answer, matched per test: the whitespace-normalized
# message starts with today's missing-path or clean-validate assertion. A fixture failure ("lcb ... exited
# N, expected M") or an error never matches, so it cannot count as "red as intended".
TODAY = {
    "test_bare_ships_the_tier0_git_hooks_and_the_ci_workflow":
        "AssertionError: adapters/git-hooks/pre-commit is not in the bare bundle",
    "test_the_hook_scripts_keep_the_executable_bit":
        "AssertionError: ('adapters/git-hooks/pre-commit', None)",
    "test_every_host_target_ships_the_same_four_paths":
        "AssertionError: ('antigravity', 'adapters/git-hooks/pre-commit')",
    "test_the_manifest_lists_the_new_paths":
        "AssertionError: adapters/git-hooks/pre-commit",
    "test_validate_strict_refuses_a_tier0_claim_without_the_files":
        "AssertionError: {'ok': True, 'schema_version': '1.0', 'exit_code': 0, 'strict': True,",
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
print(f"red as intended: {red} failures, each a Tier 0 path the bundle does not ship or a claim strict validate does not enforce")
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
git add docs/FOLLOWUPS.md
git commit -m "$COMMIT_MSG" \
  -m "New docs/specs/phase-13-pack-ci-hookup.md (P13.U19, draft in docs/drafts/phase13-u19/unit-u19.md); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md; one new docs/FOLLOWUPS.md line (the roadmap G CI-workflow gap this unit closes)." \
  -- "$SPEC" "$DRAFT_SPEC" docs/PROGRESS.md docs/FOLLOWUPS.md "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-pack-ci-hookup: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-pack-ci-hookup,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U19 is the first unchecked line of its own docs/PROGRESS.md section.
EOF
