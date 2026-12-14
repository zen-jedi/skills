#!/usr/bin/env bash
# Phase 13 debt freeze (P13.U4-U10 spec + acceptance move) — run by the owner, never by an agent.
#
# What it does, in one commit on the target branch:
#   1. moves the drafted spec `docs/drafts/phase13-debt/phase-13-debt.md` to the new
#      `docs/specs/phase-13-debt.md` (one normative section per unit P13.U4 ... P13.U10);
#   2. applies the "Frozen spec sentences amended" of the seven unit drafts to
#      `docs/specs/phase-0.md`, `phase-1.md`, `phase-2.md`, `phase-3.md` and `phase-11.md`
#      (each old text must occur exactly once in the file at 7962db0);
#   3. moves the seven acceptance files `docs/drafts/phase13-debt/acceptance/test_u{4..10}_*.py`
#      to `tests/acceptance/phase13/` (U11 stays in the drafts: it waits for a live human check);
#   4. appends the section `## Phase 13 debt (docs/specs/phase-13-debt.md)` with seven unticked
#      lines to `docs/PROGRESS.md`;
#   5. runs pre-commit gates (`ruff check scripts tests`, `lcb validate --strict`,
#      `lcb ground --check-links`, `pytest --collect-only` per moved file with its exact count,
#      and the base test set plus every ticked acceptance file, as the Stop hook selects them);
#   6. commits, then moves `spec-frozen` to the new commit and runs `.claude/hooks/stop_check.py`
#      (skipped when `LCB_REHEARSAL=1`).
set -euo pipefail

REPO="${LCB_REPO:-$(git -C "$(dirname "$0")" rev-parse --show-toplevel)}"
cd "$REPO"
PY="${LCB_PY:-$REPO/.venv/bin/python3}"
BRANCH="${LCB_BRANCH:-claude/p13-debt-freeze}"
WORKERS="${LCB_WORKERS:-4}"
REHEARSAL="${LCB_REHEARSAL:-0}"
# The knobs must not reach pytest or the Stop hook: tests/unit/test_debt_w2.py counts every `LCB_*`
# variable that reaches a child (`test_tsc_does_not_get_the_crash_hook_env`) and fails on any.
unset LCB_REPO LCB_PY LCB_BRANCH LCB_WORKERS LCB_REHEARSAL

DRAFT_DIR="docs/drafts/phase13-debt"
DRAFT_SPEC="$DRAFT_DIR/phase-13-debt.md"
SPEC="docs/specs/phase-13-debt.md"
# unit:acceptance-name:expected collected count
UNITS=(
  "4:ci_self_install:26"
  "5:profile_interpreter:10"
  "6:git_env_allowlist:7"
  "7:locked_symlink_target:12"
  "8:local_per_test_locked_coverage:16"
  "9:literal_target_paths:10"
  "10:venv_skip:12"
)
# Blob of every frozen spec file this freeze edits, at 7962db0.
SPEC_BLOBS=(
  "docs/specs/phase-0.md:373f94f28c411cdbf75412efe44211b1264b1235"
  "docs/specs/phase-1.md:7f1f1d81035c26b39f6762245b4312d7a52726c0"
  "docs/specs/phase-2.md:faccfd06c758ee8dfa8a427af0ce267b62c8fa17"
  "docs/specs/phase-3.md:3ede9210e59bd4f27dca0bbbd0ebbce7ccd22222"
  "docs/specs/phase-11.md:89fd4600acaf3e191c400f17d84a10dcf0b105f6"
)
COMMIT_MSG="chore(phase13): freeze P13.U4-U10 debt units (FOLLOWUPS 24, 68, 120, 28, 245, 252, 123)"

die() { echo "freeze-p13-debt: $*" >&2; exit 1; }

check_blob() {
  local got
  got="$(git hash-object "$1")"
  [ "$got" = "$2" ] || die "$1 is $got, expected $2"
}

# --- 0. Preflight ---------------------------------------------------------------------------------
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

[ -f "$DRAFT_SPEC" ] || die "draft spec $DRAFT_SPEC missing"
[ ! -e "$SPEC" ] || die "$SPEC already exists"
DRAFT_ACCS=()
FROZEN_ACCS=()
for entry in "${UNITS[@]}"; do
  IFS=: read -r unit name _count <<<"$entry"
  draft="$DRAFT_DIR/acceptance/test_u${unit}_${name}.py"
  frozen="tests/acceptance/phase13/test_u${unit}_${name}.py"
  [ -f "$draft" ] || die "draft acceptance file $draft missing"
  [ -f "$DRAFT_DIR/unit-u${unit}.md" ] || die "unit draft $DRAFT_DIR/unit-u${unit}.md missing"
  git ls-files --error-unmatch "$draft" "$DRAFT_DIR/unit-u${unit}.md" >/dev/null 2>&1 \
    || die "$draft or its unit draft is not committed"
  compgen -G "tests/acceptance/phase13/test_u${unit}_*.py" >/dev/null \
    && die "tests/acceptance/phase13/test_u${unit}_*.py already exists"
  DRAFT_ACCS+=("$draft")
  FROZEN_ACCS+=("$frozen")
