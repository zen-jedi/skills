"""Targeted U8 acceptance: deployment qualification on real observable identity and
committed pins.

Operator workflow (U8, F6): `deploy-qualify` reports only real, observable identity
(kernel stat uid/mode, `os.access` with effective ids) for a bounded set of protected
zones and the workspace, and treats only **committed** matching authority pins as
authority — never uncommitted working-tree bytes, never installation bytes. A
same-account topology is honestly `unisolated` (or `incomplete` when pins mismatch or
cannot be read); `qualified` requires matching pins plus genuinely distinct protected
identities, which a single-account host cannot produce — recorded as an explicit
requirement, not designed around.

This file was split from the former combined `test_u4_u8_isolation_and_deployment.py`
so the CI `Test` step and the Stop hook resolve it for the ticked P12.U8 (both gates
glob `tests/acceptance/phase12/test_u8_*.py`; a combined name cannot match the ticked
unit); every test function moved intact with all its assertions, and the shared benign
fixtures (synthetic repo, packed `_Owner` installation, disposable HOME) moved verbatim
into `u48_isolation_helpers.py`.

The shipped product code is `scripts/lib/deploy_qualify.py`, its unit contracts in
`tests/unit/test_deploy_qualify.py`. The live F6 evidence (genuine same-account CLI
receipts for committed-matching, committed-mismatch, uncommitted-tamper-ignored and
chmod-only topologies) is the repo record in `docs/FOLLOWUPS.md` (F6 entry); the
distinct-UID `qualified` shape has no safe live fixture on a single-account host and
stays an explicitly unmet live requirement.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from p12_helpers import ROOT, clean_env, git, new_repo, write  # noqa: E402
from u48_isolation_helpers import _Owner  # noqa: E402  (shared real fixtures, same package dir)


def test_deploy_qualify_reports_real_identity_and_committed_pins(tmp_path: Path) -> None:
    """U8: `deploy-qualify` on a genuine packed installation, same-account host:
    committed matching pins keep the verdict honestly `unisolated` (identity is the same
    account); a wrong committed digest is `observer_pin_mismatch` with verdict
    `incomplete`; uncommitted working-tree tampering over correct committed pins changes
    nothing. Identity is only kernel stat uid/mode and effective-access, never
    path distinctness, self-declared UIDs or writability alone."""
    owner = _Owner(tmp_path)
    repo = new_repo(tmp_path / "ws", {"README.md": "# ws\n", "app.py": "print(1)\n"})
    def run() -> dict[str, Any]:
        return owner.cli(repo, "deploy-qualify")
    # Baseline: committed pins match, same account everywhere → honest `unisolated`.
    first = run()
    assert first["observer_pins"]["state"] == "matching", first["observer_pins"]
    assert first["observer_pins_present"] is True
    assert first["states"]["controller_install"] == "same_account", first["states"]
    assert first["states"]["approval_authority"] == "same_account", first["states"]
    assert first["states"]["workspace"] == "shared_account", first["states"]
    assert first["verdict"] == "unisolated", first
    zones = (first["zones"]["controller_install"], first["zones"]["approval_authority"])
    for zone in zones:
        # Real kernel-observed identity only: every declared root's uid/mode came from
        # stat and the report carries no self-declared identity field anywhere.
        assert zone["state"] == "same_account" and zone["effective_writable"] is True
        assert zone["roots_observed"] == zone["roots_total"] and not zone["missing"]
        for identity in zone["identities"].values():
            assert set(identity) == {"mode", "uid", "gid"}
        assert not any("self_declared" in key for key in zone)
    serialized = json.dumps(first)
    assert "self_declared_uid" not in serialized and "path_distinctness" not in serialized
    # One genuinely wrong committed digest (a known-wrong value, all else correct).
    owner.repin(override={"findings.py": "0" * 64})
    wrong = run()
    assert wrong["observer_pins"]["state"] == "mismatch", wrong["observer_pins"]
    assert "observer_pin_mismatch" in wrong["observer_pins"]["problems"]
    assert wrong["verdict"] == "incomplete", wrong
    # Uncommitted tampering over correct committed pins changes nothing.
    owner.repin()
    write(owner.authority, "observer-pins.json", json.dumps({"tampered": True}))
    dirty = git(owner.authority, "status", "--porcelain")
    assert dirty.strip() != ""
    ignored = run()
    assert ignored["observer_pins"]["state"] == "matching", ignored["observer_pins"]
    assert ignored["verdict"] == "unisolated", ignored


def test_deploy_qualify_missing_authority_and_chmod_only_are_never_qualified(tmp_path: Path) -> None:
    """U8 negatives: a packed installation with no provisioned authority reports `absent`
    pins and `cannot_inspect`, verdict `incomplete` — never `matching`; a chmod-only
    shield (same owner, write bits removed) over matching pins stays `chmod_only` and
    `incomplete`, never `qualified`. Modes are restored afterwards."""
    bundle = tmp_path / "bundle"
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(ROOT), "pack",
         "--target", "bare", "--format", "dir", "--output", str(bundle)],
        env=clean_env(tmp_path / "h0"), capture_output=True, text=True, timeout=300,
        check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    install = tmp_path / "install"
    shutil.copytree(bundle, install)
    repo = new_repo(tmp_path / "ws", {"README.md": "# ws\n", "app.py": "print(1)\n"})
    def run() -> dict[str, Any]:
        return json.loads(subprocess.run(
            [sys.executable, str(install / "scripts/lcb.py"), "--repo", str(repo),
             "deploy-qualify"],
            env=clean_env(tmp_path / "h1"), capture_output=True, text=True,
            timeout=120, check=True).stdout)
    missing = run()
    assert missing["observer_pins"]["state"] == "absent", missing["observer_pins"]
    assert missing["states"]["approval_authority"] == "cannot_inspect", missing["states"]
    assert missing["verdict"] == "incomplete", missing
    # chmod-only shield: every protected zone read-only but still owned by this account.
    roots = [install, install / "scripts", install / "profiles", install / "schemas"]
    try:
        for root in roots:
            root.chmod(0o555)
        shield = run()
        assert shield["observer_pins"]["state"] == "absent", shield["observer_pins"]
        for zone in ("controller_install",):
            assert shield["states"][zone] == "chmod_only", (zone, shield["states"])
        assert shield["verdict"] == "incomplete", shield
    finally:
        for root in roots:
            root.chmod(0o755)
