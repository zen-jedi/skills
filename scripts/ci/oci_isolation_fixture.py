"""Provision the disposable OCI fixture for CI's `Qualify the OCI isolation backend` step.

What this is: the CI step's own provisioning helper, run only by that one step, before the
live scenario (`tests/oci_isolation_live_check.py`) runs. It pulls the official
``python`` image into the engine's normal per-user rootless store under the step's
fresh disposable ``HOME`` — the same store the product's podman client reads, because
both run with that HOME — using the supported ``name@sha256:<64 hex>`` immutable-digest pull syntax. No host
configuration is touched, nothing runs privileged, and the store is deleted with the
step's tempdir on exit.

Reproducibility: the digest is the tracked, committed value in
``scripts/ci/oci_isolation_fixture_pin.json`` (one JSON object, kept next to this
script). CI never resolves a mutable tag: every hosted run pulls exactly the committed
digest until a reviewed source change updates the file. The pinned digest is the
linux/amd64 image manifest of the official ``python:3.11-slim-bookworm`` tag
(Python 3.11.18), verified against the anonymous public registry at pin time: the
manifest body's own sha256 equals the digest and the config blob reports
``os: linux`` / ``architecture: amd64`` (receipts kept out of tree). Because the pin is
committed, the initial pull is not offline — it still needs network access to the
public registry; what it guarantees is that the *same* bits are pulled every time.

Manual updates only: ``python scripts/ci/oci_isolation_fixture.py --update-pin``
re-resolves the current linux/amd64 digest for the tag from the public registry
(anonymous pull-scope token only; the bearer token is read into memory and never
printed, logged or written anywhere) and rewrites the pin file, printing the old and new
digest. It is the only tag lookup left in the tree; nothing in CI ever runs it, and its
result still needs a human to verify the new manifest and review the pin-file change.

What this is NOT: it is not part of the product. `scripts/lib/isolation.py` never pulls,
never provisions and never resolves digests — the product stays local-digest-only, with
``--pull=never`` and the operator (or this disposable CI step) responsible for the image
being present. The subject side of the qualification (the offline product paths under
test) lives in `tests/oci_isolation_live_check.py`; the two are intentionally separate
files so no provisioning code ever runs as part of a test.

stdlib-only (like everything under scripts/); Python 3.11 compatible.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.request

TAG = "3.11-slim-bookworm"
REPO = "library/python"
PIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "oci_isolation_fixture_pin.json")
_HEX64 = re.compile(r"^sha256:[0-9a-f]{64}$")


def _fetch(url: str, headers: dict[str, str] | None = None, accept: str | None = None,
           timeout: int = 30) -> object:
    h = dict(headers or {})
    if accept:
        h["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def resolve_amd64_digest() -> str:
    """The linux/amd64 image-manifest digest of the official ``python`` tag, from the
    public registry APIs. Anonymous public pull-scope token only — no user credentials,
    no operator settings, and the token is never printed. Manual-update path only."""
    token = _fetch(
        "https://auth.docker.io/token?service=registry.docker.io&"
        f"scope=repository:{REPO}:pull")["token"]
    manifest = _fetch(
        f"https://registry-1.docker.io/v2/{REPO}/manifests/{TAG}",
        headers={"Authorization": f"Bearer {token}"},
        accept="application/vnd.docker.distribution.manifest.list.v2+json, "
               "application/vnd.oci.image.index.v1+json")
    entries = manifest.get("manifests", [])
    matches = [e for e in entries
               if e.get("platform", {}).get("os") == "linux"
               and e.get("platform", {}).get("architecture") == "amd64"
               and not e.get("platform", {}).get("variant")]
    if len(matches) != 1:
        raise SystemExit(f"oci_isolation_fixture: expected exactly one linux/amd64 entry, "
                         f"got {len(matches)}")
    digest = matches[0]["digest"]
    if not _HEX64.match(digest):
        raise SystemExit(f"oci_isolation_fixture: non-digest amd64 entry {digest!r}")
    return digest


def load_pin() -> dict:
    """The committed pin file, format-checked: exactly the recorded digest and tag."""
    try:
        with open(PIN_FILE, encoding="utf-8") as f:
            pin = json.load(f)
    except (OSError, ValueError) as exc:
        raise SystemExit(
            f"oci_isolation_fixture: unreadable pin file {PIN_FILE!r}: {exc}"
        ) from exc
    if not isinstance(pin, dict) or set(pin) != {"digest", "tag", "repo"}:
        raise SystemExit(f"oci_isolation_fixture: pin file {PIN_FILE!r} must hold exactly "
                         "'digest', 'tag' and 'repo'")
    if not _HEX64.match(pin["digest"]):
        raise SystemExit(f"oci_isolation_fixture: pin digest must match sha256:<64 hex>, "
                         f"got {pin['digest']!r}")
    if pin["tag"] != TAG or pin["repo"] != REPO:
        raise SystemExit(f"oci_isolation_fixture: pin file names {pin['repo']!r}:{pin['tag']!r}, "
                         f"expected {REPO}:{TAG}")
    return pin


def _podman(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["podman", *args], capture_output=True, text=True, check=False,
                          timeout=600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--update-pin", action="store_true",
                        help="MANUAL UPDATE PATH ONLY (never in CI): re-resolve the current "
                             "linux/amd64 digest for the tag from the public registry and "
                             "rewrite the committed pin file for human review")
    args = parser.parse_args()
    if args.update_pin:
        new = resolve_amd64_digest()
        old = load_pin()["digest"]
        if new != old:
            with open(PIN_FILE, "w", encoding="utf-8") as f:
                json.dump({"digest": new, "tag": TAG, "repo": REPO}, f, indent=2)
                f.write("\n")
        print(f"old digest: {old}")
        print(f"new digest: {new}")
        return 0
    digest = load_pin()["digest"]
    reference = f"docker.io/{REPO}@{digest}"
    pull = _podman("pull", reference)
    if pull.returncode != 0:
        sys.stderr.write(pull.stderr or pull.stdout)
        raise SystemExit(f"oci_isolation_fixture: pull of {reference} failed "
                         f"(rc={pull.returncode})")
    # The pinned ref must actually resolve in the local store the product will read —
    # and the image's real interpreter must exist in the image: use the actual fixed
    # interpreter path, not a guessed one.
    inspect = _podman("image", "inspect", reference, "--format",
                      "{{.Config.Env}}|{{.Digest}}")
    if inspect.returncode != 0:
        sys.stderr.write(inspect.stderr or inspect.stdout)
        raise SystemExit(f"oci_isolation_fixture: pinned ref {reference} does not resolve "
                         "in the local store")
    if digest not in inspect.stdout:
        raise SystemExit("oci_isolation_fixture: local image digest mismatch")
    tool = os.environ.get("LCB_ISOLATION_TOOL", "/usr/local/bin/python3")
    probe = _podman("run", "--rm", "--pull=never", "--network=none", "--read-only",
                    "--cap-drop=ALL", "--entrypoint", tool, reference,
                    "-I", "-c", "import sys; sys.exit(0)")
    if probe.returncode != 0:
        sys.stderr.write(probe.stderr or probe.stdout)
        raise SystemExit(f"oci_isolation_fixture: {tool} is not a working interpreter "
                         f"inside {reference}")
    print(reference)
    return 0


if __name__ == "__main__":
    sys.exit(main())
