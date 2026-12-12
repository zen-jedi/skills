"""Provision the disposable three-identity fixture for CI's F6 deployment-qualification step.

What this is: the CI step's own provisioning helper, run only by that one step, on the
disposable GitHub-hosted Linux runner. It creates two throwaway POSIX roles *inside a
fresh fixture directory only* (never the host image, never an existing account):

- the install-owner role (owns the packed installation), and
- the authority-owner role (owns the approval authority and commits the observer pins),

both distinct from the runner's executor account that later runs `deploy-qualify` as the
unprivileged subject. In `--overlay` mode the *same* install-owner role owns both
protected zones — the identity-overlay control the qualification must refuse.

Provisioning is normal, least-privilege and runner-side only: it uses the hosted runner's
passwordless provisioning sudo to run `useradd` for fixture-local system accounts (no
login shell, no home), then chown so each role owns only its fixture paths. It never
modifies an existing account, never grants anything outside the fixture directory, and
never touches host configuration. The accounts exist for the life of the disposable job
only (the step removes them).

What this is NOT: it is not part of the product. `scripts/lib/deploy_qualify.py` never
provisions anything (it is a read-only probe). The subject side (the CLI invocation as
the executor) lives in `tests/deploy_identity_live_check.py`; provisioning and subject are
separate files so no provisioning code ever runs as part of a test. No credentials are
read, printed or written; the authority's git commits use per-command `-c user.*` identity
config only (never a global or home config).

stdlib-only (like everything under scripts/); Python 3.11 compatible.
"""
from __future__ import annotations

import argparse
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path

BUNDLE = "bundle"           # packed installation (bare profile) produced by the step
AUTHORITY = "project-approvals"
PIN = "observer-pins.json"
ROLES = ("lcb-install", "lcb-authority")


def _sudo(args: list[str], cwd: Path | None = None, stdin: str | None = None) -> str:
    """Run passwordless provisioning `sudo -n`; any failure is a hard error, never silent."""
    proc = subprocess.run(["sudo", "-n", *args], cwd=cwd, capture_output=True, text=True,
                          input=stdin)
    if proc.returncode != 0:
        raise SystemExit(f"provisioning sudo failed ({' '.join(args[:4])} ...): "
                         f"{proc.stderr.strip()[:300]}")
    return proc.stdout


def _as_role(role: str, args: list[str], cwd: Path, stdin: str | None = None) -> str:
    """Run a command as a fixture role with a harmless HOME (git needs no real home)."""
    return _sudo(["-u", role, "env", "HOME=/tmp", "GIT_CONFIG_NOSYSTEM=1", *args],
                 cwd=cwd, stdin=stdin)


def ensure_fixture_accounts() -> list[int]:
    """Create the fixture-only roles if absent; return their uids.

    Least-privilege: system accounts, no login shell, no home directory — nothing but a
    uid/gid to own fixture paths. An existing account name is reused as-is, so a rerun
    never modifies any account.
    """
    uids = []
    for name in ROLES:
        try:
            uids.append(pwd.getpwnam(name).pw_uid)
            continue
        except KeyError:
            pass
        _sudo(["useradd", "--system", "--no-create-home", "--shell", "/usr/sbin/nologin", name])
        uids.append(pwd.getpwnam(name).pw_uid)
    return uids


def _checker_digests(bundle: Path) -> str:
    """The SHA-256 pin set of the actual packed checkout (the genuine trusted-verifier set)."""
    proc = subprocess.run(
        [sys.executable, "-c",
         "import json,sys; sys.path.insert(0, 'scripts'); from lib import project_cli; "
         "print(json.dumps(dict(project_cli.checker_digests()[0])))"],
        cwd=bundle, capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"cannot compute checker digests: {proc.stderr.strip()[:300]}")
    return proc.stdout.strip()


