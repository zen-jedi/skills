# scripts/ci

Hosted CI helpers. `f12_browser_gh.py` is the F12 `browser-static-v1` qualification run by
`.github/workflows/f12-browser.yml` (an ordinary pull_request/push job on `ubuntu-22.04`):
it pins the runner's packaged official Chrome ELF job-locally (`/etc/lcb/browser-engine.json`,
digest-verified), then drives the real product route — a benign authored static page — through
`project check` for the positive case, the same external comparator for a deliberately wrong
expected DOM (which must go red), a tampered pin (typed `engine_unavailable`), and the public
`spec-check`/`init`/`check` route with the generated public test passing on the real engine.
The subject runs in the observer's own bwrap namespace with a sanitized environment; the
engine keeps its own process sandbox (no `--no-sandbox` or other security-relaxing flags,
no host security change), and every artifact is disposable and job-local.

Local boundary: the script needs write access to `/etc/lcb` (job-local sudo on the runner) and a runner
whose kernel allows Chrome's own user-namespace sandbox inside bwrap (ubuntu-22.04's stock image; this
host restricts nested user namespaces, so the engine correctly reports unavailable and the script fails
closed). Everything up to that boundary — engine resolution and digest, pin verification through the real
observer bytes (positive and tampered), spec validation, authority provisioning and signing, the real
driver render matching the authored ground-truth digest on the real Chrome, and the generated public
test bytes — is exercised locally by the repository's own tests.
