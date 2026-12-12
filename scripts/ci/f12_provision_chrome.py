#!/usr/bin/env python3
"""CI-only provisioning of an official Chrome package on a GitHub-hosted runner.

Run by `.github/workflows/f12-browser.yml` as its own explicit step, before the
qualification helper. It exists for one measured defect of the GHA stock image:
the preinstalled `google-chrome-stable` binary is group/other-writable, so the
ordinary unprivileged product trust checks correctly reject it (`engine_writable`),
and an `apt-get install` of the already-present version can be a no-op that
leaves those untrusted bytes in place. This helper never legitimizes existing
bytes: it downloads a fresh authenticated package and reinstalls it (dpkg always
reinstalls the named file, same version or not), then checks the installed bytes
against the authenticated package's own recorded member.

The flow is small and transparent, every step with real inputs and exit checks:

1. one temporary directory holds a dedicated sources.list naming only the
   official `https://dl.google.com/linux/chrome/deb/ stable main` repository,
   `signed-by` a private keyring holding exactly one key: Google's current
   primary `EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796`, exported from the
   official HTTPS `https://dl.google.com/linux/linux_signing_key.pub` material
   by exact full-fingerprint match (no preinstalled system keyring is required
   or trusted); the keyring is the only verification authority, so apt's
   canonical `signed-by` check accepts the pinned primary and any subkey it
   certifies and nothing else; this is not added to any system source list —
   apt is pointed at the private file with
   `Dir::Etc::sourcelist`, empty sourceparts (`Dir::Etc::sourceparts=-`),
   private lists and cache (`Dir::State::lists`, `Dir::Cache`) and a scratch
   status file (`Dir::State::status=/dev/null`), so no system repo
   configuration, state or cache is read or changed;
2. `apt-get update` then `apt-get download google-chrome-stable` run exactly
   with that configuration, unprivileged, with the download's working directory
   set to the private temporary directory so the authenticated .deb lands
   precisely there: apt's signature verification of the
   repository metadata (and the file hash it carries) is the transport
   authentication; a nonzero exit of either is fatal;
3. exactly one `.deb` must result; `dpkg-deb -f` must report the exact package
   name, architecture and version;
4. the exact `./opt/google/chrome/chrome` member is streamed from
   `dpkg-deb --fsys-tarfile` through tarfile (stream mode, bounded memory)
   into SHA-256 — the digest of the authenticated package's engine bytes;
5. `sudo -n dpkg --install <absolute .deb>` installs exactly that named file
   (always a real reinstall, never a no-op; the runner already has Chrome's
   dependencies);
6. the installed engine is checked unprivileged: regular file, root-owned,
   mode 0755 (honored, never changed), no group/other-writable ancestor, and
   its streamed SHA-256 must equal the package member digest with the recorded
   dpkg version equal to the package version; any difference is rejected.

No chmod into trust, no self-computed hash as the only evidence, no reliance
on global apt policy. Scope: `GITHUB_ACTIONS ==
"true"` only (a disposable hosted job); anywhere else it refuses with
`engine_provisioning_refused`. A prequalified guest engine never reaches this
script at all — the qualification helper calls it only when the stock engine
fails the unprivileged trust precheck.

The fresh-distribution-root route of `.github/workflows/f12-browser.yml`
(`scripts/ci/f12_hosted_root.sh`) reuses this helper inside the disposable
Debian bookworm guest, in two unprivileged modes that never install anything
as the helper user (the exact package install is apt/dpkg work of the root
stage inside the fresh root):

* `--download-only`: the same one-primary private source flow downloads the
  authenticated `.deb` into the current working directory and records the
  package evidence (name, version, architecture, engine member SHA-256) in
  `package-evidence.json` next to it — never a system install;
* `--verify-only`: reads that evidence and verifies the INSTALLED engine of
  the fresh root against it: the published trust shape (root-owned regular
  0755 file, every ancestor root-owned and not group/other-writable — with
  the genuine stat item, path and mode reported on any rejection), the dpkg
  database version equal to the package version, and the full installed-file
  SHA-256 equal to the authenticated package member digest. This keeps the
  post-install full hash match on the distribution-root route.

Both guest modes additionally require `F12_DISPOSABLE_GUEST=1`, the marker the
root stage sets for the unprivileged guest user of the fresh root it just
built (the marker is never a credential and grants nothing by itself).
"""
from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

