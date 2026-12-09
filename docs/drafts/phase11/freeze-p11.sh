#!/usr/bin/env bash
# Phase 11 freeze (P11.U0 + spec/acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the current work branch:
#   1. applies the five P11.U0 replacements staged in docs/drafts/phase11/replacements/
#      (Stop hook venv interpreter, alignment observer pins in project_cli.py and both frozen
#      Owner.pin helpers, release-matrix unverified_extra separation);
#   2. moves docs/drafts/phase-11.md -> docs/specs/phase-11.md and
#      docs/drafts/acceptance/phase11/ -> tests/acceptance/phase11/;
#   3. appends the unticked Phase 11 lines to docs/PROGRESS.md and one P11.U0 line to docs/FOLLOWUPS.md;
#   4. runs the gates the Stop hook runs (ruff, validate --strict, pytest on everything the hook selects
#      plus phase9/phase10 acceptance) BEFORE committing;
#   5. commits, then moves the local `spec-frozen` tag to the new commit (skipped when LCB_REHEARSAL=1)
#      and runs the real Stop hook.
#
# Environment:
#   LCB_REPO       repository root (default: the directory two levels above this script's repo root)
#   LCB_PY         interpreter for every check (default: $LCB_REPO/.venv/bin/python3)
#   LCB_BRANCH     branch the freeze must be committed on (default: claude/p11-draft)
#   LCB_REHEARSAL  1 = do everything except the tag move and the final Stop hook run
#   LCB_WORKERS    pytest -n value for the pre-commit check (default: 8)
#
# Rehearse first in a clone:
#   git clone -q <repo> /tmp/p11f && cd /tmp/p11f && git switch claude/p11-draft \
#     && LCB_REHEARSAL=1 LCB_REPO=$PWD LCB_PY=<repo>/.venv/bin/python3 bash docs/drafts/phase11/freeze-p11.sh
# Point LCB_PY at the real venv; do not symlink .venv into a clone under /tmp: host verification mounts a
# private tmpfs at /tmp (scripts/lib/host_verify.py), so an interpreter stored there is invisible to it and
# tests/acceptance/phase3/test_u4_findings.py fails with host_verification_failed.
set -euo pipefail

REPO="${LCB_REPO:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}"
cd "$REPO"
PY="${LCB_PY:-$REPO/.venv/bin/python3}"
BRANCH="${LCB_BRANCH:-claude/p11-draft}"
WORKERS="${LCB_WORKERS:-8}"
REHEARSAL="${LCB_REHEARSAL:-0}"
STAGE=docs/drafts/phase11/replacements

die() { echo "freeze-p11: $*" >&2; exit 1; }

TARGETS=(
  ".claude/hooks/stop_check.py:$STAGE/claude-hooks/stop_check.py"
  "scripts/lib/project_cli.py:$STAGE/scripts-lib/project_cli.py"
  "tests/acceptance/phase9/p9_helpers.py:$STAGE/phase9/p9_helpers.py"
  "tests/acceptance/phase10/test_u3_p9_hardening.py:$STAGE/phase10/test_u3_p9_hardening.py"
  "tests/scenarios/release_matrix/review_cells.py:$STAGE/release_matrix/review_cells.py"
)

if [ "${1:-}" = "--print-pins" ]; then
  echo "pin_checks() {"
  for pair in "${TARGETS[@]}"; do
    dst="${pair%%:*}"; src="${pair#*:}"
    echo "  check_blob $dst $(git hash-object "$dst")"
    echo "  check_blob $src $(git hash-object "$src")"
  done
  echo "}"
  exit 0
fi