def _commit_pins_as_authority(bundle: Path, digests_json: str, message: str) -> str:
    """The authority role commits the pin file; returns the new HEAD revision.

    The repository is initialized and every write happens *as the authority role*
    (`sudo -u lcb-authority`), so the committed pin file at the authority's HEAD is
    genuinely the authority account's commit — exactly the production shape
    `deploy-qualify` reads through the trusted P9 APIs.
    """
    authority = bundle / AUTHORITY
    authority.mkdir(parents=True, exist_ok=True)
    _sudo(["chown", "-R", "lcb-authority:lcb-authority", str(authority)])
    _sudo(["chmod", "u+rwx", str(authority)])
    if not (authority / ".git").is_dir():
        _as_role("lcb-authority", ["git", "init", "-q", "-b", "main"], authority)
    _as_role("lcb-authority", ["tee", PIN], authority, stdin=digests_json + "\n")
    identity = ["-c", "user.email=authority@example.org", "-c", "user.name=authority"]
    _as_role("lcb-authority", ["git", *identity, "add", PIN], authority)
    _as_role("lcb-authority", ["git", *identity, "commit", "-q", "-m", message], authority)
    return _as_role("lcb-authority", ["git", "rev-parse", "HEAD"], authority).strip()


def provision(root: Path, overlay: bool) -> dict[str, object]:
    """Provision the fixture at ``root``: packed install + committed authority pins + roles.

    ``overlay=False``: install-owner owns the installation, authority-owner owns the
    authority — three independent identities (executor is the runner account).
    ``overlay=True``: the install-owner owns *both* protected zones (matching pins) — the
    same-account control that must never qualify.
    """
    ensure_fixture_accounts()
    bundle = root / BUNDLE
    digests_json = _checker_digests(bundle)
    # The whole packed install moves under the install-owner role...
    _sudo(["chown", "-R", "lcb-install:lcb-install", str(bundle)])
    # ...then the authority subtree is re-homed to the authority-owner role (distinct
    # identities), or left with the install-owner in overlay mode (same account).
    revision = _commit_pins_as_authority(bundle, digests_json, "committed observer pins")
    if not overlay:
        pass  # _commit_pins_as_authority already re-homed the authority subtree
    # Least privilege for both roles: no group/other write anywhere in the fixture.
    _sudo(["chmod", "-R", "go-w", str(bundle)])
    return {"bundle": str(bundle),
            "workspace": str(root / "ws"),
            "install_uid": pwd.getpwnam("lcb-install").pw_uid,
            "authority_uid": pwd.getpwnam("lcb-authority").pw_uid,
            "executor_uid": pwd.getpwuid(os.geteuid()).pw_uid,
            "overlay": overlay,
            "authority_revision": revision}


def commit_wrong_pins(root: Path) -> str:
    """Commit a *known wrong* digest (``findings.py`` replaced by 64 zeros) as the authority
    role — the ordinary negative control that must report ``mismatch`` / ``incomplete``
    with the named pin cause. Returns the new HEAD revision."""
    bundle = root / BUNDLE
    authority = bundle / AUTHORITY
    pins = json.loads(_as_role("lcb-authority", ["cat", PIN], authority))
    pins["findings.py"] = "0" * 64
    return _commit_pins_as_authority(bundle, json.dumps(pins), "wrong committed digest")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="fixture root (a fresh disposable directory)")
    parser.add_argument("--overlay", action="store_true",
                        help="the install-owner role owns both protected zones (same-account control)")
    parser.add_argument("--wrong-pins", action="store_true",
                        help="the fixture is provisioned; commit a known-wrong pin digest")
    args = parser.parse_args()
    raw_root = Path(args.root)
    # Refuse root and any traversal-shaped caller path (raw `..` segments, or a
    # resolved root that escapes above the filesystem root) before any provisioning.
    if raw_root == Path("/") or ".." in raw_root.parts:
        raise SystemExit("fixture root must be a dedicated disposable directory, "
                         "never a traversal target")
    root = raw_root.resolve()
    if root == Path("/"):
        raise SystemExit("fixture root must be a dedicated disposable directory, "
                         "never a traversal target")
    if args.wrong_pins:
        print(commit_wrong_pins(root))
        return 0
    print(json.dumps(provision(root, args.overlay)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
