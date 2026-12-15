#!/usr/bin/env bash
# Phase 13 PATH-entries freeze (P13.U13 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u13/phase-13-path-entries.md` to the new
#      `docs/specs/phase-13-path-entries.md` (one normative section, P13.U13);
#   2. applies the "Frozen spec sentences amended" of `docs/drafts/phase13-u13/unit-u13.md` to
#      `docs/specs/phase-13-debt.md` (P13.U5's section) and `docs/specs/phase-1.md` (P1.U3's
#      interpreter sentence) — each old text must occur exactly once in the file at 0c8b1f3, and the
#      edits are old-text-occurs-exactly-once replacements (no whole-file blob pin), so this freeze
#      and the P13.U14 freeze (which amends P13.U10's section of the same file) can run in either
#      order; the interpreter_check cap edit accepts the pre- or post-P13.U17 spelling (review
#      round 1), so the P13.U17 amendment freeze composes with this one in either order too;
#   3. moves the acceptance file `docs/drafts/phase13-u13/acceptance/test_u13_path_entries.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 PATH entries (docs/specs/phase-13-path-entries.md)` with one
#      unticked line to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U13 is not implemented yet, and every failure must
#      be a profile printed where the test wants a refusal), and the base test set plus every ticked
#      acceptance file, as the Stop hook selects them);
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
BRANCH="${LCB_BRANCH:-claude/p13-path-entries-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u13"
DRAFT_SPEC="$DRAFT_DIR/phase-13-path-entries.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u13.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u13_path_entries.py"
SPEC="docs/specs/phase-13-path-entries.md"
FROZEN_ACC="tests/acceptance/phase13/test_u13_path_entries.py"
EXPECTED_COUNT=9
RED_EXPECTED=5  # the planted items; every one fails before P13.U13
COMMIT_MSG="chore(phase13): freeze P13.U13 PATH-entries unit (FOLLOWUPS 324)"

die() { echo "freeze-p13-path-entries: $*" >&2; exit 1; }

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
compgen -G "tests/acceptance/phase13/test_u13_*.py" >/dev/null && die "tests/acceptance/phase13/test_u13_*.py already exists"
# No whole-file blob pin on docs/specs/phase-13-debt.md: the P13.U14 freeze amends another section of
# the same file, so the two freezes must be able to run in either order. Each edit below checks its
# own old text occurs exactly once.
! grep -qE 'P13\.U13\b' docs/specs/phase-0.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md \
  || die "docs/specs already mentions P13.U13 (a file this freeze does not write)"
