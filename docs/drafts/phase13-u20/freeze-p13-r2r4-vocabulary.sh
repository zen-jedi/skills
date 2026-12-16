#!/usr/bin/env bash
# Phase 13 R2-R4-vocabulary freeze (P13.U20 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u20/phase-13-r2r4-vocabulary.md` to the new
#      `docs/specs/phase-13-r2r4-vocabulary.md` (one normative section, P13.U20);
#   2. applies the "Frozen spec sentences amended" of `docs/drafts/phase13-u20/unit-u20.md` to
#      `docs/specs/phase-13.md` (P13.U3's section) — each old text must occur exactly once in the
#      file at f305711, and the edits are old-text-occurs-exactly-once replacements (no whole-file
#      blob pin), so this freeze and any later amendment of a different section of the same file can
#      run in either order;
#   3. moves the acceptance file `docs/drafts/phase13-u20/acceptance/test_u20_r2r4_vocabulary.py` to
#      `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 R2-R4 conformance vocabulary (docs/specs/phase-13-r2r4-vocabulary.md)`
#      with one unticked line to `docs/PROGRESS.md` (the drafts' own docs/FOLLOWUPS.md line already
#      records the gap; the freeze appends nothing there);
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U20 is not implemented yet, and every failure must be
#      a planted item whose assertion records today's dropped fields or today's unsupported-metric
#      refusal — never a control and never a fixture error), and the base test set plus every ticked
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
BRANCH="${LCB_BRANCH:-claude/p13-r2r4-vocabulary-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u20"
DRAFT_SPEC="$DRAFT_DIR/phase-13-r2r4-vocabulary.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u20.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u20_r2r4_vocabulary.py"
SPEC="docs/specs/phase-13-r2r4-vocabulary.md"
FROZEN_ACC="tests/acceptance/phase13/test_u20_r2r4_vocabulary.py"
EXPECTED_COUNT=12
RED_EXPECTED=9  # the planted items; every one fails before P13.U20
COMMIT_MSG="chore(phase13): freeze P13.U20 R2-R4-vocabulary unit (roadmap R3/R4 vocabulary)"

die() { echo "freeze-p13-r2r4-vocabulary: $*" >&2; exit 1; }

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
compgen -G "tests/acceptance/phase13/test_u20_*.py" >/dev/null && die "tests/acceptance/phase13/test_u20_*.py already exists"
! grep -qE 'P13\.U20\b' docs/specs/phase-0.md docs/specs/phase-1.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-13-debt.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md \
  || die "docs/specs already mentions P13.U20 (a file this freeze does not write)"
