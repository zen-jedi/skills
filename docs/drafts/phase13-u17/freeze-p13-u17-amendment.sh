#!/usr/bin/env bash
# P13.U17 amendment freeze (the interpreter probe runs without the crash-hook variables; the
# sourceless-bytecode sentence is reworded) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-u17/phase-13-probe-crash-hook-env.md` to the new
#      `docs/specs/phase-13-probe-crash-hook-env.md` (one normative section, P13.U17);
#   2. applies the "Frozen spec sentences amended" of `docs/drafts/phase13-u17/unit-u17.md` to
#      `docs/specs/phase-13-debt.md` (P13.U5's section: the item-4 probe-environment sentence and the
#      module line cap — the cap edit accepts the pre- or post-P13.U13 spelling) and to
#      `docs/specs/phase-7.md` (P7.U4's sourceless-bytecode sentence) — each old text must occur
#      exactly once in the file, and the edits are old-text-occurs-exactly-once replacements (no
#      whole-file blob pin), so this freeze composes with the P13.U13 freeze in either order;
#   3. moves the acceptance file `docs/drafts/phase13-u17/acceptance/test_u17_probe_crash_hook_env.py`
#      to `tests/acceptance/phase13/`;
#   4. appends the section `## Phase 13 probe crash-hook environment
#      (docs/specs/phase-13-probe-crash-hook-env.md)` with one unticked line to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` on the moved file with its exact count, the
#      moved file itself (it must still fail: P13.U17 is not implemented yet, and the one failure must
#      be the planted item whose assertion message names today's inherited variable — never a control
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
BRANCH="${LCB_BRANCH:-claude/p13-u17-amendment-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
FROZEN_BASE="${LCB_FROZEN_BASE:-spec-frozen}"
GATE_SUITE="${LCB_GATE_SUITE:-1}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL LCB_FROZEN_BASE LCB_GATE_SUITE

DRAFT_DIR="docs/drafts/phase13-u17"
DRAFT_SPEC="$DRAFT_DIR/phase-13-probe-crash-hook-env.md"
DRAFT_UNIT="$DRAFT_DIR/unit-u17.md"
DRAFT_ACC="$DRAFT_DIR/acceptance/test_u17_probe_crash_hook_env.py"
SPEC="docs/specs/phase-13-probe-crash-hook-env.md"
FROZEN_ACC="tests/acceptance/phase13/test_u17_probe_crash_hook_env.py"
EXPECTED_COUNT=4
RED_EXPECTED=1  # the one planted item; it fails before P13.U17
COMMIT_MSG="chore(phase13): freeze P13.U17 probe-crash-hook-env amendment unit (FOLLOWUPS 332, 338)"

die() { echo "freeze-p13-u17-amendment: $*" >&2; exit 1; }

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
compgen -G "tests/acceptance/phase13/test_u17_*.py" >/dev/null && die "tests/acceptance/phase13/test_u17_*.py already exists"
# No whole-file blob pin on docs/specs/phase-13-debt.md: the P13.U13 freeze amends another sentence
# of the same section, so the two freezes must be able to run in either order. Each edit below
# checks its own old text occurs exactly once (the cap edit accepts the pre- or post-U13 spelling).
! grep -qE 'P13\.U17\b' docs/specs/phase-0.md docs/specs/phase-1.md docs/specs/phase-10.md docs/specs/phase-11.md docs/specs/phase-12.md docs/specs/phase-13.md docs/specs/phase-2.md docs/specs/phase-3.md docs/specs/phase-4.md docs/specs/phase-5-support.md docs/specs/phase-5.md docs/specs/phase-6.md docs/specs/phase-7.md docs/specs/phase-8.md docs/specs/phase-9.md \
  || die "docs/specs already mentions P13.U17 (a file this freeze does not write)"
