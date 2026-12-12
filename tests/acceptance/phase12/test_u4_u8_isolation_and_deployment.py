"""Targeted U4/U8 acceptance: explicit rootless-OCI isolation and deployment qualification.

Operator workflow (U4, F1): the owner's environment — never a plan or agent — may select
a rootless Podman/OCI backend for the offline snapshot-observer role only, pinned to a
strictly local digest-pinned image (`name@sha256:<64 hex>`, `--pull=never`) with an
in-image interpreter path. `bwrap` stays the default everywhere; the roles whose frozen
contracts require bwrap (host verification, profile observers) refuse an explicit `podman`
selection with the existing typed `isolation_unavailable` instead of running unisolated.

Operator workflow (U8, F6): `deploy-qualify` reports only real, observable identity
(kernel stat uid/mode, `os.access` with effective ids) for a bounded set of protected
zones and the workspace, and treats only **committed** matching authority pins as
authority — never uncommitted working-tree bytes, never installation bytes. A
same-account topology is honestly `unisolated` (or `incomplete` when pins mismatch or
cannot be read); `qualified` requires matching pins plus genuinely distinct protected
identities, which a single-account host cannot produce — recorded as an explicit
requirement, not designed around.

Both surfaces are shipped product code: `scripts/lib/isolation.py` and
`scripts/lib/deploy_qualify.py`, with their unit contracts in
`tests/unit/test_isolation_backend.py` and `tests/unit/test_deploy_qualify.py`. The
live F6 evidence (genuine same-account CLI receipts for committed-matching,
committed-mismatch, uncommitted-tamper-ignored and chmod-only topologies) is the repo
record in `docs/FOLLOWUPS.md` (F6 entry); the distinct-UID `qualified` shape has no safe
live fixture on a single-account host and stays an explicitly unmet live requirement.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from p12_helpers import ROOT, clean_env, git, new_repo, write  # noqa: E402

PINNED = "localhost/lcb-observer@sha256:" + "a" * 64

CASE = {"id": "a", "contract": "c", "cause": "c", "component": "app.py", "claim": "c",
        "impact": "c", "argv": ["python3", "-c", "print(1)"], "expected": 1,
        "counterexample": 2}
REVIEWER = ("import json, sys\n"
            "r = json.load(sys.stdin)\n"
            "print(json.dumps({'sha': r['snapshot']['sha'],"
            " 'proposals': [{'case': 'a', 'citations': ['app.py:1']}]}))\n")


def _bwrap_works() -> bool:
    """Whether this host can create the bubblewrap namespace `review check` needs."""
    for candidate in ("/usr/bin/bwrap", "/bin/bwrap", "/usr/local/bin/bwrap"):
        if os.access(candidate, os.X_OK):
            probe = subprocess.run(
                [candidate, "--unshare-all", "--ro-bind", "/", "/", "/bin/true"],
                capture_output=True, check=False)
            return probe.returncode == 0
    return False


def _contract(repo: Path, tmp: Path) -> tuple[Path, Path, Path]:
    sha = git(repo, "rev-parse", "HEAD")
    contract = write(tmp, "contract.json", json.dumps({"sha": sha, "cases": [CASE]}))
    reviewer = write(tmp, "reviewer.py", REVIEWER)
    output = tmp / "out"
    return contract, reviewer, output


def _spec_for(app_quote: str = "print(1)") -> dict[str, Any]:
    return {
        "version": "2.0", "profile": "cli-json-v1", "entrypoint": "app.py",
        "approval_tag": "owner/cli", "source": app_quote, "decisions": [],
        "assumptions": [], "waves": [{"id": "first", "paths": ["app.py"], "depends_on": []}],
        "claims": [{"id": "sum", "quote": app_quote, "wave": "first",
                    "positive": [{"argv": ["x"], "exit": 0, "expect": "json", "value": 1}],
                    "counterexample": [{"argv": ["y"], "exit": 0, "expect": "json", "value": 2}]}],
    }


def _sign_spec(authority: Path, spec_path: Path, key: Path) -> None:
    digest = hashlib.sha256(b"lcb-project-spec-v2\0" + spec_path.read_bytes()).hexdigest()
    git(authority, "-c", "gpg.format=ssh", "-c", f"user.signingkey={key}",
        "tag", "-s", "-f", "-m", f"lcb-approve {digest}", "owner/cli")


class _Owner:
    """A genuine packed installation with a signed owner spec (the trusted P9 path)."""

    def __init__(self, where: Path) -> None:
        self.where = where
        bundle = where / "bundle"
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts/lcb.py"), "--repo", str(ROOT), "pack",
             "--target", "bare", "--format", "dir", "--output", str(bundle)],
            env=clean_env(where / "h"), capture_output=True, text=True, timeout=300,
            check=False)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        self.install = where / "install"
        shutil.copytree(bundle, self.install)
        self.authority = self.install / "project-approvals"
        self.authority.mkdir(parents=True)
        git(self.authority, "init", "-q", "-b", "main")
        self.key = where / "owner-key"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.key)],
                       check=True, capture_output=True)
        policy = {"schema_version": "1.0", "verify_commands": [], "ci_commands": [],
                  "locked_tests": [], "protected_paths": [],
                  "approvers": ["owner " + self.key.with_suffix(".pub").read_text().strip()]}
        write(self.authority, ".lcb-policy.json", json.dumps(policy))
        self.repin()
        self.spec_path = where / "spec.json"
        self.spec_path.write_text(json.dumps(_spec_for()), encoding="utf-8")
        _sign_spec(self.authority, self.spec_path, self.key)

    def repin(self, override: dict[str, str] | None = None) -> None:
        """Write and commit the authority's observer pins through the trusted P9 set."""
        sys.path.insert(0, str(self.install / "scripts"))
        for name in list(sys.modules):
            if name.startswith("lib"):
                del sys.modules[name]
        from lib import project_cli  # noqa: E402  (the packed installation's own module)
        pins = dict(project_cli.checker_digests()[0])
        if override:
            pins.update(override)
        write(self.authority, "observer-pins.json", json.dumps(pins))
        git(self.authority, "add", "-A")
        git(self.authority, "commit", "-m", "owner pins")

    def cli(self, repo: Path, *args: str, rc: int = 0) -> dict[str, Any]:
        proc = subprocess.run(
            [sys.executable, str(self.install / "scripts/lcb.py"), "--repo", str(repo), *args],
            env=clean_env(self.where / "h-cli"), capture_output=True, text=True,
            timeout=300, check=False)
        payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
        assert proc.returncode == rc, (proc.returncode, rc, payload, proc.stderr[-2000:])
        return payload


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


def test_deploy_qualify_reports_real_identity_and_committed_pins(tmp_path: Path) -> None:
    """U8: `deploy-qualify` on a genuine packed installation, same-account host:
    committed matching pins keep the verdict honestly `unisolated` (identity is the same
    account); a wrong committed digest is `observer_pin_mismatch` with verdict
    `incomplete`; uncommitted working-tree tampering over correct committed pins changes
    nothing. Identity is only kernel stat uid/mode and effective-access, never
    path distinctness, self-declared UIDs or writability alone."""
    owner = _Owner(tmp_path)
    repo = new_repo(tmp_path / "ws", {"README.md": "# ws\n", "app.py": "print(1)\n"})
    def run():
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
    def run():
        proc = subprocess.run(
            [sys.executable, str(install / "scripts/lcb.py"), "--repo", str(repo),
             "deploy-qualify"],
            env=clean_env(tmp_path / "h1"), capture_output=True, text=True, timeout=120,
            check=True)
        return json.loads(proc.stdout)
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