! grep -qE 'P13\.U20\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U20"
! grep -q '^## Phase 13 R2-R4 conformance vocabulary' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 R2-R4 conformance vocabulary section"
[ "$(grep -c '^### P13\.U20 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U20 section"
grep -q '^### P13\.U3 — ' docs/specs/phase-13.md || die "docs/specs/phase-13.md has no P13.U3 section (freeze after the Phase 13 freeze)"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file (at f305711).
EDITS = [
    # P13.U20: phase-13 P13.U3, the additive attempt-fields list
    ("docs/specs/phase-13.md", "P13.U20",
     "- **Additive R2–R4 attempt fields (`record`).** Optional `passed` (bool),\n"
     "  `timed_out` (bool; `passed and timed_out` is refused exit `2` `invalid_counts`),\n"
     "  `false_accepts` (int `>= 0`), `duplicate_integrations` (int `>= 0`),\n"
     "  `wall_seconds` (finite number `>= 0`), `tokens` (int `>= 0`), `task_id`\n"
     "  (non-empty str).",
     "- **Additive R2–R4 attempt fields (`record`).** Optional `passed` (bool),\n"
     "  `timed_out` (bool; `passed and timed_out` is refused exit `2` `invalid_counts`),\n"
     "  `false_accepts` (int `>= 0`), `duplicate_integrations` (int `>= 0`),\n"
     "  `wall_seconds` (finite number `>= 0`), `tokens` (int `>= 0`), `task_id`\n"
     "  (non-empty str), `assisted` (bool), `false_stops` (int `>= 0`),\n"
     "  `human_requests` (int `>= 0`), `reviewer_tokens` (int `>= 0`),\n"
     "  `reviewer_wall_seconds` (finite number `>= 0`) (P13.U20; `assisted` never\n"
     "  flips `passed` — the assisted share is scored by `all_repeats_rate`)."),
    # P13.U20: phase-13 P13.U3, the scoring sentence's metric enumeration
    ("docs/specs/phase-13.md", "P13.U20",
     "  `p50_wall_seconds`, `p95_wall_seconds` (exact nearest-rank percentile), and\n"
     "  `tokens_per_pass` (total tokens across all attempts divided by passing count;\n"
     "  zero passes fails closed with `metric_not_measured:tokens_per_pass`).",
     "  `p50_wall_seconds`, `p95_wall_seconds` (exact nearest-rank percentile),\n"
     "  `tokens_per_pass` (total tokens across all attempts divided by passing count;\n"
     "  zero passes fails closed with `metric_not_measured:tokens_per_pass`), and\n"
     "  (P13.U20) `assisted_rate` (assisted attempts over all attempts; attempts\n"
     "  with `assisted: true` leave `pass_rate`), `all_repeats_rate` (the share of\n"
     "  task groups whose every attempt passed unassisted), `false_stops` and\n"
     "  `human_requests` (summed counts) and `reviewer_tokens_per_pass` (summed\n"
     "  reviewer tokens divided by passing count; zero passes fails closed the\n"
     "  same way)."),
    # P13.U20: phase-13 P13.U3, the directional-metrics sentence's default-direction lists
    ("docs/specs/phase-13.md", "P13.U20",
     "  (`\"min\" | \"max\"`; default `\"min\"` for `recall`, `precision`,\n"
     "  `control_quality`, `pass_rate`, `first_attempt_rate`, and `\"max\"` for\n"
     "  `false_accepts`, `duplicate_integrations`, `timeout_rate`,\n"
     "  `p50_wall_seconds`, `p95_wall_seconds`, `tokens_per_pass`).",
     "  (`\"min\" | \"max\"`; default `\"min\"` for `recall`, `precision`,\n"
     "  `control_quality`, `pass_rate`, `first_attempt_rate`, `all_repeats_rate`,\n"
     "  and `\"max\"` for `false_accepts`, `duplicate_integrations`, `timeout_rate`,\n"
     "  `p50_wall_seconds`, `p95_wall_seconds`, `tokens_per_pass`, `assisted_rate`,\n"
     "  `false_stops`, `human_requests`, `reviewer_tokens_per_pass`)."),
    # P13.U20: phase-13 P13.U3, the Wilson-interval sentence's rate-metric list
    ("docs/specs/phase-13.md", "P13.U20",
     "  (`{\"low\", \"high\", \"n\"}`) for defined rate metrics (`recall`, `precision`,\n"
     "  `pass_rate`, `timeout_rate`).",
     "  (`{\"low\", \"high\", \"n\"}`) for defined rate metrics (`recall`, `precision`,\n"
     "  `pass_rate`, `timeout_rate`, `assisted_rate`, `all_repeats_rate`)."),
]

text = Path("docs/specs/phase-13.md").read_text(encoding="utf-8")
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

# --- 4. Append the Phase 13 R2-R4 vocabulary section to docs/PROGRESS.md ---------------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 R2-R4 conformance vocabulary (docs/specs/phase-13-r2r4-vocabulary.md)

- [ ] P13.U20 Assisted attempts, false stops, human requests and reviewer cost as first-class conformance fields and metrics (roadmap R3/R4)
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
# item whose assertion records today's silently-dropped fields or today's unsupported-metric refusal;
# no error, and no control test fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U20 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

# The controls, excluded by name: a failure in any of them is never "red as intended".
CONTROLS = (
    "test_an_old_shape_record_adjudicates_byte_identically",
    "test_an_old_metric_preregistration_keeps_its_digest",
    "test_self_collects_exact_count",
)
# Each RED failure must show today's exact observable answer, matched per test: the whitespace-normalized
# message starts with today's dropped-field, clean-record or unsupported-metric assertion. A fixture
# failure or an error never matches, so it cannot count as "red as intended".
TODAY = {
    "test_record_persists_the_five_new_attempt_fields":
        "AssertionError: assisted assert [None, None] == [False, True]",
    "test_record_rejects_mistyped_new_fields":
        "AssertionError: ({'assisted': 'yes'}, {'ok': True,",
    "test_pass_rate_excludes_assisted_attempts":
        "AssertionError: {'ok': True, 'registration_digest':",
    "test_assisted_rate_reports_the_assisted_share":
        "AssertionError: {'ok': False, 'error':",
    "test_all_repeats_rate_scores_unassisted_groups":
        "AssertionError: {'ok': False, 'error':",
    "test_all_repeats_rate_excludes_assisted_groups":
        "AssertionError: {'ok': False, 'error':",
    "test_all_repeats_rate_fails_closed_on_partial_assisted_data":
        "AssertionError: {'ok': False, 'error':",
    "test_false_stops_and_human_requests_sum_over_the_cell":
        "AssertionError: {'ok': False, 'error':",
    "test_reviewer_tokens_per_pass_uses_the_passing_denominator":
        "AssertionError: {'ok': False, 'error':",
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
print(f"red as intended: {red} failures, each a field today's record drops or a metric today's preregister refuses")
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
  -m "New docs/specs/phase-13-r2r4-vocabulary.md (P13.U20, draft in docs/drafts/phase13-u20/unit-u20.md); amended the additive attempt-fields list and the scoring sentence of ### P13.U3 in docs/specs/phase-13.md (the five new fields and four new metrics this unit adds); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md (the drafts' own docs/FOLLOWUPS.md line already records the gap)." \
  -- "$SPEC" "$DRAFT_SPEC" docs/specs/phase-13.md docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-r2r4-vocabulary: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-r2r4-vocabulary,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U20 is the first unchecked line of its own docs/PROGRESS.md section; P13.U21's false_stops
     reporting (its open question 1) may be decided once this freeze lands.
EOF