! grep -qE 'P13\.U17\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U17"
! grep -q '^## Phase 13 probe crash-hook environment' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 probe crash-hook environment section"
[ "$(grep -c '^### P13\.U17 — ' "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U17 section"
grep -q '^### P13\.U5 — ' docs/specs/phase-13-debt.md || die "docs/specs/phase-13-debt.md has no P13.U5 section (freeze after the P13 debt freeze)"
grep -q '^### P7\.U4\|^### P7' docs/specs/phase-7.md || die "docs/specs/phase-7.md has no P7 section"
# freeze-p13-u4-amendment.sh pins the whole-file blob of docs/specs/phase-13-debt.md, so this freeze
# (which edits the same file) must run after it.
grep -q 'ci_install\.py' docs/specs/phase-13-debt.md \
  || die "docs/specs/phase-13-debt.md does not mention ci_install.py: freeze after freeze-p13-u4-amendment.sh"
[ "$(wc -l < scripts/lib/interpreter_check.py)" -le 150 ] || die "scripts/lib/interpreter_check.py is over 150 lines (the combined cap; 145 for P13.U17 alone)"

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file (at f305711 and after the U4
# amendment; the interpreter_check cap edit accepts the pre- or post-P13.U13 spelling).
EDITS = [
    # P13.U17: phase-13-debt P13.U5, contract item 4, the probe environment
    ("docs/specs/phase-13-debt.md", "P13.U17",
     "4. Otherwise lcb probes it once: `<python3> -S -c <fixed code>`, 10 s timeout,\n"
     "   the caller's environment, working directory `/`. The code imports only `sys`",
     "4. Otherwise lcb probes it once: `<python3> -S -c <fixed code>`, 10 s timeout,\n"
     "   the caller's environment minus `git_ops.CRASH_HOOK_ENV` (P13.U17; the crash-hook\n"
     "   variables are lcb's own test hook and no business of the probed interpreter),\n"
     "   working directory `/`. The code imports only `sys`"),
]
# The interpreter_check line cap: the pre-U13 spelling, or the post-U13 one if that freeze ran first.
# The interpreter_check line cap. The old text is the pre-U13 spelling, or the post-U13 one if
# that freeze ran first — the second alternative copies freeze-p13-path-entries.sh's exact spelling,
# newline included, so U13-then-U17 finds it; the mirror edit in that script lets U17-then-U13 find
# its own. The replacement text carries both units' raises (U13 ~+6, U17 +3 measured; 139+6+3=148),
# so the combined cap is 150, with headroom for a one-line fix.
# The interpreter_check line cap. The old text is the pre-U13 spelling, the post-U13 spelling of
# U13's original script (`<= 145 lines after\nP13.U13)`, newline included), or the combined spelling
# U13's review-round-1 mirror edit writes (`<= 145` after U13, `<= 150` after both) — the last
# already carries this unit's raise, so its replacement is the identity (the apply() check "the new
# text occurs exactly once after the edit" passes because the text is unchanged).
CAP_EDITS = [
    ("docs/specs/phase-13-debt.md", "P13.U17",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 140` lines)",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n"
     "`<= 150` after P13.U13 and P13.U17)"),
    ("docs/specs/phase-13-debt.md", "P13.U17",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after\n"
     "P13.U13)",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n"
     "`<= 150` after P13.U13 and P13.U17)"),
    ("docs/specs/phase-13-debt.md", "P13.U17",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n"
     "`<= 150` after P13.U13 and P13.U17)",
     "new `scripts/lib/interpreter_check.py` (stdlib only; `<= 145` lines after P13.U13,\n"
     "`<= 150` after P13.U13 and P13.U17)"),
]
# P13.U17: phase-7 P7.U4, the sourceless-bytecode sentence (wording only)
PHASE7_EDITS = [
    ("docs/specs/phase-7.md", "P13.U17",
     "- **A path that is not UTF-8 is shown, not printed raw.** `ci_guard._sourceless_bytecode` returns each path as `git_ops._display_path` shows it. So",
     "- **A path that is not UTF-8 is shown, not printed raw.** `ci_guard._sourceless_bytecode` returns each repo-relative path as it is, and both reports (`sourceless_error` for `verify`, `sourceless_violations` for CI) render each path through `git_ops._display_path` (P13.U17, wording only; the outputs are unchanged). So"),
]

def apply(rel, edits, *, exactly_one_of=None):
    text = Path(rel).read_text(encoding="utf-8")
    if exactly_one_of is not None:
        hits = [old for _rel, _unit, old, _new in exactly_one_of if text.count(old) == 1]
        if len(hits) != 1:
            raise SystemExit(f"{rel}: expected exactly one of the cap spellings, found {len(hits)}")
        edits = [e for e in exactly_one_of if e[2] == hits[0]]
    for rel_, unit, old, new in edits:
        n = text.count(old)
        if n != 1:
            raise SystemExit(f"{rel_} ({unit}): expected the old text exactly once, found {n}: {old!r}")
        text = text.replace(old, new, 1)
        if text.count(new) != 1:
            raise SystemExit(f"{rel_} ({unit}): the new text does not occur exactly once after the edit")
    Path(rel).write_text(text, encoding="utf-8")
    print(f"amended {len(edits)} sentences in {rel}")

apply("docs/specs/phase-13-debt.md", EDITS)
apply("docs/specs/phase-13-debt.md", [], exactly_one_of=CAP_EDITS)
apply("docs/specs/phase-7.md", PHASE7_EDITS)
PY

# --- 3. Move the acceptance file ------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 4. Append the Phase 13 probe crash-hook environment section to docs/PROGRESS.md ----------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 probe crash-hook environment (docs/specs/phase-13-probe-crash-hook-env.md)

- [ ] P13.U17 The interpreter probe runs without the crash-hook variables; the sourceless-bytecode sentence is reworded (FOLLOWUPS 332, 338)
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
# item whose assertion names today's inherited crash-hook variable; no error, and no control fails.
set +e
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -p no:cacheprovider "${XDIST[@]}" \
  --junitxml="$RED_XML" "$FROZEN_ACC" >"$RED_LOG" 2>&1
red_rc=$?
set -e
tail -n 1 "$RED_LOG"
[ "$red_rc" = 1 ] || die "$FROZEN_ACC should fail before P13.U17 is implemented (pytest exit $red_rc)"
"$PY" - "$RED_XML" "$RED_EXPECTED" <<'PY'
import sys
import xml.etree.ElementTree as ET

# The controls, excluded by name: a failure in any of them is never "red as intended". The
# every-other-variable test is a control since review round 1: its crash-hook half moved to test 1,
# so it passes before the unit exactly as after.
CONTROLS = (
    "test_every_other_variable_still_reaches_the_probe",
    "test_the_profile_is_printed_as_today",
    "test_interpreter_check_stays_within_its_line_cap",
)
# The one RED failure must show today's exact observable answer, matched on the variable name alone
# so it does not depend on the caller's environment (the assertion message is the test's own
# sentence naming the inherited variable). A fixture failure (a non-JSON stdout, a missing
# stand-in) never matches, so it cannot count as "red as intended".
TODAY = {
    "test_the_probe_child_sees_neither_crash_hook_variable": "LCB_CRASH_AT",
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
print(f"red as intended: {red} failure, a probe child that inherited LCB_CRASH_AT")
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
  -m "New docs/specs/phase-13-probe-crash-hook-env.md (P13.U17, draft in docs/drafts/phase13-u17/unit-u17.md); amended P13.U5's item-4 probe-environment sentence and the interpreter_check line cap in docs/specs/phase-13-debt.md (the probe runs with the caller's environment minus git_ops.CRASH_HOOK_ENV, through without_crash_hook; the cap rises from 140 to 145 for P13.U17 alone, 150 for the combined spelling when P13.U13 lands too) and P7.U4's sourceless-bytecode sentence in docs/specs/phase-7.md (wording only: the function returns raw names and both reports render them with _display_path); acceptance file moved to tests/acceptance/phase13/; one unticked line in docs/PROGRESS.md." \
  -- "$SPEC" "$DRAFT_SPEC" docs/specs/phase-13-debt.md docs/specs/phase-7.md docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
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
freeze-p13-u17-amendment: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-u17,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. P13.U17 is the first unchecked line of its own docs/PROGRESS.md section; it composes with the
     P13.U13 freeze in either order (each amends a different sentence of P13.U5's section).
EOF