done
git ls-files --error-unmatch "$DRAFT_SPEC" >/dev/null 2>&1 || die "$DRAFT_SPEC is not committed"
for entry in "${SPEC_BLOBS[@]}"; do
  check_blob "${entry%%:*}" "${entry#*:}"
done
! grep -qE 'P13\.U([4-9]|10)\b' docs/specs/*.md || die "docs/specs already mentions P13.U4-U10"
! grep -qE 'P13\.U([4-9]|10)\b' docs/PROGRESS.md || die "docs/PROGRESS.md already mentions P13.U4-U10"
! grep -q '^## Phase 13 debt' docs/PROGRESS.md || die "docs/PROGRESS.md already has the Phase 13 debt section"
for unit in 4 5 6 7 8 9 10; do
  [ "$(grep -c "^### P13\.U${unit} — " "$DRAFT_SPEC")" = 1 ] || die "$DRAFT_SPEC lacks exactly one ### P13.U${unit} section"
done

# --- 1. New spec file -----------------------------------------------------------------------------
git mv "$DRAFT_SPEC" "$SPEC"

# --- 2. Amend frozen spec sentences ---------------------------------------------------------------
"$PY" - <<'PY'
from pathlib import Path

# (file, unit, old, new): `old` must occur exactly once in the file at 7962db0.
EDITS = [
    # P13.U4: P0.U7 Contract, after "Any violation exits 3."
    ("docs/specs/phase-0.md", "P13.U4",
     "Any violation exits 3. The shipped workflow",
     "Any violation exits 3. With `--run-verify`, a `ci_commands` entry that installs packages (pip "
     "`install`/`download`/`wheel`, `uv pip install|sync`, `uv sync`, `uv add`) must be the self-install "
     "`<python> -I -m pip install --no-deps --no-index --no-build-isolation [-e] <dir in the checkout>`; "
     "otherwise no entry runs and each offending entry is reported as `ci_install_not_isolated` (P13.U4). "
     "The shipped workflow"),
    # P13.U4: phase-1 "Deliberately not in phase 1"
    ("docs/specs/phase-1.md", "P13.U4",
     "- **CI install-step code** (B1.2): needs an install that runs no third-party code, or a separate job. Later.",
     "- **CI install-step code** (B1.2): needs an install that runs no third-party code, or a separate job. Later. "
     "The change's own package is installed only by the base policy's isolated self-install entry, which "
     "fetches nothing (P13.U4); its build still runs the change's code."),
    # P13.U5: P1.U3 Contract, after the lcb_inside_repo bullet's text
    ("docs/specs/phase-1.md", "P13.U5",
     "An excluded command pointing at a script the agent can edit would let the agent run arbitrary code "
     "outside the sandbox.",
     "An excluded command pointing at a script the agent can edit would let the agent run arbitrary code "
     "outside the sandbox. Exit 3 with `interpreter_inside_repo` when the `python3` the excluded commands "
     "start can load code from inside the target repository: its path or realpath, "
     "`sys.prefix`/`sys.exec_prefix`, a site-packages or user-site dir, a `.pth` path line, or a "
     "`PYTHONPATH`/`PYTHONHOME` entry (a relative or empty `PYTHONPATH` entry counts as inside) (P13.U5)."),
    # P13.U5: phase-1 "Known limits of phase 1"
    ("docs/specs/phase-1.md", "P13.U5",
     "If `lcb` is installed somewhere the agent can write, the profile is refused.",
     "If `lcb`, or the `python3` that runs it, can load code from inside the repository, the profile is "
     "refused (`lcb_inside_repo`, `interpreter_inside_repo`); a `python3` the agent can write outside the "
     "repository is not detected."),
    # P13.U6: phase-2 "Deliberately not in phase 2", inside the interpreter item's parenthesis
    ("docs/specs/phase-2.md", "P13.U6",
     "`GIT_CONFIG_GLOBAL`/`GIT_CONFIG_COUNT` prefixes not yet tried live;",
     "`GIT_CONFIG_GLOBAL`/`GIT_CONFIG_COUNT` prefixes not yet tried live; "
     "`GIT_CONFIG_COUNT`/`GIT_CONFIG_PARAMETERS` no longer reach lcb's git (P13.U6), "
     "`GIT_CONFIG_GLOBAL` still does by design;"),
    # P13.U5: phase-2 "Interpreter and environment outside the repo", appended
    ("docs/specs/phase-2.md", "P13.U5",
     "each one needs a live check or a pinned interpreter first.",
     "each one needs a live check or a pinned interpreter first. The interpreter half is closed by P13.U5; "
     "the environment variables a session passes at run time remain a live-check item."),
    # P13.U10: phase-2 P2.U3 `verify` walk bullet (first sentence; the rest of the bullet stays)
    ("docs/specs/phase-2.md", "P13.U10",
     "skipping `.git`, `.lcb/` and virtualenvs (`pyvenv.cfg`) the way the sourceless-bytecode check does, "
     "and collects every unstorable path.",
     "skipping `.git`, `.lcb/` and the virtualenvs that the sourceless-bytecode check also skips, and "
     "collects every unstorable path. A virtualenv is a directory that holds a `pyvenv.cfg`, that "
     "`git check-ignore` reports ignored through a pattern not coming from an untracked file in the work "
     "tree, and under which git tracks nothing (P13.U10). Any other directory is walked, `pyvenv.cfg` or "
     "not."),
    # P13.U6: phase-3 "Reconciling with phase 2", run_git list
    ("docs/specs/phase-3.md", "P13.U6",
     "    - `GIT_NO_LAZY_FETCH`.\n",
     "    - `GIT_NO_LAZY_FETCH=1`, forced over the caller's value; and, before all of these, the caller's "
     "`GIT_*` variables are dropped except `git_ops.GIT_ENV_ALLOW` (P13.U6; `GIT_INDEX_FILE` passes only in "
     "`guard --mode pre-commit`).\n"),
    # P13.U6: phase-3 "What lcb reads from git"
    ("docs/specs/phase-3.md", "P13.U6",
     "- `scripts/lcb.py` sets `GIT_NO_REPLACE_OBJECTS=1` for every command, so a replace ref changes neither "
     "a run's checkpoint nor a reviewed snapshot.",
     "- `scripts/lcb.py` sets `GIT_NO_REPLACE_OBJECTS=1` for every command, and `run_git` and `approval.py` "
     "set it on every git process they start, so a replace ref changes neither a run's checkpoint nor a "
     "reviewed snapshot, whoever calls `run_git`."),
    # P13.U7: P0.U7 Contract
    ("docs/specs/phase-0.md", "P13.U7",
     "- `locked_test_modified` for changed files matching base `locked_tests`;",
     "- `locked_test_modified` for changed files matching base `locked_tests`, or reached at the base "
     "through a symlink that matches them (`via` names the link);"),
    # P13.U7: Shared contracts, policy file
    ("docs/specs/phase-0.md", "P13.U7",
     "- `locked_tests`: globs whose content must not change relative to the base commit in CI.",
     "- `locked_tests`: globs whose content must not change relative to the base commit in CI. A locked "
     "symlink's content includes the in-repository files and directories it resolves to at the base."),
    # P13.U8: P0.U9
    ("docs/specs/phase-0.md", "P13.U8",
     "A null `verification_cmd` is the built-in oracle: it requires executed tests covering the tracked "
     "locked test files",
     "A null `verification_cmd` is the built-in oracle: it requires executed tests covering every "
     "statically listed test of the tracked locked test files"),
    # P13.U8: phase-11 P11.U1 paragraph
    ("docs/specs/phase-11.md", "P13.U8",
     "covers every tracked locked test file; otherwise `stale_or_missing_verify_receipt`.",
     "covers every tracked locked test file and its `executed_tests` covers every test CI's static "
     "inventory (`_static_tests` at the locked base) lists in them; otherwise "
     "`stale_or_missing_verify_receipt`."),
    # P13.U8: phase-11 results table, P11.U1 guard/verify row
    ("docs/specs/phase-11.md", "P13.U8",
     "a receipt that ran zero tests or whose new `executed_test_files` misses a tracked locked test file",
     "a receipt that ran zero tests, whose `executed_test_files` misses a tracked locked test file, or "
     "whose `executed_tests` misses a test listed in one"),
    # P13.U9: phase-11 results table, P11.U2 globs row
    ("docs/specs/phase-11.md", "P13.U9",
     "Literal paths match themselves; bracket classes still match one character.",
     "Literal paths match themselves; bracket classes still match one character, except in an "
     "`allowed_paths` entry triage wrote from a file path (listed in `literal_paths`), which matches only "
     "that path."),
    # P13.U9: phase-11 P11.U2 paragraph
    ("docs/specs/phase-11.md", "P13.U9",
     "A `triage --targets` value naming an existing file is literal;",
     "A `triage --targets` value naming an existing file is literal, and stays literal in the scope "
     "(`literal_paths`);"),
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

# --- 3. Move acceptance files ---------------------------------------------------------------------
for i in "${!DRAFT_ACCS[@]}"; do
  git mv "${DRAFT_ACCS[$i]}" "${FROZEN_ACCS[$i]}"
done

# --- 4. Append the Phase 13 debt section to docs/PROGRESS.md --------------------------------------
cat >> docs/PROGRESS.md <<'EOF'

## Phase 13 debt (docs/specs/phase-13-debt.md)

- [ ] P13.U4 One supported way to install the change's own package in CI (FOLLOWUPS 24)
- [ ] P13.U5 `sandbox-profile` refuses an interpreter the agent can edit (FOLLOWUPS 68)
- [ ] P13.U6 lcb's git processes start from an allowlisted `GIT_*` environment (FOLLOWUPS 120)
- [ ] P13.U7 A locked test that is a symlink also locks the file it points to (FOLLOWUPS 28)
- [ ] P13.U8 Local `guard` checks locked-test coverage per test, not per file (FOLLOWUPS 245)
- [ ] P13.U9 A file path triage writes into `allowed_paths` admits that file only (FOLLOWUPS 252)
- [ ] P13.U10 A planted `pyvenv.cfg` no longer hides a path from `verify`'s tree walks (FOLLOWUPS 123)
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
cleanup_tmp() { rm -rf "$TMP_HOME" "$TICKED_LIST"; }
trap cleanup_tmp EXIT

for entry in "${UNITS[@]}"; do
  IFS=: read -r unit name count <<<"$entry"
  frozen="tests/acceptance/phase13/test_u${unit}_${name}.py"
  collected="$(HOME="$TMP_HOME" "$PY" -m pytest -q --collect-only -p no:cacheprovider "$frozen" | tail -n 1)"
  echo "collected $frozen: $collected"
  echo "$collected" | grep -qx "$count tests collected.*" \
    || die "expected $count tests collected in $frozen, got: $collected"
done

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
for f in "${FROZEN_ACCS[@]}"; do
  ! grep -qxF "$f" "$TICKED_LIST" || die "$f is selected as ticked before it was implemented"
done
base=()
for p in tests/*; do
  name="${p##*/}"
  if { [ -d "$p" ] && [ "$name" != acceptance ] && [ "$name" != __pycache__ ]; } || [[ "$name" == test_* ]]; then
    base+=("$p")
  fi