GOOGLE_REPO_URL = "https://dl.google.com/linux/chrome/deb/"
GOOGLE_SUITE = "stable"
GOOGLE_COMPONENT = "main"
PACKAGE = "google-chrome-stable"
ARCHITECTURE = "amd64"
# The official Google Linux packages signing key material, published over HTTPS.
# Only the single key whose full fingerprint equals the pinned current primary is
# exported into the private keyring, so apt's signed metadata can be trusted as
# Google's and nothing else's; a fetch or fingerprint mismatch fails closed.
SIGNING_KEY_URL = "https://dl.google.com/linux/linux_signing_key.pub"
GOOGLE_PRIMARY_FINGERPRINT = "EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796"
ENGINE_PATH = Path("/opt/google/chrome/chrome")
ENGINE_MEMBER = "./opt/google/chrome/chrome"


def _disposable() -> bool:
    """True only inside the disposable hosted job or its fresh distribution root.

    `GITHUB_ACTIONS` marks the hosted job; `F12_DISPOSABLE_GUEST` is set by the
    root bootstrap stage for the unprivileged fixture user of the fresh Debian
    root it just built (never for a workstation, never inherited from a caller).
    """
    return os.environ.get("GITHUB_ACTIONS") == "true" or os.environ.get("F12_DISPOSABLE_GUEST") == "1"


def note(step: str, **facts: object) -> None:
    print(json.dumps({"step": step, **facts}), flush=True)


def run(argv: list[str], **kw: object) -> subprocess.CompletedProcess:
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    kw.setdefault("check", False)
    return subprocess.run(argv, **kw)  # type: ignore[arg-type]


def fail(message: str) -> SystemExit:
    return SystemExit(f"engine_provisioning_failed: {message}")


def export_verified_primary_key(work: Path) -> Path:
    """Fetch the official Google signing key material and export EXACTLY the verified
    current primary into a private keyring inside `work`.

    The material is fetched from Google's official HTTPS `linux_signing_key.pub`
    and imported into a scratch GPG home; only the single key whose
    full fingerprint equals the pinned current primary is exported. A fetch
    failure, an import failure or a fingerprint mismatch is a typed fail-closed
    error — never a fall-back to any other key, a bundled key, an unspecified
    preinstalled system keyring or an unsigned source.
    """
    work.mkdir(parents=True, exist_ok=True)
    home = work / "gnupg"
    home.mkdir(mode=0o700)
    keyring = work / "google-primary.gpg"
    try:
        with urllib.request.urlopen(SIGNING_KEY_URL, timeout=120) as response:
            material = response.read()
    except OSError as error:
        raise fail(f"the official Google signing key could not be fetched from "
                   f"dl.google.com ({error}); refusing unauthenticated installation") from None
    if not material:
        raise fail("the official Google signing key fetch returned no material")
    pub = work / "linux_signing_key.pub"
    pub.write_bytes(material)
    import_proc = run(["gpg", "--homedir", str(home), "--batch", "--import", str(pub)])
    pub.unlink()
    if import_proc.returncode != 0:
        raise fail("the fetched Google key material could not be imported")
    listing = run(["gpg", "--homedir", str(home), "--batch", "--with-colons",
                   "--list-keys"])
    found = ""
    for line in (listing.stdout or "").splitlines():
        if line.startswith("fpr:") and line.split(":")[9].strip() == GOOGLE_PRIMARY_FINGERPRINT:
            found = GOOGLE_PRIMARY_FINGERPRINT
            break
    if not found:
        raise fail(f"the fetched Google key material does not contain the pinned current "
                   f"primary {GOOGLE_PRIMARY_FINGERPRINT}")
    export = subprocess.run(["gpg", "--homedir", str(home), "--batch",
                             "--export", found], capture_output=True, check=False)
    if export.returncode != 0 or not export.stdout:
        raise fail("the verified Google primary key could not be exported")
    keyring.write_bytes(export.stdout)
    return keyring


