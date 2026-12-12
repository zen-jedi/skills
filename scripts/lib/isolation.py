"""The isolation-backend seam for offline snapshot observers (Phase 12 F1).

Linux `bwrap` stays the default everywhere. This module adds one operator-selected
rootless Podman/OCI backend for the snapshot-observer role only, and makes the roles
that must keep the frozen bwrap contracts refuse that selection explicitly.

Owner environment only (never a plan, agent or project manifest) selects the backend:

- `LCB_ISOLATION_BACKEND`: unset/``/`bwrap` (default) or `podman`.
- `LCB_ISOLATION_IMAGE`: a strictly local, digest-pinned image reference
  (`name@sha256:<64 hex>`). A mutable tag is refused. No pull ever happens
  (`--pull=never`); a missing image is a typed refusal.
- `LCB_ISOLATION_TOOL`: the absolute interpreter path inside the image
  (default `/usr/bin/python3`), carried through, never resolved on the host.

Invocation shapes, per backend:

- bwrap: `<options...> -- <argv>` — the existing separator and argv, unchanged.
- OCI: `podman <run options...> <IMAGE> <args...>` — every run option (workdir,
  mounts, entrypoint, enforced timeout, caps) comes before IMAGE, the subject's
  operands come after it; there is no `--` separator and no second interpreter:
  the entrypoint is the pinned tool and the subject argv's flags/paths follow it
  verbatim (only its first token is dropped, never every occurrence of it).

Unsupported roles (host verification, profile observers) refuse an explicit `podman`
selection with the existing typed `isolation_unavailable`; nothing runs unisolated.
Full operator documentation: `docs/operations/isolation-backend.md`.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

BWRAP = "bwrap"
PODMAN = "podman"

BACKEND_ENV = "LCB_ISOLATION_BACKEND"
IMAGE_ENV = "LCB_ISOLATION_IMAGE"
TOOL_ENV = "LCB_ISOLATION_TOOL"

DEFAULT_TOOL = "/usr/bin/python3"

# The snapshot-observer family runs its reviewer/probe as a Python-family interpreter; the
# OCI backend supports exactly that contract. Anything else is a typed refusal, never a guess.
_PYTHON_NAME = re.compile(r"^[A-Za-z0-9._-]*python3(\.\d+)?$")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")

# How long the pre-flight checks may take: bounded, host-side, before any subject runs.
_PROBE_TIMEOUT = 30
_INFO_TIMEOUT = 10
_CLEANUP_TIMEOUT = 10


def selected_backend():
    """The backend named by the owner's environment: `bwrap` unless `LCB_ISOLATION_BACKEND=podman`.
    An invalid value is `None`, which every public path maps to the typed refusal."""
    value = os.environ.get(BACKEND_ENV, "").strip()
    if value in ("", BWRAP):
        return BWRAP
    if value == PODMAN:
        return PODMAN
    return None


def _operator_error(variable, value, expected):
    return f"invalid {variable} {value!r}: expected {expected}"


def image_reference():
    """The operator-selected OCI image reference, or None. Digest-pinned only: a mutable
    tag (or any reference without `@sha256:<64 hex>`) is None, never silently used."""
    value = os.environ.get(IMAGE_ENV, "").strip()
    if not value:
        return None
    base, _, digest = value.rpartition("@")
    if not base or not digest.startswith("sha256:") or not _HEX64.match(digest[7:]) or "@" in base:
        return None
    return value


def tool_path():
    """The interpreter path inside the pinned image, or None when invalid (never resolved on the host)."""
    value = os.environ.get(TOOL_ENV, "").strip()
    if not value:
        return DEFAULT_TOOL
    if not value.startswith("/") or ".." in value.split("/") or "\0" in value:
        return None
    return value


def _podman_binary():
    from .git_ops import system_binary

    return system_binary(PODMAN)


def _client_env():
    """The owner/client environment the podman client itself needs to find its rootless
    storage: HOME and XDG_RUNTIME_DIR from the invoking owner's session, and nothing else.
    This is lcb's own client launch environment, entirely separate from the allowlisted
    subject environment that reaches the container via `--env`."""
    keys = ("PATH", "HOME", "XDG_RUNTIME_DIR")
    # `CONTAINERS_STORAGE_CONF` passes through unchanged only when it points at a
    # per-job disposable store (a mktemp -d child whose storage.conf itself pins
    # graphroot/runroot under the same directory); `CONTAINERS_REGISTRIES_CONF` only
    # when it lives in that same disposable directory. That is how CI's fixture step
    # shares its store with the product's client without ever exposing the owner's
    # personal containers.conf/registries.d state or relaxing any security control.
    # Any other value (unset, or pointing outside such a directory) is dropped as before.
    storage = os.environ.get("CONTAINERS_STORAGE_CONF", "")
    if storage and _disposable_store(storage):
        keys = keys + ("CONTAINERS_STORAGE_CONF",)
        store_dir = str(Path(storage).resolve().parent)
        registries = os.environ.get("CONTAINERS_REGISTRIES_CONF", "")
        if registries and str(Path(registries).resolve().parent) == store_dir:
            keys = keys + ("CONTAINERS_REGISTRIES_CONF",)
    env = {k: os.environ[k] for k in keys if os.environ.get(k)}
    env.setdefault("PATH", "/usr/bin:/bin")
    return env


def _disposable_store(conf_path):
    """Whether a `CONTAINERS_STORAGE_CONF` value is a per-job disposable store: an
    existing file whose own `graphroot`/`runroot` live under the file's parent
    directory (the step's `mktemp -d`), so the product's client and the fixture share
    exactly that throwaway rootless store. Anything else is refused: no personal,
    default or host-owned store is ever inherited."""
    try:
        text = Path(conf_path).read_text(encoding="utf-8")
        parent = Path(conf_path).resolve().parent
    except (OSError, ValueError):
        return False
    roots = []
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip() in ("graphroot", "runroot"):
            roots.append(Path(value.strip().strip('"')))
    if len(roots) != 2:
        return False
    for root in roots:
        try:
            root.relative_to(parent)
        except ValueError:
            return False
    return True


def _run(command, timeout, env, stdin_devnull=True, capture=True):
    return subprocess.run(
        command,
        stdin=subprocess.DEVNULL if stdin_devnull else None,
        capture_output=capture,
        timeout=timeout,
        env=env,
        check=False,
    )


def podman_is_rootless(podman):
    """Whether the local podman client is actually rootless: a bounded `podman info`
    whose JSON reports `host.rootless` true. Rootful, unknown or unreachable is False
    (typed unavailable on the public paths); nothing is guessed from UID alone."""
    info = podman_info(podman)
    if info is None:
        return False
    host = info.get("host")
    if not isinstance(host, dict):
        return False
    security = host.get("security")
    legacy = host.get("rootless")
    if security is not None and legacy is not None:
        return False  # inconsistent shape: both representations present is malformed
    if security is not None:
        if not isinstance(security, dict):
            return False
        value = security.get("rootless")
    elif legacy is not None:
        value = legacy
    else:
        return False  # missing: neither representation reported rootlessness
    return value is True  # false or a malformed non-boolean type is not rootless


def podman_info(podman):
    """The parsed JSON of a bounded `podman info --format json`, or None on any failure.
    Never guesses: a nonzero exit, a timeout, or unparsable output is None."""
    try:
        info = _run([podman, "info", "--format", "json"], _INFO_TIMEOUT, _client_env())
    except (OSError, subprocess.SubprocessError):
        return None
    if info.returncode:
        return None
    try:
        import json

        parsed = json.loads(info.stdout)
    except (ValueError, RecursionError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _run_options(image, tool, env, cidfile):
    """Every `podman run` option, all before IMAGE: no network, read-only root, no caps,
    no-new-privileges, bounded pids and CPU, immutable ro binds, bounded tmpfs, the fixed
    allowlisted subject environment only, the pinned in-image interpreter as entrypoint, and
    a `--cidfile` for exact-CID cleanup. Operands (the subject's arguments) follow the image;
    there is no `--` separator and no second interpreter. Runtime finiteness is the caller's
    bounded supervision plus this seam's exact-CID `rm -f -t 0` in `finally` (no engine
    run-time timeout is claimed: `podman run` has none)."""
    return [
        "run",
        "--rm",
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt", "no-new-privileges",
        "--pids-limit", "512",
        "--cpu-period", "100000",
        "--cpu-quota", "100000",
        "--tmpfs", "/tmp:rw,size=64m,noexec",
        *(arg for key, value in sorted(env.items()) for arg in ("--env", f"{key}={value}")),
        "--entrypoint", tool,
        "--workdir", "/snapshot",
        *("--cidfile", str(cidfile)),
        image,
    ]


def _run_argv(image, tool, env, mounts, cidfile, operands):
    """The one argv builder for every `podman run` this seam launches — the pre-flight
    probe and the subject run share it. Every run option and every mount strictly
    precedes IMAGE; only the subject's operands follow it. The interpreter is the
    `--entrypoint`, never an operand: the pinned tool must not be executed *by itself*."""
    return [*_run_options(image, tool, env, cidfile)[:-1], *mounts, image, *operands]


def _mounts(source, reviewer, helper, sampler):
    binds = [(str(source), "/snapshot")]
    if reviewer:
        binds.append((str(reviewer), "/reviewer.py"))
    if helper:
        binds.append((str(helper), "/probe_helper.py"))
    if sampler:
        binds.append((str(sampler), "/boundaries.py"))
    return [arg for host, inside in binds for arg in ("--mount", f"type=bind,source={host},target={inside},readonly,ro")]


def _interpreter_probe(podman, image, tool, env, mounts, cidfile):
    """Probe the actual pinned interpreter, harmlessly, before any subject runs:
    the entrypoint is the tool (as in every launch this seam builds) and only the
    operands `-I -S -c pass` follow the image, in the fully restricted container."""
    argv = _run_argv(image, tool, env, mounts, cidfile, ["-I", "-S", "-c", "pass"])
    try:
        probe = _run([podman, *argv], _PROBE_TIMEOUT, _client_env())
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def _cleanup(podman, cidfile):
    """Remove exactly the container this seam started, by the CID its own `--cidfile`
    records. No wide `rm`, no `--all`, no globbing: a single exact ID, bounded in time,
    and errors are ignored (the engine timeout and `--rm` are the primary guarantees)."""
    try:
        cid = cidfile.read_text(encoding="utf-8").strip()
    except OSError:
        return
    if not re.fullmatch(r"[0-9a-f]{64}", cid):
        return
    try:
        _run([podman, "rm", "-f", "-t", "0", cid], _CLEANUP_TIMEOUT, _client_env())
    except (OSError, subprocess.SubprocessError):
        pass


def client_diagnostics():
    """A sanitized snapshot of the qualified client environment, for reporting only,
    before any check runs: rootless state, the published info `shape` actually seen
    (`security` for the current host.security.rootless field, `legacy` for the
    pre-Podman-5 host.rootless one, `none` when neither), the engine version, and
    whether a per-job fixture store is present. No paths, no credentials, no other
    environment values: it never substitutes for the actual qualification checks."""
    podman = _podman_binary()
    out = {"podman_present": podman is not None, "rootless": False, "shape": "none",
           "engine_version": None, "per_job_fixture_store": False}
    if not podman:
        return out
    info = podman_info(podman)
    if isinstance(info, dict):
        host = info.get("host")
        if isinstance(host, dict):
            security = host.get("security")
            legacy = host.get("rootless")
            if isinstance(security, dict) and legacy is None:
                out["shape"] = "security"
                out["rootless"] = security.get("rootless") is True
            elif legacy is not None and security is None:
                out["shape"] = "legacy"
                out["rootless"] = legacy is True
    version = _run([podman, "version", "--format", "{{.Client.Version}}"], _INFO_TIMEOUT,
                   _client_env())
    if not version.returncode:
        raw = version.stdout
        version_text = raw.decode("utf-8", "replace").strip() if isinstance(raw, bytes) else (raw or "").strip()
        out["engine_version"] = version_text or None
    out["per_job_fixture_store"] = _disposable_store(os.environ.get("CONTAINERS_STORAGE_CONF", ""))
    return out


def snapshot_launch(source, argv, timeout, *, reviewer=None, helper=None, sampler=None):
    """Resolve the backend for one snapshot-observer launch.

    Returns `(command, reason)` where `command` is a complete launch argv to run with
    `subprocess.run` — for bwrap the existing `<options> -- <argv>` shape, for OCI a
    `podman run <options> IMAGE <args>` shape with the pinned interpreter entrypoint and
    the subject's arguments after the image (its first token dropped, the rest verbatim).
    `reason` is a typed refusal string, or None on success:
    `isolation_unavailable` for invalid operator values, a missing binary, image,
    rootless capability, or a failing probe; `unsupported_isolation_request` when the
    requested interpreter contract is not one this backend implements. On success the
    caller must run `command` under its own bounded supervision; this seam guarantees
    engine-enforced container timeout plus exact-CID cleanup of its own probe runs."""
    from .findings import _ENV

    if selected_backend() == BWRAP:
        from .findings import _bwrap_command

        return _bwrap_command(source, reviewer=reviewer, helper=helper, sampler=sampler), None
    if selected_backend() is None:
        return None, "isolation_unavailable"
    if not argv or not _PYTHON_NAME.match(os.path.basename(argv[0])):
        return None, "unsupported_isolation_request"
    tool = tool_path()
    image = image_reference()
    podman = _podman_binary()
    if tool is None or image is None or podman is None:
        return None, "isolation_unavailable"
    if not podman_is_rootless(podman):
        return None, "isolation_unavailable"
    subject_env = dict(_ENV)
    if reviewer:
        subject_env.update(PYTHONHASHSEED="0", OPENBLAS_NUM_THREADS="1", OMP_NUM_THREADS="1", MKL_NUM_THREADS="1")
    with tempfile.TemporaryDirectory(prefix="lcb-oci-probe-") as probe_dir:
        cidfile = Path(probe_dir) / "probe.cid"
        try:
            ready = _interpreter_probe(
                podman, image, tool, subject_env, _mounts(source, reviewer, helper, sampler), cidfile)
        finally:
            _cleanup(podman, cidfile)
        if not ready:
            return None, "isolation_unavailable"
    # The subject run: same defensive options, the subject's arguments after the image
    # (its first token, the host interpreter name, dropped — the entrypoint is the tool),
    # with the CID captured for exact cleanup when the caller's supervision ends the run.
    return _Launch(podman, image, tool, subject_env, _mounts(source, reviewer, helper, sampler), argv[1:]), None


class _Launch:
    """A prepared OCI subject launch: builds the exact argv and cleans up exactly its own
    container. The subject's arguments follow the image verbatim (only argv[0], the host
    interpreter name, is dropped: the image's entrypoint is the pinned tool)."""

    def __init__(self, podman, image, tool, env, mounts, args):
        self.podman, self.image, self.tool = podman, image, tool
        self.env, self.mounts, self.args = env, mounts, args
        self._cidfile = None
        self._dir = None

    def argv(self, cidfile):
        # The same unified builder as the probe: mounts before IMAGE, operands after it.
        return [self.podman, *_run_argv(self.image, self.tool, self.env, self.mounts, cidfile, self.args)]

    @property
    def cidfile(self):
        return self._cidfile

    def cleanup(self):
        if self._cidfile is not None:
            _cleanup(self.podman, self._cidfile)

    def __enter__(self):
        self._dir = tempfile.mkdtemp(prefix="lcb-oci-subject-")
        self._cidfile = Path(self._dir) / "subject.cid"
        return self

    def __exit__(self, *exc):
        import shutil

        self.cleanup()
        if self._dir:
            shutil.rmtree(self._dir, ignore_errors=True)
            self._dir = None



def assert_supported_role(role):
    """Refuse an explicit operator OCI selection for roles the backend does not implement.

    Host verification and the profile observers keep the frozen bwrap contracts: with
    `LCB_ISOLATION_BACKEND=podman` they refuse (`isolation_unavailable`) rather than run
    unisolated or pretend support. An invalid operator value refuses the same way."""
    if selected_backend() != BWRAP:
        from .host_verify import _isolation_unavailable

        raise _isolation_unavailable(
            f"the selected isolation backend does not implement the {role} role; it covers only "
            "the offline snapshot-observer role. Next: unset LCB_ISOLATION_BACKEND (or set it to "
            "'bwrap') for this command, or ask a human."
        )