! grep -qE 'P13\.U13\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U13"
! grep -q '^## Phase 13 PATH entries' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 PATH entries section"
[ "$(grep -c '^### P13\.U13 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U13 section"
grep -q '^### P13\.U5 — ' docs/specs/phase-13-debt.md || die "docs/specs/phase-13-debt.md has no P13.U5 section (freeze after the P13 debt freeze)"
# freeze-p13-u4-amendment.sh pins the whole-file blob of docs/specs/phase-13-debt.md, so this freeze
# (which edits the same file) must run after it.
grep -q 'ci_install\.py' docs/specs/phase-13-debt.md \
  || die "docs/specs/phase-13-debt.md does not mention ci_install.py: freeze after freeze-p13-u4-amendment.sh"
[ "$(wc -l < scripts/lib/interpreter_check.py)" -le 150 ] || die "scripts/lib/interpreter_check.py is over 150 lines (the combined cap; 145 for P13.U13 alone)"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file (at 0c8b1f3 and after the U4 amendment).
EDITS = [
    # P13.U13: phase-13-debt P13.U5, the head of contract item 3
    ("docs/specs/phase-13-debt.md", "P13.U13",
     '3. `python3` resolved with `shutil.which("python3")`. Not found: no further',
     '3. `PATH` set and non-empty, and any of its `os.pathsep`-separated entries\n'
     '   empty or relative: source `path_relative` (P13.U13; the session resolves\n'
     '   commands against its own working directory, which lcb cannot know — the same\n'
     '   rule as a relative `PYTHONPATH` entry). Then `python3` resolved with\n'
     '   `shutil.which("python3")`. Not found: no further'),
    # P13.U13: phase-13-debt P13.U5, May touch, the module line cap. The old text is the pre-U17
    # spelling, or the post-U17 one if that freeze ran first (review round 1: the two freezes must
    # compose in either order). The replacement carries both units' raises (U13 ~+6, U17 +3
    # measured; 139+6+3=148), so the combined cap is 150.
    ("docs/specs/phase-13-debt.md", "P13.U13",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 140` lines)",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n"
     "`<= 150` after P13.U13 and P13.U17)"),
    # P13.U13: phase-1 P1.U3 Contract, the interpreter_inside_repo sentence
    ("docs/specs/phase-1.md", "P13.U13",
     "(a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5).",
     "(a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5), and so\n"
     "   does a relative or empty `PATH` entry, wherever it sits (P13.U13)."),
]

# The two cap alternatives are one edit: exactly one of them occurs (pre- or post-U17); the plain
# loop below would abort on the one that does not.
CAP_ALTS = {
    # the pre-U17 spelling, or the combined spelling U17's freeze writes (review round 1: it
    # carries both raises, so the replacement below is the identity for it)
    "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 140` lines)",
    "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n"
    "`<= 150` after P13.U13 and P13.U17)",
}
CAP_NEW = "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n`<= 150` after P13.U13 and P13.U17)"
texts: dict[str, str] = {}
for rel, unit, old, new in EDITS:
    if old in CAP_ALTS:
        continue  # handled below, after the plain edits, as one either-spelling edit
    text = texts.get(rel)
    if text is None:
        text = Path(rel).read_text(encoding="utf-8")
    n = text.count(old)
    if n != 1:
        raise SystemExit(f"{rel} ({unit}): expected the old text exactly once, found {n}: {old!r}")
    text = text.replace(old, new, 1)
    if text.count(new) != 1:
        raise SystemExit(f"{rel} ({unit}): the new text does not occur exactly once after the edit")
    texts[rel] = text
rel = "docs/specs/phase-13-debt.md"
text = texts[rel]
hits = [old for old in CAP_ALTS if text.count(old) == 1]
if len(hits) != 1:
    raise SystemExit(f"{rel} (P13.U13): expected exactly one of the cap spellings, found {len(hits)}")
text = text.replace(hits[0], CAP_NEW, 1)
if text.count(CAP_NEW) != 1:
    raise SystemExit(f"{rel} (P13.U13): the new cap text does not occur exactly once after the edit")
texts[rel] = text
for rel, text in texts.items():
    Path(rel).write_text(text, encoding="utf-8")
print(f"amended {len(EDITS) - 1} sentences plus the either-spelling cap edit in {len(texts)} spec files")
PY

# --- 3. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 4. Append the Phase 13 PATH entries section to docs/PROGRESS.md ------------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 PATH entries (docs/specs/phase-13-path-entries.md)

- [ ] P13.U13 The interpreter check refuses an empty or relative `PATH` entry (FOLLOWUPS 324)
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
# item whose assertion records today's accepted profile; no error, and no control test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U13 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

CONTROLS = ("test_an_all_absolute_path", "test_an_absolute_in_repo_directory_first", "test_an_unset_path",
            "test_a_relative_pythonpath")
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
    if name.startswith(CONTROLS) or not message.startswith("AssertionError: {'ok': True"):
        bad.append(f"unexpected failure: {name}: {message[:200]}")
if red != int(sys.argv[2]):
    bad.append(f"{red} failures, expected {sys.argv[2]}")
if bad:
    raise SystemExit("not red as intended:\n" + "\n".join(bad))
print(f"red as intended: {red} failures, each a profile printed where the contract refuses")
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
  -m "New docs/specs/phase-13-path-entries.md (P13.U13, draft in docs/drafts/phase13-u13/unit-u13.md); amended sentences in docs/specs/phase-13-debt.md (P13.U5: the PATH-entry step and the interpreter_check.py cap) and docs/specs/phase-1.md (P1.U3: the interpreter_inside_repo sentence); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md." \
  -- "$SPEC" "$DRAFT_SPEC" docs/specs/phase-13-debt.md docs/specs/phase-1.md docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-path-entries: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-path-entries,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U13 is the first unchecked line of its own docs/PROGRESS.md section; it may be implemented
     before or after P13.U14 (the two units touch disjoint files).
EOF
