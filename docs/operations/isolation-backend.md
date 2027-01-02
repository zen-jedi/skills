# Isolation backend selection (Phase 12 F1) — operator guide

`scripts/lib/isolation.py` is the isolation-backend seam. Linux `bwrap` stays the default
everywhere; the only additional backend is an operator-selected rootless Podman/OCI backend
that covers **only the offline snapshot-observer role** (`findings._namespace_works`,
`findings._isolated`, which `project` uses for the records profile). The pinned
profile observers keep the frozen bwrap contracts and **refuse** an explicit OCI selection (`isolation_unavailable`) rather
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
  full subject argv, fixed environment, host-side `RLIMIT_FSIZE` output cap.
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
(`/snapshot`) and the observer program (`/reviewer.py`), and the fixed allowlisted subject environment only (`findings._ENV`
plus the Python determinism pins when that program runs) via `--env`. Nothing of the host
environment, no ambient secret and no daemon socket is passed into the container.

The podman **client** (not the subject) runs with a minimal owner environment — `PATH`,
`HOME`, `XDG_RUNTIME_DIR` — so it can find the owner's rootless storage; this client
environment is strictly separate from the allowlisted subject environment. No
`CONTAINERS_*` configuration variable is ever recognized, so no personal, host-owned or
arbitrary containers.conf/registries.d state can reach this client. A caller that wants
a disposable store (the CI qualification step) gives the client a fresh `HOME` instead:
the engine then keeps its normal per-user rootless store, config and cache under that
one throwaway HOME, unique to the job, with no runtime code inspecting any mktemp or
configuration convention.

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
  environment separation; refusal of explicit OCI selection by the profile observers.
- **Real-host evidence (CI qualification, Ubuntu 3.11 job):** the
  `Qualify the OCI isolation backend` CI step is split into two strictly separate halves.
  First, **fixture provisioning** — `scripts/ci/oci_isolation_fixture.py`, run only by that
  step and never by a test — preloads the *official* `python` image into the step's
  fresh disposable HOME (the engine's own per-user rootless store under that HOME,
  shared with the product client the tests launch, so both see the same store) at a verified immutable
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
- **Unsupported roles:** the pinned profile observers (`project check`'s bwrap-argv composition) — bwrap/Linux only; they
  refuse an explicit OCI selection.
- **Unmeasured platforms:** macOS is never a native verifier; a Darwin host may only be a
  client to a managed Linux VM. No macOS capability is claimed from any Linux smoke.

## System call filter of the bwrap launches

`isolation.run_bwrap` starts bwrap with `--seccomp` and a filter built by `isolation.seccomp_program`.
It covers every launch through `findings._isolated`.

- **Refused with `EPERM`:** `socket(AF_VSOCK, ...)`, which reaches the hypervisor from any network
  namespace; `io_uring_setup`, `io_uring_enter` and `io_uring_register`, which open sockets without
  the system calls a filter sees; and, on x86-64, every call in the x32 numbering.
- **Killed:** a program of a foreign ABI, such as a 32-bit one on x86-64.
- **Allowed on purpose:** `ptrace`. It reaches only processes of the same PID namespace, and
  LeakSanitizer needs it: refusing it fails a correct program built with AddressSanitizer.
- **Machines:** x86-64 and aarch64. Elsewhere the namespace runs without the filter, as before.
- **Profile observers:** the five `project check` profiles use `isolation.popen_bwrap` for every build
  and sample. Each launch inherits the filter pipe alongside its own JSON status descriptor. A filter
  failure never triggers an unfiltered retry. The records observer runs inside the existing snapshot
  namespace. The OCI backend keeps Podman's own profile.

### Profile observer upgrade

For the 2027-01-02 seccomp change, review the installed `scripts/lib/isolation.py` and the following
`profiles/<profile>/observer.py` files together. The shared launcher is part of the trusted installation.
The closed checker key sets stay unchanged. Only the `observer.py` value changes when upgrading from
`7b93a46`. These release digests are for comparison only. The authority's committed files remain decisive.

| Profile | New SHA-256 of `observer.py` |
|---|---|
| `browser-static-v1` | `eb59ac950f96843599c52094b3d40039aa4d5ee3e570715191d38083d04b49c1` |
| `cli-json-v1` | `a4d9670c23d046987f7944416201b3ff5f603e28675781aa9470ac495c780385` |
| `http-sqlite-v1` | `92fcaae963aa5fc952e9671733653044393a0f37cca1bf342ffd8045479f932b` |
| `python-library-v1` | `92fcaae963aa5fc952e9671733653044393a0f37cca1bf342ffd8045479f932b` |
| `queue-worker-v1` | `92fcaae963aa5fc952e9671733653044393a0f37cca1bf342ffd8045479f932b` |

For each installed profile, compare the remaining entries with the reviewed release before committing
the new digest in `project-approvals`. For CLI use `observer-pins.json` (2.0) and
`observer-pins.v2.1.json` (2.1). Other profiles use `observer-pins.<profile>.json` and
`observer-pins.<profile>.v2.1.json`. Keep each file's own schema and optional seed keys.
An old digest fails with `observer_pin_mismatch` (exit 5). Roll back the installation and the
corresponding authority commit together.

## Where the seam plugs in

`findings._namespace_works` and `findings._isolated` resolve their launch through
`isolation.snapshot_launch`; with the default backend both use the same bwrap argv (the
bind-faking double in `test_isolation_backend.py` still passes), started through `isolation.run_bwrap`.
`project_cli` checks the requested role before invoking the profile observer. Both launch paths share
the filter setup. Bounded capture, the fixed environment and status handling stay with the observer.

## Scoped commands

`sandbox-exec -- PROGRAM [ARG ...]` is the opt-in Linux implementation of [ADR 0001](../adr/0001-shell-writes.md).
Use a trusted LCB installation and a standalone checkout. Run `triage` under a committed policy.
Inspect `scope show` for the actual `allowed_paths`, including any inferred targets. Every entry must name a
whole existing directory in the form `src/**` produced by a directory target. A bare name can also denote a
file. Single files, mixed scopes, arbitrary globs and the repository root refuse the entire launch.
Do not widen a file approval to make it run.

The launcher compares the live scope with its Git record each time. An absent record, a stopped or replaced
scope, a custom Git hook directory, or a possible overlap with protected paths or locked tests stops the launch.
It checks policy at the pinned base and current HEAD and respects the locked-test pin.
It uses the fixed path components before the first wildcard to prove disjointness. A broad protection glob
can therefore rule out an entire directory, even when the protected file does not yet exist.
Use disjoint trees without links, special files, nested repositories or nested mounts. Avoid concurrent host
edits to the checkout or policy while the command runs. A scope change takes effect on the next launch.

Linux user namespaces and bwrap with `--bind-fd` and `--ro-bind-fd` are required. The repository appears at
`/repo` read-only, including Git metadata and LCB state. Only approved directories get writable mounts.
Editors can replace files inside them. Mount roots cannot be renamed. Use relative paths. The command starts
at the checkout root with system tools, a small fixed environment, closed input and an isolated network.
It inherits the caller's output streams. Host shell redirection outside the child is outside this boundary.
Pass a shell explicitly for pipelines or redirections inside the namespace. A launch error never retries on
the host. Once launched, the program supplies stdout, stderr and its exit status.

This limits writes for the requested process. It does not hide readable checkout data, roll back partial edits,
or wrap other commands in a host session. Keep the pretool hooks, Stop check
and CI guard. To stop using the mode, omit the explicit invocation and keep those checks in place.
