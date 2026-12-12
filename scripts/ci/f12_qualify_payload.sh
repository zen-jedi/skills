#!/bin/sh
# Unprivileged-only qualification payload, executed as f12test inside the guest root after the
# bootstrap pivot_root'd into it, unmounted the old runner root, closed the inherited
# descriptors and started the private loopback-only network namespace. Runs with:
#   SRC_DIR RECEIPTS PY in the environment, only this script as $1 (no interpolation of any
#   subject-controlled text into a root-run shell: the bootstrap only ever runs this fixed file).
set -eu

echo "guest identity $(id -u):$(id -g)"
[ "$(id -u)" -ne 0 ] || { echo "payload must run unprivileged" >&2; exit 9; }
cd "$SRC_DIR"

# The product namespace preflight, as the same unprivileged tester uid the qualification runs
# as: the native findings probe over a fresh EMPTY snapshot directory (not /etc). On failure the
# actual bwrap stderr is kept in the receipts so a deployment refusal is diagnosable.
mkdir -p "$RECEIPTS"
preflight_rc=0
"$PY" - "$SRC_DIR" > "$RECEIPTS/preflight.log" 2>&1 <<'PYEOF' || preflight_rc=$?
import json, subprocess, sys, tempfile
from pathlib import Path

source = Path(sys.argv[1])
sys.path.insert(0, str(Path(sys.argv[1]).resolve() / "scripts"))
from lib import findings  # the tracked scripts/lib package, as the repo itself imports it

with tempfile.TemporaryDirectory() as fresh:  # a fresh EMPTY snapshot dir, never /etc
    command = findings._bwrap_command(fresh)
    if command is None:
        print(json.dumps({"step": "namespace-preflight", "ok": False, "error": "bwrap_missing"}))
        sys.exit(1)
    try:
        probe = subprocess.run([*command, "--", "true"], stdin=subprocess.DEVNULL,
                               capture_output=True, text=True, timeout=60,
                               env=dict(findings._ENV))
    except (OSError, subprocess.SubprocessError) as exc:
        print(json.dumps({"step": "namespace-preflight", "ok": False, "error": repr(exc)}))
        sys.exit(1)
ok = probe.returncode == 0
print(json.dumps({"step": "namespace-preflight", "ok": ok, "rc": probe.returncode,
                   "stderr": (probe.stderr or "")[-4000:]}))
sys.exit(0 if ok else 1)
PYEOF
cat "$RECEIPTS/preflight.log"
[ "$preflight_rc" -eq 0 ] || exit 9
"$PY" scripts/ci/f12_browser_gh.py
mkdir -p "$RECEIPTS"
"$PY" -m pytest -v -p no:cacheprovider -o junit_family=xunit1 --junit-prefix= \
  --rootdir="$SRC_DIR" --junitxml="$RECEIPTS/junit.xml" \
  "tests/unit/test_service_profiles.py::test_browser_driver_render_runs_where_a_qualified_engine_is_pinned" \
  2>&1 | tee "$RECEIPTS/pytest-node.log"
"$PY" scripts/ci/f12_browser_node.py "$RECEIPTS/junit.xml"
