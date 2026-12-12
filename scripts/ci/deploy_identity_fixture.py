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
only; the step never deletes them (the ephemeral job VM's own teardown removes every
account it created, so a step-side `userdel` is unnecessary and could only hit an account
the step does not own). A pre-existing account with a fixture name is refused on first
setup unless it already has exactly this fixture's least-privilege shape (system uid,
`nologin` shell) — an unrelated real account of the same name is never silently adopted;
a fixture-shaped role of ours is safely reused between the positive and overlay fixtures
of the same job.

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


def _role_is_fixture_shaped(entry: pwd.struct_passwd) -> bool:
    """True only for an account that already has exactly this fixture's least-privilege
    shape: a system-range uid (below the first login uid) with the `nologin` shell the
    fixture's `useradd` uses. A normal login account of the same name — the executor's
    own account, a real deployment role, anything else — is not ours and is never adopted
    or modified."""
    return entry.pw_uid < 1000 and entry.pw_shell == "/usr/sbin/nologin"


def ensure_fixture_accounts() -> list[int]:
    """Create the fixture-only roles if absent; return their uids.

    Least-privilege: system accounts, no login shell, no home directory — nothing but a
    uid/gid to own fixture paths. A pre-existing account name is reused only when it is
    already fixture-shaped (our own role from the same job's earlier fixture, e.g. the
    overlay reusing the positive fixture's roles); an unrelated pre-existing role is a
    hard refusal on first setup — never a silent adoption, never a modification.
    """
    uids = []
    for name in ROLES:
        try:
            entry = pwd.getpwnam(name)
        except KeyError:
            entry = None
        if entry is not None:
            if not _role_is_fixture_shaped(entry):
                raise SystemExit(
                    f"refusing fixture role {name!r}: a pre-existing account with that name "
                    f"(uid {entry.pw_uid}, shell {entry.pw_shell}) is not this fixture's "
                    "least-privilege shape; no existing account is ever adopted or modified")
            uids.append(entry.pw_uid)
            continue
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


def _commit_pins(bundle: Path, digests_json: str, message: str, role: str) -> str:
    """The owning role commits the pin file; returns the new HEAD revision.

    The repository is initialized and every write happens *as ``role``* (`sudo -u`),
    so the committed pin file at the authority's HEAD is genuinely that account's
    commit — exactly the production shape `deploy-qualify` reads through the trusted
    P9 APIs. ``role`` is the authority-owner in the positive fixture and the
    install-owner in the overlay fixture (the same account then owns both protected
    zones — the control that must never qualify).

    Sequencing: by the time this runs, the packed installation has already moved
    under the install-owner role, so the executor running this script can no longer
    create anything inside it — and must never regain that right (the protected zones
    stay non-executor-writable throughout). The authority directory is therefore
    created provisioning-side, directly owned by the intended authority/install role
    (never by the executor, never mode-open), before that role writes anything to it.
    """
    authority = bundle / AUTHORITY
    if not authority.is_dir():
        _sudo(["install", "-d", "-o", role, "-g", role, str(authority)])
    _sudo(["chown", "-R", f"{role}:{role}", str(authority)])
    _sudo(["chmod", "u+rwx", str(authority)])
    if not (authority / ".git").is_dir():
        _as_role(role, ["git", "init", "-q", "-b", "main"], authority)
    _as_role(role, ["tee", PIN], authority, stdin=digests_json + "\n")
    identity = ["-c", "user.email=authority@example.org", "-c", "user.name=authority"]
    _as_role(role, ["git", *identity, "add", PIN], authority)
    _as_role(role, ["git", *identity, "commit", "-q", "-m", message], authority)
    return _as_role(role, ["git", "rev-parse", "HEAD"], authority).strip()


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
    # ...then the authority subtree is created and committed *as* its owning role — the
    # authority-owner in the positive fixture (distinct identities), or the
    # install-owner in overlay mode, so that one account genuinely owns both protected
    # zones (the same-account control; committing as a different role would silently
    # make it a positive fixture instead of the refused topology). The executor never
    # creates or writes inside either protected zone at any point after the transfer.
    authority_role = "lcb-install" if overlay else "lcb-authority"
    revision = _commit_pins(bundle, digests_json, "committed observer pins", authority_role)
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
    acting = "lcb-authority" if authority.owner() == "lcb-authority" else "lcb-install"
    pins = json.loads(_as_role(acting, ["cat", PIN], authority))
    pins["findings.py"] = "0" * 64
    return _commit_pins(bundle, json.dumps(pins), "wrong committed digest", acting)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="fixture root (a fresh disposable directory)")
    parser.add_argument("--overlay", action="store_true",
                        help="the install-owner role owns both protected zones (same-account control)")
    parser.add_argument("--wrong-pins", action="store_true",
                        help="the fixture is provisioned; commit a known-wrong pin digest")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.wrong_pins:
        print(commit_wrong_pins(root))
        return 0
    print(json.dumps(provision(root, args.overlay)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
