"""Provision the disposable OCI fixture for CI's `Qualify the OCI isolation backend` step.

What this is: the CI step's own provisioning helper, run only by that one step, before the
live scenario (`tests/oci_isolation_live_check.py`) runs. It preloads the official
``python`` image into the temporary per-process podman store the step already selected
via ``CONTAINERS_STORAGE_CONF`` — the same store the product's podman client will read —
using the supported ``name@sha256:<64 hex>`` immutable-digest pull syntax. No host
configuration is touched, nothing runs privileged, and the store is deleted with the
step's tempdir on exit.

Digest resolution (optional): by default the amd64 image-index digest is resolved live
from the public Docker Hub / registry APIs (anonymous pull-scope token only; the bearer
token is read into memory and never printed, logged or written anywhere). The step may
instead pass a literal ``--pin sha256:<64 hex>`` to skip the network entirely; a pinned
digest that no longer resolves locally is a hard failure, never a silent tag fallback.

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
_HEX64 = re.compile(r"^sha256:[0-9a-f]{64}$")


def _fetch(url: str, headers: dict[str, str] | None = None, accept: str | None = None,
           timeout: int = 30) -> object:
    h = dict(headers or {})
    if accept:
        h["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def resolve_amd64_digest() -> str:
    """The linux/amd64 image-index digest of the official ``python:3.11-slim-bookworm``
    tag, from the public registry APIs. Anonymous public pull-scope token only — no user
    credentials, no operator settings, and the token is never printed."""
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


def _podman(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["podman", *args], capture_output=True, text=True, check=False,
                          timeout=600)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--pin", help="literal sha256:<64 hex> digest to use instead of "
                                      "resolving it from the public registry API")
    args = parser.parse_args()
    if args.pin:
        if not _HEX64.match(args.pin):
            raise SystemExit(f"oci_isolation_fixture: --pin must match sha256:<64 hex>, "
                             f"got {args.pin!r}")
        digest = args.pin
    else:
        digest = resolve_amd64_digest()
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
