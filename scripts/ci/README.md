# scripts/ci

Hosted CI helpers. `f12_provision_chrome.py` is the CI-only engine package provisioning step of
the same workflow (see its paragraph below). `f12_browser_gh.py` is the F12 `browser-static-v1`
qualification run by `.github/workflows/f12-browser.yml` (an ordinary pull_request/push job on
`ubuntu-22.04`):
it pins the runner's packaged official Chrome ELF job-locally (`/etc/lcb/browser-engine.json`,
digest-verified), then drives the real product route — a benign authored static page — through
`project check` for the positive case, the same external comparator for a deliberately wrong
expected DOM (which must go red), a tampered pin (typed `engine_unavailable`), and the public
`spec-check`/`init`/`check` route: an approved `project init` on a fresh target publishes the
documented red baseline (`initialized=true`, `status=red`, nonzero exit 3), the authored fixture
replaces only the generated stub entrypoint, the packed comparator goes green on that commit, and
the genuinely generated public test then passes on the real engine. That public test runs on the
normal public host path — deliberately a different consumer interface from `project check` (which
keeps its unchanged product bwrap mount isolation): the vendored driver resolves the public host
engine path itself through the ONE shared engine contract, with no bwrap namespace, no widened
mounts, no copied trust source and no ownership spoofing. The only isolation is a private
network-only namespace on the disposable tester (`sudo unshare --net`, loopback up) that
immediately drops to the original numeric nonroot UID/GID before any Python, test or Chrome
runs, with an empty temporary HOME, a closed credential-free environment, and the runner's own
structured counts (tests > 0 and zero skips/failures/errors — a synthetic skip or failed result
is rejected).
The subject runs in the observer's own bwrap namespace with a sanitized environment; the
engine keeps its own process sandbox (no `--no-sandbox` or other security-relaxing flags,
no host security change), and every artifact is disposable and job-local.

The authored fixture is an explicit canonical `HTML_ROOT` element plus the external doctype, and the
expected DOM digest is the SHA-256 of those authored root bytes — computed in the script from the
authorship alone, never copied from a driver run, a model or any observed output. The negative
controls are a wrong title, a known-wrong DOM digest (right title and selector values, deliberately
wrong digest) and a tampered engine pin (typed `engine_unavailable`).

An untrusted stock engine candidate is never executed, not even for `--version`, before the
provenance precheck (root-owned regular executable plus every parent component, none
group/other-writable) accepts it, and the ELF magic is checked with a bounded 4-byte read,
never a whole-file read; the actual version is recorded only after the engine is trusted. A
prequalified trusted guest keeps its stock installed binary with no installation.

The GHA stock image preinstalls Chrome with an untrusted mode (measured: the early spec diagnostic
is exactly `engine_writable`), which the shared product trust checks correctly reject; the bytes of
an initially writable host binary are never trusted, never chmod'd into trust and never legitimized
by a same-version reinstall. On the disposable hosted job only, a small CI-only helper —
`scripts/ci/f12_provision_chrome.py`, run by the workflow as its own explicit step before the
qualification — keeps one transparent flow with real inputs and exit checks: in a single temporary
directory it writes a dedicated sources.list naming only the official HTTPS
`https://dl.google.com/linux/chrome/deb/` repository (`stable main`, amd64), `signed-by` a private keyring holding exactly the verified
current Google primary `EB4C1BFD4F042F6DDDCCEC917721F63BD38B4796`: the helper fetches Google's
official HTTPS `https://dl.google.com/linux/linux_signing_key.pub` material, imports it into a
scratch GPG home and exports only the single key whose full fingerprint equals the pinned
primary into the keyring that `signed-by` names — no fingerprint selector and no unspecified
preinstalled system keyring is required or trusted, so the one-primary keyring itself is the
whole verification authority (apt's canonical signed-by check then accepts the pinned primary
and any package-signing subkey it certifies, nothing else), and a fetch or fingerprint mismatch
fails closed (this is not an entry added to any system source list).
With exactly that list, empty sourceparts (`Dir::Etc::sourceparts=-`), private lists and cache
and a scratch status file, the unprivileged `apt-get update` and
`apt-get download google-chrome-stable` run against the official repository alone, the download
with its working directory set to the private temporary directory so the authenticated .deb lands
precisely there: apt's
signature verification of the repository metadata, and the file hash it carries, are the
transport authentication, and a nonzero exit of either step is fatal. Exactly one `.deb` must
result, and `dpkg-deb` must report the exact package name, architecture and version. The exact
`./opt/google/chrome/chrome` member is then streamed from `dpkg-deb --fsys-tarfile` through
tarfile (stream mode, bounded memory) into SHA-256 — the digest of the authenticated package's
own engine bytes — before any installation. `sudo -n dpkg --install <absolute .deb>` installs
exactly that named file (dpkg always reinstalls the named file even at the same version; the
runner already has Chrome's stock dependencies). The
installed engine is then checked unprivileged — regular root-owned 0755 file with trusted
ancestors, its streamed SHA-256 exactly equal to the package member digest, and the recorded dpkg
version equal to the package's — and any difference is rejected: no chmod-into-trust, no relying
on a self-computed hash alone or on global apt policy. On any other host the
helper refuses with a typed `engine_provisioning_refused` error: the installation never happens
on a workstation, no direct unauthenticated installer is downloaded, and the Chrome sandbox is
never disabled. A supplied prequalified guest never reaches provisioning at all: the
qualification helper calls it only when the stock engine fails the unprivileged trust precheck,
so a trusted guest runs unchanged with no apt involved.

Local boundary: the script needs write access to `/etc/lcb` (job-local sudo on the runner) and a runner
whose kernel allows Chrome's own user-namespace sandbox inside bwrap (ubuntu-22.04's stock image; this
host restricts nested user namespaces, so the engine correctly reports unavailable and the script fails
closed). Everything up to that boundary — engine resolution and digest, pin verification through the real
observer bytes (positive and tampered), spec validation, authority provisioning and signing, the real
driver render matching the authored ground-truth digest on the real Chrome, and the generated public
test bytes — is exercised locally by the repository's own tests.