done
echo "pre-commit pytest: ${#base[@]} base paths + ${#acceptance[@]} ticked acceptance files"
HOME="$TMP_HOME" PYTHONDONTWRITEBYTECODE=1 "$PY" -m pytest -q -x -p no:cacheprovider -n "$WORKERS" \
  "${base[@]}" "${acceptance[@]}"

# --- 6. Commit, optional tag & Stop hook ----------------------------------------------------------
git commit -m "$COMMIT_MSG" \
  -m "New docs/specs/phase-13-debt.md (P13.U4-U10, drafts in docs/drafts/phase13-debt/unit-u4..u10.md); amended sentences in docs/specs/phase-0.md, phase-1.md, phase-2.md, phase-3.md, phase-11.md; acceptance files moved to tests/acceptance/phase13/; unticked lines in docs/PROGRESS.md. P13.U11 stays a draft until its live human check." \
  -- "$SPEC" "$DRAFT_SPEC" docs/specs/phase-0.md docs/specs/phase-1.md docs/specs/phase-2.md \
     docs/specs/phase-3.md docs/specs/phase-11.md docs/PROGRESS.md "${DRAFT_ACCS[@]}" "${FROZEN_ACCS[@]}"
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
freeze-p13-debt: done. spec-frozen now points at $(git rev-parse --short HEAD) locally.
Next, by the owner:
  1. git push -u origin $BRANCH
  2. open a PR for $BRANCH into main and merge it;
  3. after the merge, on an up-to-date main: keep the old tag as spec-frozen-before-p13-debt,
     point spec-frozen at the merge commit and push both tags to origin (spec-frozen with -f);
  4. the first unit is the first unchecked line of docs/PROGRESS.md: P13.U4.
EOF