# --- guard checks ---------------------------------------------------------------------------------
[ -x "$PY" ] || die "interpreter $PY not found (set LCB_PY or create .venv)"
"$PY" -c 'import sys; assert sys.version_info >= (3, 11)' || die "$PY is older than 3.11"
"$PY" -c 'import pytest, yaml, jsonschema, xdist' || die "$PY lacks dev deps (pip install -r requirements-dev.txt)"
command -v ruff >/dev/null || [ -x "$REPO/.venv/bin/ruff" ] || die "ruff not found"
RUFF="$(command -v ruff || echo "$REPO/.venv/bin/ruff")"
[ "$(git symbolic-ref --short HEAD)" = "$BRANCH" ] || die "not on $BRANCH"
[ -z "$(git status --porcelain --untracked-files=normal -- . ':!.venv')" ] || die "working tree is not clean"
git rev-parse -q --verify refs/tags/spec-frozen >/dev/null || die "tag spec-frozen is missing"
[ -z "$(git diff --name-only spec-frozen -- tests/acceptance docs/specs .claude CLAUDE.md)" ] \
  || die "frozen paths already differ from spec-frozen"
[ -f docs/drafts/phase-11.md ] && [ -d docs/drafts/acceptance/phase11 ] || die "phase 11 drafts missing"
[ ! -e docs/specs/phase-11.md ] && [ ! -e tests/acceptance/phase11 ] || die "phase 11 already frozen"

# Targets must still be the 6fa79f7 blobs, and the staged replacements must be the reviewed ones.
check_blob() { # <path> <expected blob sha1>
  local got
  got="$(git hash-object "$1")"
  [ "$got" = "$2" ] || die "$1 is $got, expected $2"
}
# BEGIN GENERATED BLOB PINS (regenerate with: bash docs/drafts/phase11/freeze-p11.sh --print-pins)
pin_checks() {
  check_blob .claude/hooks/stop_check.py 0cae21bb8a8caebb36eb21d34d603007fdee289c
  check_blob docs/drafts/phase11/replacements/claude-hooks/stop_check.py 4a1cef91fba5ca58ed10354a1ecf4eb98fa5d6c1
  check_blob scripts/lib/project_cli.py dc124139c6b30e5d1ed8dfdac978fa9a10a3bf17
  check_blob docs/drafts/phase11/replacements/scripts-lib/project_cli.py 2f92b72384121ee2246feaa2a90778844751b0a3
  check_blob tests/acceptance/phase9/p9_helpers.py 0af724704c098f766e1e39cb80ac76069bade75b
  check_blob docs/drafts/phase11/replacements/phase9/p9_helpers.py 5a4b2211a0ee5f6ca68c0214f867c4f592ae1b07
  check_blob tests/acceptance/phase10/test_u3_p9_hardening.py 63dd54e35a52b64c8d3ba90c579695a3c95f7122
  check_blob docs/drafts/phase11/replacements/phase10/test_u3_p9_hardening.py 3530925438ef83a7d596adfe8a28d56462cf9c27
  check_blob tests/scenarios/release_matrix/review_cells.py df0471247d2e5904c936e61ec2e2b4c0cfa9771d
  check_blob docs/drafts/phase11/replacements/release_matrix/review_cells.py 02db8cf56bf90d895c6d1229235be5dd8240fb10
}
# END GENERATED BLOB PINS

pin_checks

# --- 1. P11.U0 replacements -----------------------------------------------------------------------
for pair in "${TARGETS[@]}"; do
  dst="${pair%%:*}"; src="${pair#*:}"
  cp "$src" "$dst"
done

# --- 2. move spec and acceptance ------------------------------------------------------------------
git mv docs/drafts/phase-11.md docs/specs/phase-11.md
git mv docs/drafts/acceptance/phase11 tests/acceptance/phase11

# --- 3. PROGRESS and FOLLOWUPS ----------------------------------------------------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 11 (docs/specs/phase-11.md)

