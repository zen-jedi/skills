#!/usr/bin/env bash
# Phase 13 shell-words freeze (P13.U12 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-shellwords/phase-13-shellwords.md` to the new
#      `docs/specs/phase-13-shellwords.md` (one normative section, P13.U12);
#   2. applies the "Frozen spec sentences amended" of `docs/drafts/phase13-shellwords/unit-u12.md` to
#      `docs/specs/phase-0.md` and `docs/specs/phase-12.md` (each old text must occur exactly once in the
#      file at 52fece5);
#   3. moves the acceptance file `docs/drafts/phase13-shellwords/acceptance/test_u12_shell_words.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 shell words (docs/specs/phase-13-shellwords.md)` with one unticked
#      line to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the moved
#      file itself (it must still fail: P13.U12 is not implemented yet, and every failure must be a hook
#      `allow` where the test wants `deny`), and the base test set plus every ticked acceptance file, as the
#      Stop hook selects them);
#   6. commits, then moves `spec-frozen` to the new commit and runs `.claude/hooks/stop_check.py`
#      (skipped when `LCB_REHEARSAL=1`).
#
# Knobs (environment; unset before any child runs): LCB_REPO, LCB_PY, LCB_BRANCH, LCB_WORKERS,
# LCB_REHEARSAL=1 (no tag step, no Stop hook), LCB_FROZEN_BASE (the ref the frozen paths must still equal;
# default spec-frozen — a rehearsal in a clone whose spec-frozen tag is stale passes HEAD), LCB_GATE_SUITE=0
# (rehearsal only: skip the base-suite pytest gate, for agents that must not run the whole suite).
set -euo pipefail

REPO="${LCB_REPO:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}"
cd "$REPO"
PY="${LCB_PY:-$REPO/.venv/bin/python3}"
BRANCH="${LCB_BRANCH:-claude/p13-shellwords-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-shellwords"
DRAFT_SPEC="$DRAFT_DIR/phase-13-shellwords.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u12.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u12_shell_words.py"
SPEC="docs/specs/phase-13-shellwords.md"
FROZEN_ACC="tests/acceptance/phase13/test_u12_shell_words.py"
EXPECTED_COUNT=161
RED_EXPECTED=74  # the planted attack items; every one fails before P13.U12
# Blob of every frozen spec file this freeze edits, at 52fece5.
SPEC_BLOBS=(
  "docs/specs/phase-0.md:c295297482f5f24e9569adc3e23293a590b220e9"
  "docs/specs/phase-12.md:c2016a4eeafcb3e367681eae296778704e4e0021"
)
COMMIT_MSG="chore(phase13): freeze P13.U12 shell-word parser unit (FOLLOWUPS 39, 40, 54, 55)"

die() { echo "freeze-p13-shellwords: $*" >&2; exit 1; }

check_blob() {
  local got
  got="$(git hash-object "$1")"
  [ "$got" = "$2" ] || die "$1 is $got, expected $2"
}

# --- 0. Preflight ---------------------------------------------------------------------------------
[ ! -f docs/specs/phase-13-shell-tokenizer.md ] || die "U25 supersedes the U12 source pins. Rebase this draft's behavioral checks before freezing it."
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
compgen -G "tests/acceptance/phase13/test_u12_*.py" >/dev/null && die "tests/acceptance/phase13/test_u12_*.py already exists"
for entry in "${SPEC_BLOBS[@]}"; do
  check_blob "${entry%%:*}" "${entry#*:}"
done
! grep -qE 'P13\.U12\b' docs/specs/*.md || die "docs/specs already mentions P13.U12"
! grep -qE 'P13\.U12\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U12"
! grep -q '^## Phase 13 shell words' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 shell words section"
[ "$(grep -c '^### P13\.U12 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U12 section"
[ "$(wc -l < scripts/lib/guard.py)" -le 2433 ] || die "scripts/lib/guard.py is over its 2433-line cap"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file at 52fece5.
EDITS = [
    # P13.U12: phase-0 "Known limits of phase 0", the heuristic shell-write bullet
    ("docs/specs/phase-0.md", "P13.U12",
     "- Shell-write detection in hooks stays heuristic; a determined script can still write files. CI catches "
     "the result.",
     "- Shell-write detection in hooks stays heuristic; a determined script can still write files. CI catches "
     "the result. Redirect targets, brace ranges and `time -o` are also read as shell words, and under a scope "
     "or a policy a write position the guard cannot evaluate statically is refused (P13.U12)."),
    # P13.U12: phase-12 crosswalk, row F4, acceptance cell
    ("docs/specs/phase-12.md", "P13.U12",
     "`tests/unit/test_shell_guard_bounds.py`, `tests/acceptance/phase12/test_u5_trusted_guard_decisions.py`. "
     "Delivered:",
     "`tests/unit/test_shell_guard_bounds.py`, `tests/acceptance/phase12/test_u5_trusted_guard_decisions.py`, "
     "`tests/acceptance/phase13/test_u12_shell_words.py` (P13.U12: redirect targets, brace ranges, `time -o` and "
     "stop-lane archive commands read as shell words, deny-only, after the checks below). Delivered:"),
]

texts: dict[str, str] = {}
for rel, unit, old, new in EDITS:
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
for rel, text in texts.items():
    Path(rel).write_text(text, encoding="utf-8")
print(f"amended {len(EDITS)} sentences in {len(texts)} spec files")
PY

# --- 3. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 4. Append the Phase 13 shell words section to docs/PROGRESS.md -------------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 shell words (docs/specs/phase-13-shellwords.md)

- [ ] P13.U12 Shell-word parser: quoted redirect targets, brace ranges, `time -o`, stop-lane extraction (FOLLOWUPS 39, 40, 54, 55)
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
# attack whose assertion records the hook's "allow"; no error, and no control or structural test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U12 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

CONTROLS = ("test_ordinary_commands_stay_allowed", "test_main_denials_stay_denied", "test_main_shell_guard",
            "test_check_run_command")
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
    if name.startswith(CONTROLS) or not message.startswith("AssertionError: hook said allow"):
        bad.append(f"unexpected failure: {name}: {message[:200]}")
if red != int(sys.argv[2]):
    bad.append(f"{red} failures, expected {sys.argv[2]}")
if bad:
    raise SystemExit("not red as intended:\n" + "\n".join(bad))
print(f"red as intended: {red} failures, each a hook allow where the contract denies")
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
  -m "New docs/specs/phase-13-shellwords.md (P13.U12, draft in docs/drafts/phase13-shellwords/unit-u12.md); amended sentences in docs/specs/phase-0.md (Known limits) and docs/specs/phase-12.md (crosswalk F4); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md." \
  -- "$SPEC" "$DRAFT_SPEC" docs/specs/phase-0.md docs/specs/phase-12.md docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-shellwords: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-shellwords,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U12 is the unit after the Phase 13 debt units: it is the first unchecked line of
     docs/PROGRESS.md once P13.U4-U10 are ticked.
EOF
