# Isolation backend selection (Phase 12 F1) — operator guide

`scripts/lib/isolation.py` is the isolation-backend seam. Linux `bwrap` stays the default
everywhere; the only additional backend is an operator-selected rootless Podman/OCI backend
that covers **only the offline snapshot-observer role** (`findings._namespace_works`,
`findings._isolated` — the `review check`/probe/observer family). Host verification
(`host_verify`, the P10.U6 private replay) and the pinned profile observers keep the frozen
bwrap contracts and **refuse** an explicit OCI selection (`isolation_unavailable`) rather
than run unisolated. No plan, agent or project manifest can choose a backend or an image.

## Owner environment variables

| Variable | Meaning | Default | Invalid value |
|---|---|---|---|
| `LCB_ISOLATION_BACKEND` | `bwrap` or `podman` | unset → `bwrap` | typed `isolation_unavailable` on every public path (never an uncaught error) |
| `LCB_ISOLATION_IMAGE` | strictly local, digest-pinned image `name@sha256:<64 hex>` | none (OCI backend refuses) | typed `isolation_unavailable`; a mutable tag is never used |
| `LCB_ISOLATION_TOOL` | absolute interpreter path inside the image | `/usr/bin/python3` | typed `isolation_unavailable` |

No pull, no provisioning, no installing ever happens: `podman run --pull=never`, and a
missing image, binary, rootless capability or a failing probe is a typed refusal. The image
must be preloaded into local rootless storage by the operator, out of band.

## Invocation shapes (per backend)

- **bwrap (default, unchanged):** `<bwrap options> -- <argv>` — the existing separator and
  full subject argv, fixed reviewer environment, host-side `RLIMIT_FSIZE` output cap.
- **OCI (operator-selected):** `podman run <all run options> <IMAGE> <subject args...>` —
  every run option strictly **before** the image (workdir, mounts, entrypoint, caps, cidfile),
  the subject's operands **after** it. There is **no** `--` separator and **no** second
  interpreter: the image's entrypoint is the pinned tool (`LCB_ISOLATION_TOOL`), the host
  interpreter name in the subject argv (its first token only) is dropped, and every other
  argument is passed through verbatim.

## Defense contract of the OCI backend

`--pull=never`, `--network=none`, `--read-only`, `--cap-drop=ALL`,
`--security-opt no-new-privileges`, `--pids-limit 512`, CPU quota (one core), a bounded
tmpfs `/tmp` (64 MiB, noexec), immutable `readonly` bind mounts for the snapshot
(`/snapshot`), reviewer (`/reviewer.py`), helper (`/probe_helper.py`) and sampler
(`/boundaries.py`), and the fixed allowlisted subject environment only (`findings._ENV`
plus the Python determinism pins when a reviewer runs) via `--env`. Nothing of the host
environment, no ambient secret and no daemon socket is passed into the container.

The podman **client** (not the subject) runs with a minimal owner environment — `PATH`,
`HOME`, `XDG_RUNTIME_DIR` — so it can find the owner's rootless storage; this client
environment is strictly separate from the allowlisted subject environment. Exactly one
addition is recognized: `CONTAINERS_STORAGE_CONF` (with `CONTAINERS_REGISTRIES_CONF`
from the same directory) passes through only when it names a per-job disposable store —
a storage.conf whose own `graphroot`/`runroot` live under its parent `mktemp -d`
directory. That is how the CI qualification step shares its throwaway rootless store
with the product's client without exposing any personal configuration or relaxing any
security control; every other value is dropped, exactly as before.

## Pre-flight checks (fail-closed, before any subject runs)

1. **Rootless verification:** a bounded `podman info --format json` must report the
   engine rootless. Both published representations are explicitly supported:
   `host.security.rootless` (the current shape, documented by the ubuntu24 native
   podman 5.x CLI's own `podman info --format json` example — `host.rootless` was
   removed in Podman 5) and the legacy `host.rootless` (pre-5 engines). Missing (neither
   key), false, inconsistent (both present) or malformed types (non-dict host/security,
   non-boolean values) are refusals: a rootful, unknown or unreachable engine is the
   typed `isolation_unavailable`; rootlessness is never guessed from UID.