- [ ] P11.U1 Active-scope invariant, CI conftest partial-skip closure, and `compute_tree_hash` for tracked-then-ignored `.lcb/`
- [ ] P11.U2 Literal `[id]` globs, polyglot `is_test_path`, single-package fan-in with `door_kind`, and `ground` link and re-export gaps
- [ ] P11.U3 Brownfield test-strength proof (`lcb.py prove-test`)
- [ ] P11.U4 First-class Antigravity, Claude and headless OpenCode 2.4 conformance and an honest `pack.py`
- [ ] P11.U5 Seven orthogonal canonical skills and an honest `run_eval.py`
- [ ] P11.U6 Multi-driver worktree coordinator, stall detector, `max_open_waves`, and per-wave `readonly_paths`
- [ ] P11.U7 Clean-room `http-sqlite-v1` and `queue-worker-v1` profiles
EOF
cat >> docs/FOLLOWUPS.md <<'EOF'
- 2026-12-09 Phase 11 freeze (P11.U0, owner): the Stop hook runs lcb.py, the xdist probe and pytest with `.venv/bin/python` when present (closes the 2026-12-09 PEP 668 Stop hook line); `alignment.py` and `schemas/alignment_review.schema.json` join `project_cli.checker_paths` (14 keys for `check`, 15 for `init`/`accept`) together with both frozen `Owner.pin` helpers (closes the P10.U5 review pin line); the release-matrix harness records `unverified_extra` apart from scored `findings` (closes the P10.U7 matrix line). The worker cap, the `CLAUDE_PROJECT_DIR` cleanup and the 3.11 help-wrap fix were already in `6fa79f7`.
EOF

# --- 4. gates before committing -------------------------------------------------------------------
export PATH="$(dirname "$PY"):$PATH"
"$RUFF" check scripts tests
"$PY" scripts/lcb.py --repo . validate --strict --require-skills --builtin-collisions >/dev/null
TMP_HOME="$(mktemp -d)"
TMPDIR_SHORT="$(mktemp -d /tmp/p11f.XXXX)"
base=()
for p in tests/*; do
  name="${p##*/}"
  if { [ -d "$p" ] && [ "$name" != acceptance ] && [ "$name" != __pycache__ ]; } || [[ "$name" == test_* ]]; then
    base+=("$p")
  fi
done
# Every phase 0-10 acceptance file is ticked, so the hook runs all of them; phase 11 files are not ticked yet.
HOME="$TMP_HOME" TMPDIR="$TMPDIR_SHORT" "$PY" -m pytest -q -x -p no:cacheprovider -n "$WORKERS" \
  "${base[@]}" $(ls -d tests/acceptance/phase{0,1,2,3,4,5,6,7,8,9,10})
# Phase 11 acceptance must collect on this interpreter (it fails until each unit lands; that is expected).
HOME="$TMP_HOME" "$PY" -m pytest -q --collect-only -p no:cacheprovider tests/acceptance/phase11 | tail -1

# --- 5. commit, tag, hook -------------------------------------------------------------------------
git add -A -- .claude/hooks/stop_check.py scripts/lib/project_cli.py tests docs
git commit -q -m "chore(phase11): freeze Phase 11 spec and acceptance with P11.U0

Applies the staged P11.U0 replacements (Stop hook venv interpreter, alignment observer pins in
project_cli.checker_paths and both frozen Owner.pin helpers, release-matrix unverified_extra),
moves docs/drafts/phase-11.md and docs/drafts/acceptance/phase11 to their frozen homes, and adds
the unticked Phase 11 lines to docs/PROGRESS.md."
echo "freeze commit: $(git rev-parse HEAD)"
for pair in "${TARGETS[@]}"; do
  dst="${pair%%:*}"
  echo "  $dst $(git rev-parse "HEAD:$dst")"
done

if [ "$REHEARSAL" = "1" ]; then
  echo "rehearsal: spec-frozen not moved, Stop hook not run"
  exit 0
fi
git tag -f spec-frozen HEAD
printf '{}' | CLAUDE_PROJECT_DIR="$REPO" HOME="$TMP_HOME" TMPDIR="$TMPDIR_SHORT" python3 .claude/hooks/stop_check.py
echo "freeze-p11: done; push the branch, open the PR, and move spec-frozen on origin after the merge"