def _sources_entry(keyring: Path) -> str:
    """The dedicated sources.list entry: only the official repository, verified
    only by the one-primary private keyring (its path alone; no fingerprint
    selector). Since the keyring holds exactly the verified pinned primary,
    apt's canonical signed-by check accepts that primary and any package-signing
    subkey it certifies — and no other key at all."""
    return (f'deb [arch={ARCHITECTURE} signed-by="{keyring}"] '
            f"{GOOGLE_REPO_URL} {GOOGLE_SUITE} {GOOGLE_COMPONENT}\n")


def _private_apt(work: Path, lists: Path, *argv: str) -> subprocess.CompletedProcess:
    """apt-get with exactly the dedicated sources.list, empty sourceparts, private
    lists and cache, and a scratch status file, run with the working directory set
    to the private `work` directory so a `download` lands precisely there: no
    system repo config involved and no stray working directory."""
    return run(["apt-get",
                "-o", f"Dir::Etc::sourcelist={work / 'sources.list'}",
                "-o", "Dir::Etc::sourceparts=-",
                "-o", f"Dir::State::lists={lists}",
                "-o", f"Dir::Cache={work / 'cache'}",
                "-o", "Dir::State::status=/dev/null",
                *argv], cwd=str(work))


def download_authenticated_package(work: Path) -> tuple[Path, dict[str, str]]:
    """Update the dedicated official source and download the package from it,
    unprivileged. Returns (absolute .deb path, verified package fields)."""
    keyring = export_verified_primary_key(work)
    lists = work / "lists"
    lists.mkdir()
    (work / "sources.list").write_text(_sources_entry(keyring))
    if _private_apt(work, lists, "update").returncode != 0:
        raise fail("apt-get update failed against the official signed dl.google.com repository; "
                   "refusing any unauthenticated download")
    if _private_apt(work, lists, "download", PACKAGE).returncode != 0:
        raise fail(f"apt-get download of {PACKAGE} from the official repository failed")
    debs = sorted(work.glob(f"{PACKAGE}_*.deb"))
    if len(debs) != 1:
        raise fail(f"expected exactly one downloaded {PACKAGE} .deb, found {len(debs)}")
    deb = debs[0].resolve()
    return deb, _check_fields(_deb_fields(deb))


def _deb_fields(deb: Path) -> dict[str, str]:
    """The package's own recorded Package/Version/Architecture, read with dpkg-deb."""
    fields = {}
    for field in ("Package", "Version", "Architecture"):
        proc = run(["dpkg-deb", "--field", str(deb), field])
        if proc.returncode != 0:
            raise fail(f"dpkg-deb could not read the {field} of the downloaded package")
        fields[field] = (proc.stdout or "").strip()
    return fields


def _check_fields(fields: dict[str, str]) -> dict[str, str]:
    """Exactly the expected package, architecture and a real version — nothing else."""
    if (fields.get("Package") != PACKAGE or fields.get("Architecture") != ARCHITECTURE
            or not fields.get("Version")):
        raise fail(f"the downloaded archive is not an {ARCHITECTURE} {PACKAGE} package: {fields}")
    return fields


def _member_digest(deb: Path, member: str) -> str:
    """SHA-256 of one exact tar member of the .deb, streamed with bounded memory.

    The tar stream is ALWAYS consumed to its end and the dpkg-deb exit status is
    checked: closing the pipe early would kill dpkg-deb with SIGPIPE (noise that
    can mask a genuinely corrupt tail), so the member digest is only trusted
    from a stream dpkg-deb delivered completely and exited zero on.
    """
    stream = subprocess.Popen(["dpkg-deb", "--fsys-tarfile", str(deb)], stdout=subprocess.PIPE)
    digest = hashlib.sha256()
    found = False
    corrupt = False
    try:
        with tarfile.open(fileobj=stream.stdout, mode="r|") as archive:
            for tarinfo in archive:
                if tarinfo.name == member and not found:
                    if not tarinfo.isfile():
                        continue
                    reader = archive.extractfile(tarinfo)
                    assert reader is not None
                    while True:
                        chunk = reader.read(1 << 20)
                        if not chunk:
                            break
                        digest.update(chunk)
                    found = True
                # keep draining: an early close would SIGPIPE dpkg-deb and could
                # hide a corrupt tail behind broken-pipe noise
    except tarfile.TarError:
        corrupt = True
    finally:
        stream.stdout.close()
        returncode = stream.wait()
    if corrupt:
        raise fail(f"the package {deb.name} has a corrupt filesystem tar stream")
    if returncode != 0:
        raise fail(f"dpkg-deb --fsys-tarfile of {deb.name} failed with exit {returncode}")
    if not found:
        raise fail(f"the package member {member} was not found in {deb.name}")
    return digest.hexdigest()