2. **Interpreter probe:** the actual pinned interpreter runs harmlessly — the tool is the
   `--entrypoint` and only the operands `-I -S -c pass` follow the image — inside the fully
   restricted container. Probe and subject launches are built by one shared argv builder
   (`_run_argv`), so the interpreter is never also passed as an operand (the historic
   defect: Python was asked to execute its own interpreter file). Any failure is the typed
   `isolation_unavailable`.
3. **Contract check:** the snapshot-observer argv must be a Python-family interpreter
   (`python3`, `python3.N`, or a path ending in one). Anything else is
   `unsupported_isolation_request` — the backend supports only what it implements.

## Runtime finiteness and cleanup

The caller's host-side supervision (the existing `subprocess.run(..., timeout=...)` budget)
still bounds every subject run. `podman run` has no engine run-time timeout, so no such
promise is made: instead every OCI run gets `--cidfile`, and the seam removes **exactly that
one container** — `podman rm -f -t 0 <CID>`, a single exact 64-hex ID, never `--all`, never
a name, never a glob — in a `finally` block, bounded in time. A killed client therefore
leaves at most its own recorded container, which the next exact-CID cleanup or the operator
can remove; no wide removal is ever performed.

## Supported vs unsupported vs unmeasured (published exactly)

- **Supported (implemented and unit-tested deterministically):** backend selection and typed
  refusals; digest-pin enforcement; the defensive run-option set and ordering; the two
  invocation shapes; rootless verification logic; exact-CID cleanup; the client/subject
  environment separation; refusal of explicit OCI selection by host verification and the
  profile observers.
- **Real-host evidence (CI qualification, Ubuntu 3.11 job):** the
  `Qualify the OCI isolation backend` CI step is split into two strictly separate halves.
  First, **fixture provisioning** — `scripts/ci/oci_isolation_fixture.py`, run only by that
  step and never by a test — preloads the *official* `python` image into the step's
  temporary per-process podman store (`CONTAINERS_STORAGE_CONF`, inherited by the product
  client the tests launch, so both see the same store) at a verified immutable
  `name@sha256:<64 hex>` digest: the amd64 image-index digest is resolved live from the
  public Docker Hub registry API (anonymous pull-scope token, read into memory and never
  printed; or `--pin` for a fully offline literal), then pulled with the supported
  digest-reference syntax, and the script verifies the pinned ref resolves locally and the
  image's fixed interpreter (`/usr/local/bin/python3`) actually runs. No host
  configuration is changed, nothing is privileged, the store is deleted with the step's
  tempdir, and the product itself still never pulls or resolves anything. Second, the
  **offline subject** — `tests/oci_isolation_live_check.py`, deliberately not named
  `test_*.py` so ordinary collection (the local Stop hook, `pytest tests`, the CI `Test`
  step) never collects it — is invoked by exact path only by that step: a real observer
  computation through the exact product paths (`snapshot_launch` →
  `findings._isolated`, `--pull=never`), a wrong-result negative control (the container's
  43 is reported verbatim, proving the positive control measures the container) and a
  failing-subject negative control (its exit code 3 is surfaced). The file contains no
  skip path, so the step cannot go green without a genuinely successful constrained
  Podman calculation on the qualified runner. Outside that step nothing local can run it
  green: a bare host without rootless Podman (or without user namespaces at all) fails
  the same checks with the exact missing prerequisite — an honest red, never a
  manufactured or skipped green.
- **Unsupported roles:** host verification, the P10.U6 private replay, and the pinned
  profile observers (`project check`'s bwrap-argv composition) — bwrap/Linux only; they
  refuse an explicit OCI selection.
- **Unmeasured platforms:** macOS is never a native verifier; a Darwin host may only be a
  client to a managed Linux VM. No macOS capability is claimed from any Linux smoke.

## Where the seam plugs in

`findings._namespace_works` and `findings._isolated` resolve their launch through
`isolation.snapshot_launch`; with the default backend both produce byte-identical bwrap
argv and behavior (the frozen `test_probe_stream.py` bind-faking double still passes).
`host_verify._host_namespace` and `project_cli.check` call `isolation.assert_supported_role`
first. `verify_budget.run_bounded`, `_allowed_env`/`_ENV` contents and the profile observer
files are untouched (no pin event).
