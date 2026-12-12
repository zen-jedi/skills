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


def _open_fixture_root(root: Path) -> None:
    """Make the disposable fixture root traversable by the fixture roles.

    ``mktemp -d`` creates the root 0700 and owned by the executor, so neither fixture
    role could ever reach its own subtree (the hosted failure: git as ``lcb-authority``
    could not even enter the work tree). The fix is fixture-only and least-privilege:
    the *owner alone* keeps write on the root; group/other gain only read+execute
    traversal (never write) on this one throwaway directory that holds no credentials.
    """
    os.chmod(root, 0o755)


# The public packed-target entry the unprivileged subject executes (public packed
# target i/o only: the packed CLI, nothing host-specific, no per-host uid numbers).
PUBLIC_PACKED_ENTRY = f"{BUNDLE}/scripts/lcb.py"


def _ancestor_chain(root: Path, target: str) -> list[Path]:
    """Every directory from the fixture root down to ``root/target``, inclusive.

    Cumulative by construction: for ``bundle/project-approvals`` this is
    ``[root, root/bundle, root/bundle/project-approvals]`` — each element is the
    parent of the next, so a missing permission on *any* ancestor is reported, not
    just on the leaf.
    """
    parts = Path(target).parts
    return [root, *(root.joinpath(*parts[:i]) for i in range(1, len(parts) + 1))]


def _verify_fixture_modes(root: Path) -> None:
    """Explicit mode audit of the whole fixture, run provisioning-side after every write.

    Two invariants, checked by stat (not by trusting the chmod calls above):
      * no path anywhere in the fixture has a group or other *write* bit; and
      * every directory on the cumulative ancestor chain from the fixture root down to
        the packed installation and the authority carries the full requisite bits for
        the non-owning roles — other read *and* execute on each chain directory — and
        the packed installation's public entry file is other-readable, so the
        unprivileged executor and both roles can genuinely read what the qualification
        reads. (Both fixture roles are non-owners on those chains in the positive
        fixture; the "other" bits are what they run under — no uid numbers involved.)
    Any violation is a hard provisioning failure — the fixture is never handed to the
    subject in a shape the audit did not confirm.
    """
    problems: list[str] = []
    for path in sorted(root.rglob("*")):
        try:
            mode = path.stat().st_mode & 0o777
        except PermissionError:
            # A non-traversable ancestor means the executor cannot even stat the path —
            # exactly the class of shape the audit exists to catch, not a crash.
            problems.append(f"{path.relative_to(root)}: not stat-able by the executor")
            continue
        if mode & 0o022:
            problems.append(f"{path.relative_to(root)}: group/other write bit ({oct(mode)})")
    # The audited chains: the two protected zones plus the public packed entry's own
    # ancestors (traversal through its directory is required to read the entry at all).
    for target in (BUNDLE, f"{BUNDLE}/{AUTHORITY}", PUBLIC_PACKED_ENTRY):
        for directory in _ancestor_chain(root, target):
            try:
                mode = directory.stat().st_mode & 0o777
            except PermissionError:
                # Same class as below: an unstattable ancestor is itself the violation.
                problems.append(f"{directory.relative_to(root)}: not stat-able by the executor")
                continue
            if directory.is_dir() and mode & 0o005 != 0o005:
                problems.append(f"{directory.relative_to(root)}: missing other r/x bits ({oct(mode)})")
    packed_entry = root / PUBLIC_PACKED_ENTRY
    if packed_entry.is_file() and not packed_entry.stat().st_mode & 0o004:
        problems.append(f"{PUBLIC_PACKED_ENTRY}: packed public entry not other-readable")
    if problems:
        raise SystemExit("fixture mode audit failed:\n  " + "\n  ".join(problems))


def _sequencing_check(root: Path) -> None:
    """Minimal nonprivileged sequencing check, run as the *current executor* (no sudo).

    After the packed installation has moved under its owning role, the executor — the
    account that will run ``deploy-qualify`` — must still be able to *read* the public
    packed execution files, but must not be able to *write* anywhere in either protected
    zone. Both facts are probed directly from this unprivileged process.
    """
    bundle = root / BUNDLE
    packed = bundle / "scripts" / "lcb.py"
    packed.read_bytes()[:64]  # public packed execution file: readable after transfer
    for zone in (bundle / "scripts", bundle / AUTHORITY):
        probe = zone / ".f6-executor-write-probe"
        try:
            with probe.open("w") as handle:
                handle.write("")
        except PermissionError:
            continue
        probe.unlink(missing_ok=True)
        raise SystemExit(f"sequencing violation: the executor can still write {zone}")


def diagnose(root: Path) -> None:
    """Safe hosted diagnostics: actual uids and fixture-relative traversal/permissions.

    Prints only numeric/lookup uid names, relative paths and octal modes — never file
    contents, environment or credentials — plus read/traverse probes run *as each
    fixture role* (read-only commands only), so the hosted log shows the exact ability
    the qualification depends on instead of a bare "Permission denied".
    """
    print(f"[f6-diag] fixture root {root}")
    print(f"[f6-diag] executor uid={os.geteuid()} name={pwd.getpwuid(os.geteuid()).pw_name}")
    for rel in (".", BUNDLE, f"{BUNDLE}/scripts", f"{BUNDLE}/{AUTHORITY}", "ws", "receipts"):
        path = root / rel
        if not path.exists():
            continue
        stat = path.stat()
        print(f"[f6-diag] {rel}: uid={stat.st_uid} mode={oct(stat.st_mode & 0o777)}")
    for role in ROLES:
        entry = pwd.getpwnam(role)
        print(f"[f6-diag] role {role} uid={entry.pw_uid}")
        for rel, flag in ((BUNDLE, "-x"), (f"{BUNDLE}/scripts/lcb.py", "-r"),
                          (f"{BUNDLE}/{AUTHORITY}", "-x"), (f"{BUNDLE}/{AUTHORITY}/{PIN}", "-r")):
            quoted = "'" + str(root / rel) + "'"
            result = _as_role(role, ["sh", "-c", f"test {flag} {quoted} && echo ok || echo DENIED"],
                              cwd=root)
            print(f"[f6-diag]   {role} {flag} {rel}: {result.strip()}")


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
    _open_fixture_root(root)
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
    # Least privilege for both roles: the packed installation and authority stay readable
    # and traversable (go+rX) but never group/other-writable, anywhere in the fixture.
    _sudo(["chmod", "-R", "go+rX", str(bundle)])
    _sudo(["chmod", "-R", "go-w", str(bundle)])
    _verify_fixture_modes(root)
    _sequencing_check(root)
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
    parser.add_argument("--diagnose", action="store_true",
                        help="print safe fixture diagnostics (uids, modes, role read/traverse probes)")
    args = parser.parse_args()
    root = args.root.resolve()
    if args.diagnose:
        diagnose(root)
        return 0
    if args.wrong_pins:
        print(commit_wrong_pins(root))
        return 0
    print(json.dumps(provision(root, args.overlay)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
