#!/usr/bin/env bash
# Phase 13 U3 freeze (P13.U3 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. inserts the normative `### P13.U3 — scoped R1–R4 conformance gates` section into
#      `docs/specs/phase-13.md` right before `## Explicitly not delivered by the first release`;
#   2. moves `docs/drafts/phase13/acceptance/test_u3_scoped_gates.py` to
#      `tests/acceptance/phase13/test_u3_scoped_gates.py`;
#   3. appends `- [ ] P13.U3 F11 directional scoped R1-R4 conformance gates and small-sample uncertainty`
#      to `docs/PROGRESS.md` under `## Phase 13`;
#   4. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, and `pytest --collect-only` on the moved acceptance file);
#   5. commits, then moves `spec-frozen` to the new commit and runs `.claude/hooks/stop_check.py`
#      (skipped when `LCB_REHEARSAL=1`).
set -euo pipefail

REPO="${LCB_REPO:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}"
cd "$REPO"
PY="${LCB_PY:-$REPO/.venv/bin/python3}"
BRANCH="${LCB_BRANCH:-agy/p13-u3-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
DRAFT_ACC="docs/drafts/phase13/acceptance/test_u3_scoped_gates.py"
FROZEN_ACC="tests/acceptance/phase13/test_u3_scoped_gates.py"
EXPECTED_SPEC_BLOB="f3761c670e0960e95d6c9598a557426bce2416b8"

die() { echo "freeze-p13-u3: $*" >&2; exit 1; }

check_blob() {
  local got
  got="$(git hash-object "$1")"
  [ "$got" = "$2" ] || die "$1 is $got, expected $2"
}

[ -x "$PY" ] || die "interpreter $PY not found (set LCB_PY or create .venv)"
"$PY" -c 'import sys; assert sys.version_info >= (3, 11)' || die "$PY is older than 3.11"
"$PY" -c 'import pytest, yaml, jsonschema' || die "$PY lacks dev deps (pip install -r requirements-dev.txt)"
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

[ "$(git symbolic-ref --short HEAD)" = "$BRANCH" ] || die "not on branch $BRANCH"
[ -z "$(git status --porcelain --untracked-files=normal -- . ':!.venv')" ] || die "working tree is not clean"
git rev-parse -q --verify refs/tags/spec-frozen >/dev/null || die "tag spec-frozen is missing"
[ -z "$(git diff --name-only spec-frozen -- tests/acceptance docs/specs .claude CLAUDE.md)" ] \
  || die "frozen paths already differ from spec-frozen"
[ -f "$DRAFT_ACC" ] || die "draft acceptance file $DRAFT_ACC missing"
[ ! -e "$FROZEN_ACC" ] || die "$FROZEN_ACC already exists"
check_blob docs/specs/phase-13.md "$EXPECTED_SPEC_BLOB"
! grep -q "### P13.U3" docs/specs/phase-13.md || die "docs/specs/phase-13.md already has P13.U3"
! grep -q "P13.U3" docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U3"

# --- 1. Insert P13.U3 into docs/specs/phase-13.md -------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

spec_path = Path("docs/specs/phase-13.md")
text = spec_path.read_text(encoding="utf-8")
marker = "## Explicitly not delivered by the first release"
if marker not in text:
    raise SystemExit(f"marker {marker!r} not found in {spec_path}")

section = """### P13.U3 — scoped R1–R4 conformance gates

**Contract.** Extends `conformance preregister`, `conformance record` and
`conformance adjudicate` additively (`schema_version` stays `"1.0"`) so F11
adjudicates directional R1–R4 scoped gates cleanly with zero observer-pin churn
and zero changes to legacy `registration_digest` values or `gates` payloads:

- **Directional metrics.** `metrics.<name>` accepts optional `direction`
  (`"min" | "max"`; default `"min"` for `recall`, `precision`,
  `control_quality`, `pass_rate`, `first_attempt_rate`, and `"max"` for
  `false_accepts`, `duplicate_integrations`, `timeout_rate`,
  `p50_wall_seconds`, `p95_wall_seconds`, `tokens_per_pass`). Omit
  `"direction"` from the canonical digest when omitted by caller; include it
  when explicitly given. Rate thresholds stay in `[0, 1]`; count/latency/token
  thresholds allow any finite number `>= 0`. `"min"` passes on `>= threshold`,
  `"max"` passes on `<= threshold`. Legacy omitted-min gates keep exact
  `{"value", "threshold", "met"}` shape; max or explicit-direction gates include
  `"direction"`.
- **Additive R2–R4 attempt fields (`record`).** Optional `passed` (bool),
  `timed_out` (bool; `passed and timed_out` is refused exit `2` `invalid_counts`),
  `false_accepts` (int `>= 0`), `duplicate_integrations` (int `>= 0`),
  `wall_seconds` (finite number `>= 0`), `tokens` (int `>= 0`), `task_id`
  (non-empty str).
- **R2–R4 scoring & uncertainty (`adjudicate`).** `SUPPORTED_METRICS` includes
  `pass_rate`, `first_attempt_rate` (earliest `attempt` per `task_id` or
  globally), `false_accepts`, `duplicate_integrations`, `timeout_rate`,
  `p50_wall_seconds`, `p95_wall_seconds` (exact nearest-rank percentile), and
  `tokens_per_pass` (total tokens across all attempts divided by passing count;
  zero passes fails closed with `metric_not_measured:tokens_per_pass`). Any
  omitted attempt field on a preregistered R2–R4 metric reports
  `metric_not_measured:<name>` without shrinking the denominator. Build-only
  cells (`seeded == 0` without `recall` preregistered) adjudicate without
  `zero_denominator` (while `recall` on `seeded == 0` keeps `zero_denominator`).
  Measured cells include `uncertainty` with exact 95% Wilson intervals
  (`{"low", "high", "n"}`) for defined rate metrics (`recall`, `precision`,
  `pass_rate`, `timeout_rate`). See `docs/drafts/phase13/unit-u3.md` for full
  boundary details.

**May touch.** `scripts/lib/conformance.py`, `schemas/adjudication.schema.json`,
`schemas/conformance_record.schema.json`, `tests/unit/test_conformance.py`,
`README.md`, `docs/PROGRESS.md`. Never touch `scripts/lcb.py`,
`scripts/lib/project_cli.py`, any `checker_paths` file, `scripts/lib/README.md`,
or `SUPPORT.md`.

**Acceptance.** `tests/acceptance/phase13/test_u3_scoped_gates.py` (14
behavioral CLI subprocess cases; no network, no model calls).

"""

