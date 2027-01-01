# `scripts/ci/` — CI checks and qualification drivers

Not part of the product (`scripts/lcb.py` never imports from here; `validate` does not
treat it as a command). One purpose only: drive checks and live qualification steps of
`.github/workflows/ci.yml` and `.github/workflows/f12-browser.yml` that need more
than a few lines of shell. Everything here is run only by the named CI step that
calls it, in the disposable runner environment.

- The Ground step runs `ground --check-links --diff HEAD..HEAD` over the maintained
  documents, including the follow-up log. This checks every reference even on a
  source-only change. A Python pytest node ID resolves to its static definition,
  without collecting or running parameter cases. Bare shell paths starting with
  `$VAR/` or `~/` are runtime templates. Explicit links and symbol citations still
  require a repository target. For frozen text that names an offline artifact,
  `[archive:path]` must point to a local `<commit>/SHA256SUMS` with exactly one
  matching record. This checks the citation. Verifying the original bytes still
  requires the archive.
- `check_ground_diff.py` runs `ground --diff` on the target revision. If a file is
  missing, it checks the same document at the base with the same parser. A new
  path, an extra occurrence on another line, or a missing reference copied to
  another document fails CI. Moving a line within a document keeps its count.
  A name removed from `tests/` is not looked up in the documents, because short helper
  names there match ordinary words.
- `pytest_results.py` — the Test step loads this optional pytest plugin on both
  Python versions. The controller records per-phase outcomes, durations, worker
  IDs and skip or xfail reasons in a seven-day JSON artifact. It omits captured
  output and tracebacks.

- `compare_pytest_results.py` — Compare serial and xdist evidence runs a fixed
  sample twice on each interpreter, with separate homes. Require the same test IDs,
  phases, outcomes and skip or xfail reasons. Timing and worker assignment can vary.
  The companion `tests/scenarios/compare_execution.py` requires a nonzero count of
  call events that agrees with the product's JUnit count. Both XML files stay in
  the temporary directory and are removed with the sample.
  The grounding controls compare cold and indexed reports, count file reads and
  symbol parses, exercise eviction and change a transitive input between calls.
  A match covers this sample only. The full Test job remains required.

- `check_imports.py` — Review library import boundaries parses the flat library
  without executing it. Exit 1 flags a dependency cycle or a new direct
  dependency outside the listed foundational boundaries. Exit 2 indicates missing
  or unreadable input. The cycle check includes function-local imports,
  even when the dependency is allowed inside a function. Conditional imports are
  conservative and dynamic loads are outside the analysis. The review step remains
  advisory. The unit suite requires the actual library graph to be acyclic.

- `check_repo_budgets.py` — the Validate step checks this repository's README
  headroom and guard line limit before running qualifications. It consumes the
  strict validation report and leaves the public validator's ceiling unchanged.
- `oci_isolation_fixture.py` — preloads the official `python` image at the verified
  immutable digest committed in `oci_isolation_fixture_pin.json` into the step's
  temporary per-process podman store, then prints the `name@sha256:...` reference the
  live scenario consumes. CI never resolves a mutable tag: every run uses the committed
  digest until a reviewed source change updates the pin file (manual path:
  `--update-pin`, which is never run by CI). The committed pin does not make the pull
  offline — it still needs the public registry; it fixes *which* bits are pulled. See
  the module docstring.
- `deploy_identity_fixture.py` — provisions the disposable three-identity fixture for
  CI's `Qualify F6 deployment identity` step: two throwaway system accounts (install
  owner, authority owner) owning fixture paths only, distinct from the runner's executor
  account, with the authority role committing the observer pins (matching, or the
  known-wrong digest via `--wrong-pins`). Sequencing: the authority directory
  itself is created provisioning-side (`sudo install -d`) directly owned by its
  intended role, before that role writes to it, because after the packed
  installation moves under the install-owner the executor must never again write
  inside either protected zone (an executor-side `mkdir` there fails with
  PermissionError on the hosted runner, and widening zone permissions is never
  the fix). `--overlay` gives the install-owner both
  protected zones — the same-account control (the pins are then also committed *as* the
  install-owner, so the sharing is genuine). Least-privilege and runner-side only: no
  existing account is modified (an unrelated pre-existing role of a fixture name is
  refused; only this fixture's own least-privilege-shaped roles are reused between the
  positive and overlay fixtures), nothing is granted outside the fixture directory, no
  host configuration is touched, and no account is ever deleted — the ephemeral job VM's
  own teardown removes the roles it created. The subject side is
  `tests/deploy_identity_live_check.py`; provisioning and subject stay separate files.
- `f12_browser_gh.py`, `f12_provision_chrome.py`, `f12_browser_node.py` — the F12
  `browser-static-v1` qualification run by `.github/workflows/f12-browser.yml` and its
  CI-only engine package provisioning step (`f12_browser_node.py` is the runner-side node
  probe). See the F12 paragraphs below for the real route, controls and provisioning flow.
- `found_by.py` — the one exception here: no CI step runs it. Run by hand, it reads
  `git log` and prints the share of fix commits that carry a `Found-by` trailer, by
  value. See [the trailer reference](../../docs/found-by.md). It only reports and
  never fails a job.

The F12 qualification route (`f12_browser_gh.py`, provisioned by
`f12_provision_chrome.py`) runs in `.github/workflows/f12-browser.yml` (an ordinary pull_request/push
job on `ubuntu-22.04`): it pins the runner's packaged official Chrome ELF for that job (`<runner-root>/etc/lcb/browser-engine.json`,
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
