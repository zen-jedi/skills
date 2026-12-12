"""Targeted U4 acceptance: explicit rootless-OCI isolation backend.

Operator workflow (U4, F1): the owner's environment — never a plan or agent — may select
a rootless Podman/OCI backend for the offline snapshot-observer role only, pinned to a
strictly local digest-pinned image (`name@sha256:<64 hex>`, `--pull=never`) with an
in-image interpreter path. `bwrap` stays the default everywhere; the roles whose frozen
contracts require bwrap (host verification, profile observers) refuse an explicit `podman`
selection with the existing typed `isolation_unavailable` instead of running unisolated.

This file was split from the former combined `test_u4_u8_isolation_and_deployment.py`
so the CI `Test` step and the Stop hook resolve it for the ticked P12.U4 (both gates
glob `tests/acceptance/phase12/test_u4_*.py`; a combined `test_u4_u8_...` name matches
the ticked U4 but hides U8 from its own pattern); every test function moved intact
with all its assertions, and the shared benign fixtures (synthetic repo/contract/
reviewer, packed `_Owner` installation, disposable HOME) moved verbatim into
`u48_isolation_helpers.py`.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from p12_helpers import ROOT, clean_env, new_repo  # noqa: E402
from u48_isolation_helpers import (  # noqa: E402  (shared real fixtures, same package dir)
    PINNED,
    _bwrap_works,
    _contract,
    _Owner,
)


def test_bwrap_stays_the_default_backend(tmp_path: Path) -> None:
    """Green control: with no operator variables the snapshot observer still launches bwrap.

    `review check` runs its reviewer in the `findings` namespace; on a host with a working
    bwrap the plain command succeeds with no `LCB_ISOLATION_*` variable set (the legacy
    default this unit preserves). Where user namespaces are unavailable the control is
    skipped, not faked.
    """
    if not _bwrap_works():
        import pytest

        pytest.skip("needs `bwrap` that can create a user namespace")
    repo = new_repo(tmp_path / "repo", {"README.md": "# r\n", "app.py": "print(1)\n"})
    contract, reviewer, _ = _contract(repo, tmp_path)
    outputs = tmp_path / "outs"
    outputs.mkdir()
    green = outputs / "green"
    env = clean_env(tmp_path / "h")
    assert not any(k.startswith("LCB_ISOLATION_") for k in env)
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(repo),
         "review", "check", "--ref", "HEAD", "--contract", str(contract),
         "--reviewer", str(reviewer), "--output", str(green)],
        env=env, capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 0, (proc.returncode, proc.stdout[-2000:], proc.stderr[-1000:])
    report = json.loads(proc.stdout)
    assert report["status"] == "complete" and report["problems"] == [], report
    assert report["findings"] and report["findings"][0]["cases"][0]["status"] == "guarded"


def test_podman_selected_snapshot_observer_is_a_typed_refusal_without_an_image(tmp_path: Path) -> None:
    """U4 negative: `LCB_ISOLATION_BACKEND=podman` without a digest-pinned local image is
    the typed `isolation_unavailable` problem on the real `review check` output — never a
    silent bwrap fallback and never an unisolated run. With a pinned image but no local
    podman storage the same typed refusal fires (nothing is ever pulled)."""
    if not _bwrap_works():
        import pytest

        pytest.skip("needs `bwrap` that can create a user namespace")
    repo = new_repo(tmp_path / "repo", {"README.md": "# r\n", "app.py": "print(1)\n"})
    contract, reviewer, output = _contract(repo, tmp_path)
    outputs = tmp_path / "outs"
    outputs.mkdir()
    for case, extra in enumerate(({}, {"LCB_ISOLATION_IMAGE": "python:3.12"},  # mutable tag
                                  {"LCB_ISOLATION_IMAGE": PINNED},             # pinned, not preloaded
                                  {"LCB_ISOLATION_IMAGE": PINNED, "LCB_ISOLATION_TOOL": "relative/python3"})):
        output = outputs / f"case{case}"
        env = clean_env(tmp_path / "h", LCB_ISOLATION_BACKEND="podman", **extra)
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(repo),
             "review", "check", "--ref", "HEAD", "--contract", str(contract),
             "--reviewer", str(reviewer), "--output", str(output)],
            env=env, capture_output=True, text=True, timeout=300, check=False)
        assert proc.returncode == 3, (extra, proc.returncode, proc.stdout[-1500:])
        report = json.loads(proc.stdout)
        assert "isolation_unavailable" in report["problems"], (extra, report)
        assert report["findings"][0]["cases"][0]["status"] == "hypothesis", report


def test_unsupported_roles_refuse_explicit_podman(tmp_path: Path) -> None:
    """U4: the profile observer (`project check` on a genuine packed installation) refuses
    an explicit `podman` selection with the typed `isolation_unavailable` infrastructure
    error — exit 5, no unisolated observation, no crash. The host-verification role is
    covered by the same guard (`host_verify._host_namespace` → `assert_supported_role`) in
    `tests/unit/test_isolation_backend.py`."""
    owner = _Owner(tmp_path)
    repo = new_repo(tmp_path / "ws", {"README.md": "# ws\n", "app.py": "print(1)\n"})
    proc = subprocess.run(
        [sys.executable, str(owner.install / "scripts/lcb.py"), "--repo", str(repo),
         "project", "check", "--spec", str(owner.spec_path)],
        env=clean_env(tmp_path / "h", LCB_ISOLATION_BACKEND="podman"),
        capture_output=True, text=True, timeout=300, check=False)
    assert proc.returncode == 5, (proc.returncode, proc.stdout[:800])
    report = json.loads(proc.stdout)
    assert report["reason"] == "isolation_unavailable", report
    assert report["checks"] == []  # nothing was observed, so nothing is green