def _trusted(st: os.stat_result, kind: int) -> bool:
    return (not stat.S_ISLNK(st.st_mode) and stat.S_IFMT(st.st_mode) == kind
            and st.st_uid == 0 and not (st.st_mode & 0o022))


def _trusted_parents(path: Path) -> bool:
    walk = path.parent
    while walk != walk.parent:
        try:
            if not _trusted(os.lstat(walk), stat.S_IFDIR):
                return False
        except OSError:
            return False
        walk = walk.parent
    return True


def _trust_chain(path: Path) -> list[dict[str, object]]:
    """The genuine stat evidence for the engine and every ancestor: path, uid and mode.

    Reported on a trust rejection (and in the install note) instead of a generic
    error: the real lstat items of the actual chain, never a guess.
    """
    chain = []
    walk = path
    while walk != walk.parent:
        try:
            st = os.lstat(walk)
        except OSError:
            chain.append({"path": str(walk), "missing": True})
            break
        chain.append({"path": str(walk), "uid": st.st_uid, "mode": format(st.st_mode & 0o7777, "04o")})
        walk = walk.parent
    return chain


def _first_untrusted(path: Path) -> dict[str, object] | None:
    """The first stat item of the chain that fails the trust shape, with path+mode+uid."""
    walk = path
    while walk != walk.parent:
        try:
            st = os.lstat(walk)
        except OSError:
            return {"path": str(walk), "missing": True}
        kind = stat.S_IFREG if walk == path else stat.S_IFDIR
        if not _trusted(st, kind) or (walk == path and (st.st_mode & 0o777) != 0o755):
            return {"path": str(walk), "uid": st.st_uid, "mode": format(st.st_mode & 0o7777, "04o"),
                    "kind": "file" if walk == path else "directory"}
        walk = walk.parent
    return None


def _installed_digest() -> str:
    digest = hashlib.sha256()
    with ENGINE_PATH.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def install_and_verify(deb: Path, fields: dict[str, str]) -> str:
    """Install exactly the named authenticated .deb, then check the installed engine
    bytes against the authenticated package member digest. The digest of the exact
    package member is computed BEFORE any elevated command runs, and the trusted
    path is checked with the same digest again after it. Returns that digest."""
    member = _member_digest(deb, ENGINE_MEMBER)
    sudo = [] if os.geteuid() == 0 else ["sudo", "-n"]
    if run([*sudo, "dpkg", "--install", str(deb)], timeout=900).returncode != 0:
        raise fail(f"dpkg --install of the authenticated {deb.name} failed")
    try:
        st = os.lstat(ENGINE_PATH)
    except OSError:
        raise fail("the installed engine binary is missing from the published layout") from None
    if not _trusted(st, stat.S_IFREG) or (st.st_mode & 0o777) != 0o755:
        raise fail(f"the installed engine is not a root-owned non-writable regular 0755 file: "
                   f"{_first_untrusted(ENGINE_PATH)}")
    if not _trusted_parents(ENGINE_PATH):
        raise fail(f"the engine does not sit in trusted root-owned parents: {_first_untrusted(ENGINE_PATH.parent)}")
    version = run(["dpkg-query", "-W", "-f=${Version}", PACKAGE]).stdout.strip()
    if version != fields["Version"]:
        raise fail(f"the dpkg database reports {PACKAGE} version {version}, not the installed "
                   f"package's {fields['Version']}")
    if _installed_digest() != member:
        raise fail("the installed engine bytes differ from the authenticated package member")
    note("engine-installed", path=str(ENGINE_PATH), sha256=member,
         installed_version=version, architecture=fields["Architecture"])
    return member