spec_path.write_text(text.replace(marker, section + marker, 1), encoding="utf-8")
PY

# --- 2. Move acceptance file ----------------------------------------------------------------------
git mv "$DRAFT_ACC" "$FROZEN_ACC"

# --- 3. Append unticked P13.U3 row to docs/PROGRESS.md --------------------------------------------
cat >> docs/PROGRESS.md <<'EOF'
- [ ] P13.U3 F11 directional scoped R1-R4 conformance gates and small-sample uncertainty
EOF

# --- 4. Pre-commit gates --------------------------------------------------------------------------
export PATH="$(dirname "$PY"):$PATH"
"$RUFF" check scripts tests
"$PY" scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions >/dev/null
"$PY" scripts/lcb.py --repo . ground --check-links \
  --docs README.md SUPPORT.md "adapters/**/README.md" "scripts/**/README.md" \
  "skills/**/SKILL.md" "tests/**/README.md" "docs/*.md" >/dev/null

ENV_CLEAN=(env -u 'BASH_FUNC_ml%%' -u 'BASH_FUNC_module%%' -u 'BASH_FUNC__module_raw%%')
PYTEST_XDIST=()
if "$PY" -c 'import xdist' 2>/dev/null; then
  PYTEST_XDIST=(-n "$WORKERS")
fi

TMP_HOME="$(mktemp -d)"
cleanup_home() { rm -rf "$TMP_HOME"; }
trap cleanup_home EXIT

collected="$(HOME="$TMP_HOME" "${ENV_CLEAN[@]}" "$PY" -m pytest -q --collect-only -p no:cacheprovider "$FROZEN_ACC" | tail -n 1)"
echo "collected $FROZEN_ACC: $collected"
echo "$collected" | grep -q "14 tests collected" || die "expected 14 tests collected in $FROZEN_ACC, got: $collected"

# Also confirm existing non-acceptance + already-ticked tests stay green before committing
if [ "$REHEARSAL" = "1" ]; then
  # Sandbox rehearsals may run behind an HTTP proxy that intercepts localhost test servers
  # (test_service_profiles.py); verify conformance + Phase 12/13 suites here, while full
  # `${base[@]}` + Stop hook run unconditionally when LCB_REHEARSAL=0.
  HOME="$TMP_HOME" "${ENV_CLEAN[@]}" "$PY" -m pytest -q -x -p no:cacheprovider "${PYTEST_XDIST[@]}" \
    tests/unit/test_conformance.py tests/acceptance/phase12 tests/acceptance/phase13/test_u1_preregister_and_adjudicate.py
else
  base=()
  for p in tests/*; do
    name="${p##*/}"
    if { [ -d "$p" ] && [ "$name" != acceptance ] && [ "$name" != __pycache__ ]; } || [[ "$name" == test_* ]]; then
      base+=("$p")
    fi
  done
  HOME="$TMP_HOME" "${ENV_CLEAN[@]}" "$PY" -m pytest -q -x -p no:cacheprovider "${PYTEST_XDIST[@]}" \
    "${base[@]}" tests/acceptance/phase12 tests/acceptance/phase13/test_u1_preregister_and_adjudicate.py
fi

# --- 5. Commit, optional tag & Stop hook ----------------------------------------------------------
git commit -m "chore(phase13): freeze P13.U3 scoped R1-R4 conformance gates" \
  -- docs/specs/phase-13.md docs/PROGRESS.md "$DRAFT_ACC" "$FROZEN_ACC"
echo "freeze commit: $(git rev-parse HEAD)"

if [ "$REHEARSAL" = "1" ]; then
  echo "rehearsal: spec-frozen not moved, Stop hook not run"
  exit 0
fi

git tag -f spec-frozen HEAD
printf '{}' | CLAUDE_PROJECT_DIR="$REPO" HOME="$TMP_HOME" "${ENV_CLEAN[@]}" "$PY" .claude/hooks/stop_check.py
echo "freeze-p13-u3: done; merge PR and move spec-frozen cleanly"
