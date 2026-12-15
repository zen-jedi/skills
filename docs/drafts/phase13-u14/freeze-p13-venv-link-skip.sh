#!/usr/bin/env bash
# Phase 13 venv-link-skip freeze (P13.U14 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u14/phase-13-venv-link-skip.md` to the new
#      `docs/specs/phase-13-venv-link-skip.md` (one normative section, P13.U14);
#   2. applies the "Frozen spec sentences amended" of `docs/drafts/phase13-u14/unit-u14.md` to
#      `docs/specs/phase-13-debt.md` (P13.U10's section) — each old text must occur exactly once in
#      the file at 0c8b1f3, and the edits are old-text-occurs-exactly-once replacements (no whole-file
#      blob pin), so this freeze and the P13.U13 freeze (which amends P13.U5's section of the same
#      file) can run in either order;
#   3. moves the acceptance file `docs/drafts/phase13-u14/acceptance/test_u14_venv_link_skip.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 venv link skip (docs/specs/phase-13-venv-link-skip.md)` with
#      one unticked line to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U14 is not implemented yet, and every failure must
#      be an accepted verify/CI run where the test wants a refusal), and the base test set plus every
#      ticked acceptance file, as the Stop hook selects them);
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
BRANCH="${LCB_BRANCH:-claude/p13-venv-link-skip-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u14"
DRAFT_SPEC="$DRAFT_DIR/phase-13-venv-link-skip.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u14.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u14_venv_link_skip.py"
SPEC="docs/specs/phase-13-venv-link-skip.md"
FROZEN_ACC="tests/acceptance/phase13/test_u14_venv_link_skip.py"
EXPECTED_COUNT=8
RED_EXPECTED=4  # the planted link-to-ignored-venv items; every one fails before P13.U14
COMMIT_MSG="chore(phase13): freeze P13.U14 venv-link-skip unit (FOLLOWUPS 325)"

die() { echo "freeze-p13-venv-link-skip: $*" >&2; exit 1; }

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
compgen -G "tests/acceptance/phase13/test_u14_*.py" >/dev/null && die "tests/acceptance/phase13/test_u14_*.py already exists"
# No whole-file blob pin on docs/specs/phase-13-debt.md: the P13.U13 freeze amends another section of
# the same file, so the two freezes must be able to run in either order. Each edit below checks its
# own old text occurs exactly once.
! grep -qE 'P13\.U14\b' docs/specs/phase-0.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md docs/specs/phase-1.md || die "docs/specs already mentions P13.U14 (a file this freeze does not write)"
! grep -qE 'P13\.U14\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U14"
! grep -q '^## Phase 13 venv link skip' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 venv link skip section"
[ "$(grep -c '^### P13\.U14 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U14 section"
grep -q '^### P13\.U10 — ' docs/specs/phase-13-debt.md || die "docs/specs/phase-13-debt.md has no P13.U10 section (freeze after the P13 debt freeze)"
# freeze-p13-u4-amendment.sh pins the whole-file blob of docs/specs/phase-13-debt.md, so this freeze
# (which edits the same file) must run after it.
grep -q 'ci_install\.py' docs/specs/phase-13-debt.md \
  || die "docs/specs/phase-13-debt.md does not mention ci_install.py: freeze after freeze-p13-u4-amendment.sh"
# The pending P13.U4 amendment caps ci_guard.py at <= 1030 lines; this unit must not grow it.
[ "$(wc -l < scripts/lib/ci_guard.py)" -le 1030 ] || die "scripts/lib/ci_guard.py is over the 1030-line cap of the pending P13.U4 amendment"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file (at 0c8b1f3 and after the U4 amendment).
EDITS = [
    # P13.U14: phase-13-debt P13.U10, the "never asks git" sentence
    ("docs/specs/phase-13-debt.md", "P13.U14",
     "violation per path) and, apart from the skip\ndecision, never asks git about ignored files.",
     "violation per path); apart from the skip decision it asks git about\n"
     "ignored files only for directories the walk cannot read (debt-w3's\n"
     "fail-closed unreadable-directory rule, kept by P13.U14)."),
    # P13.U14: phase-13-debt P13.U10, the "Symlinks are never descended into" sentence
    ("docs/specs/phase-13-debt.md", "P13.U14",
     "(fail closed). Symlinks are never descended into. No new reason code. When",
     "(fail closed). The sourceless-bytecode walk follows in-tree directory\n"
     "symlinks (debt-w3) and takes its venv-skip decision on the repository path\n"
     "where it meets the directory, so a non-ignored link to an ignored virtualenv\n"
     "is walked and its `.pyc` reported (P13.U14); a link that resolves outside\n"
     "the repository is never walked, and it is not reported either when its target\n"
     "holds a `pyvenv.cfg`; the special-file walk never descends into a symlink.\n"
     "No new reason code. When"),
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

# --- 4. Append the Phase 13 venv link skip section to docs/PROGRESS.md ----------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 venv link skip (docs/specs/phase-13-venv-link-skip.md)

- [ ] P13.U14 The venv-skip test runs on the repository path where the walk meets the directory (FOLLOWUPS 325)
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
# link-to-ignored-venv item whose assertion records today's accepted run; no error, and no control
# test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U14 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

CONTROLS = ("test_an_ignored_virtualenv_met_by_its_own_path", "test_a_link_to_an_outside_virtualenv",
            "test_a_link_that_leaves_the_repository", "test_a_non_ignored_virtualenv")
bad, red = [], 0
for case in ET.parse(sys.argv[1]).getroot().iter("testcase"):
    name = case.get("name", "")
    if case.find("error") is not None:
        bad.append(f"error: {name}")
    failure = case.find("failure")
    if failure is None:
        continue
    red += 1
    message = failure.get("message") or ""
    # verify refusals print {'ok': True, ...}; the CI one prints {'schema_version': ..., 'ok': True, ...}
    if name.startswith(CONTROLS) or "'ok': True" not in message:
        bad.append(f"unexpected failure: {name}: {message[:200]}")
if red != int(sys.argv[2]):
    bad.append(f"{red} failures, expected {sys.argv[2]}")
if bad:
    raise SystemExit("not red as intended:\n" + "\n".join(bad))
print(f"red as intended: {red} failures, each an accepted run where the contract refuses")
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
  -m "New docs/specs/phase-13-venv-link-skip.md (P13.U14, draft in docs/drafts/phase13-u14/unit-u14.md); amended two sentences of ### P13.U10 in docs/specs/phase-13-debt.md (the git-ignored-files sentence admits debt-w3's _ignored call for unreadable directories; the symlink sentence describes the split between the two walks); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md." \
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
freeze-p13-venv-link-skip: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-venv-link-skip,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U14 is the first unchecked line of its own docs/PROGRESS.md section; it may be implemented
     before or after P13.U13 (the two units touch disjoint files).
EOF