def provision() -> dict[str, str]:
    """The hosted-job-only entry point: returns engine metadata, or raises SystemExit."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise SystemExit("engine_provisioning_refused: installing Chrome is only for a disposable "
                         "GitHub-hosted job; a workstation engine must be pinned by its operator")
    work = Path(tempfile.mkdtemp(prefix="f12-chrome-provision-"))
    deb, fields = download_authenticated_package(work)
    return {"engine_sha256": install_and_verify(deb, fields),
            "installed_version": fields["Version"], "architecture": fields["Architecture"]}


EVIDENCE_FILE = "package-evidence.json"


def download_only() -> dict[str, str]:
    """The fresh-root fetch mode: download the authenticated package into the current
    working directory and record its evidence; no system state is touched."""
    if not _disposable():
        raise SystemExit("engine_provisioning_refused: the download mode serves only the disposable "
                         "hosted job or its fresh distribution root")
    work = Path.cwd()
    deb, fields = download_authenticated_package(work)
    member = _member_digest(deb, ENGINE_MEMBER)
    evidence = {"deb": deb.name, "package": fields["Package"], "version": fields["Version"],
                "architecture": fields["Architecture"], "engine_member_sha256": member}
    (work / EVIDENCE_FILE).write_text(json.dumps(evidence))
    note("package-downloaded", **evidence)
    return evidence


def verify_only() -> dict[str, str]:
    """The fresh-root post-install verification: the installed engine of the fresh root
    must match the downloaded package evidence byte for byte, with the published trust
    shape (and the genuine stat item, path and mode reported on any rejection)."""
    if not _disposable():
        raise SystemExit("engine_provisioning_refused: the verify mode serves only the disposable "
                         "hosted job or its fresh distribution root")
    work = Path.cwd()
    try:
        evidence = json.loads((work / EVIDENCE_FILE).read_text())
    except (OSError, ValueError) as exc:
        raise fail(f"the package evidence {work / EVIDENCE_FILE} is missing or unreadable ({exc})") from None
    try:
        st = os.lstat(ENGINE_PATH)
    except OSError:
        raise fail("the installed engine binary is missing from the published layout") from None
    if not _trusted(st, stat.S_IFREG) or (st.st_mode & 0o777) != 0o755:
        raise fail(f"the installed engine is not a root-owned non-writable regular 0755 file: "
                   f"{_first_untrusted(ENGINE_PATH)}")
    if not _trusted_parents(ENGINE_PATH):
        raise fail(f"the engine does not sit in trusted root-owned parents: "
                   f"{_first_untrusted(ENGINE_PATH.parent)} (chain: {_trust_chain(ENGINE_PATH)})")
    version = run(["dpkg-query", "-W", "-f=${Version}", PACKAGE]).stdout.strip()
    if version != evidence.get("version"):
        raise fail(f"the dpkg database reports {PACKAGE} version {version}, not the installed "
                   f"package's {evidence.get('version')}")
    if _installed_digest() != evidence.get("engine_member_sha256"):
        raise fail("the installed engine bytes differ from the authenticated package member")
    note("engine-verified", path=str(ENGINE_PATH), sha256=evidence["engine_member_sha256"],
         installed_version=version, architecture=evidence["architecture"], deb=evidence["deb"])
    return {"engine_sha256": evidence["engine_member_sha256"], "installed_version": version,
            "architecture": evidence["architecture"]}


def main(argv: list[str]) -> int:
    if argv == ["--download-only"]:
        download_only()
        return 0
    if argv == ["--verify-only"]:
        verify_only()
        return 0
    if argv:
        raise SystemExit(f"engine_provisioning_failed: unknown arguments {argv}")
    metadata = provision()
    note("engine-provisioned", **metadata)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
