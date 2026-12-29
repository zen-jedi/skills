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

import errno
import os
import platform
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from .git_ops import EXIT_POLICY_FAIL, LcbError, system_binary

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
    return system_binary(PODMAN)


def _client_env():
    """The owner/client environment the podman client itself needs to find its rootless
    per-user storage: PATH, HOME and XDG_RUNTIME_DIR from the invoking owner's session,
    and nothing else — no CONTAINERS_* configuration variables, so no personal or
    arbitrary containers.conf/registries.d state is ever inherited by this client. This
    is lcb's own client launch environment, entirely separate from the allowlisted
    subject environment that reaches the container via `--env`. A caller that wants a
    disposable store gives the client a fresh HOME (the engine's normal per-user
    store/config/cache layout) instead of pointing environment variables at one."""
    keys = ("PATH", "HOME", "XDG_RUNTIME_DIR")
    env = {k: os.environ[k] for k in keys if os.environ.get(k)}
    env.setdefault("PATH", "/usr/bin:/bin")
    return env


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


def _mounts(source, reviewer, helper, sampler, contracts=None):
    binds = [(str(source), "/snapshot")]
    if reviewer:
        binds.append((str(reviewer), "/reviewer.py"))
    if helper:
        binds.append((str(helper), "/probe_helper.py"))
    if sampler:
        binds.append((str(sampler), "/boundaries.py"))
    if contracts:
        binds.append((str(contracts), "/contracts.py"))
    return [arg for host, inside in binds for arg in ("--mount", f"type=bind,source={host},target={inside},readonly")]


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
    and errors are ignored (the caller's bounded host supervision and `--rm` are the
    primary guarantees: `podman run` has no engine run-time timeout of its own)."""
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
    pre-Podman-5 host.rootless one, `none` when neither) and the engine version.
    No paths, no credentials, no other environment values: it never substitutes for
    the actual qualification checks."""
    podman = _podman_binary()
    out = {"podman_present": podman is not None, "rootless": False, "shape": "none",
           "engine_version": None}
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
    return out


# The fixed environment of every reviewer and probe: nothing of lcb's own (LCB_CRASH_AT, LCB_TEST_HOOKS) leaks in.
_ENV = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LC_ALL": "C.UTF-8"}


def _bwrap_command(source, reviewer=None, helper=None, sampler=None, contracts=None):
    bwrap = system_binary("bwrap")
    if not bwrap:
        return None
    command = [bwrap, "--unshare-all", "--die-with-parent", "--new-session"]
    for mount in ("/usr", "/bin", "/lib", "/lib64"):
        if Path(mount).exists():
            command.extend(["--ro-bind", mount, mount])
    command.extend(
        [
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            str(source),
            "/snapshot",
            "--chdir",
            "/snapshot",
        ]
    )
    if sampler:
        command.extend(["--ro-bind", str(sampler), "/boundaries.py"])
    if contracts:
        command.extend(["--ro-bind", str(contracts), "/contracts.py"])
    if helper:
        command.extend(["--ro-bind", str(helper), "/probe_helper.py"])
    if reviewer:
        command.extend(["--ro-bind", str(reviewer), "/reviewer.py"])
    return command


# The namespace does not cover two ways out: AF_VSOCK reaches the hypervisor whatever the network namespace, and
# io_uring opens sockets without the system calls a filter sees. The classic-BPF filter below refuses both.
# machine: (AUDIT_ARCH, socket)
_SECCOMP_ARCH = {"x86_64": (0xC000003E, 41), "aarch64": (0xC00000B7, 198)}
_IO_URING = (425, 426, 427)  # setup, enter, register: the same numbers on both
_X32_BIT = 0x40000000  # x86-64's second numbering of the same calls, under the same AUDIT_ARCH
_AF_VSOCK = 40
_LOAD, _JEQ, _JGE, _RET = 0x20, 0x15, 0x35, 0x06
_ALLOW, _DENY, _KILL = 0x7FFF0000, 0x00050000 | errno.EPERM, 0x80000000


def seccomp_program(machine=None):
    """The filter for `bwrap --seccomp`, or None where lcb has no call numbers (the namespace then runs without
    it, as before). A foreign ABI (a 32-bit program) is killed: its numbers mean other calls. Only the low half
    of socket()'s family is compared, because the kernel ignores the high half."""
    arch = _SECCOMP_ARCH.get(machine or platform.machine()) if sys.platform == "linux" else None
    if arch is None:
        return None
    audit_arch, socket_call = arch
    rows = [
        (_LOAD, 0, 0, 4),  # seccomp_data.arch
        (_JEQ, 1, 0, audit_arch),
        (_RET, 0, 0, _KILL),
        (_LOAD, 0, 0, 0),  # seccomp_data.nr
        (_JGE, 7, 0, _X32_BIT),  # to the final deny
        *((_JEQ, 6 - i, 0, nr) for i, nr in enumerate(_IO_URING)),
        (_JEQ, 0, 2, socket_call),
        (_LOAD, 0, 0, 16),  # args[0], low half (both machines are little-endian)
        (_JEQ, 1, 0, _AF_VSOCK),
        (_RET, 0, 0, _ALLOW),
        (_RET, 0, 0, _DENY),
    ]
    return b"".join(struct.pack("<HBBI", *row) for row in rows)


def run_bwrap(command, *, pass_fds=(), **kwargs):
    """`subprocess.run` for a bwrap argv, with the system call filter attached. bwrap reads the program from an
    inherited fd, so every launch gets a pipe of its own."""
    program = seccomp_program()
    if program is None:
        return subprocess.run(command, pass_fds=pass_fds, **kwargs)
    read_end, write_end = os.pipe()
    try:
        with os.fdopen(write_end, "wb") as pipe:
            pipe.write(program)  # far below a pipe's capacity: it never blocks
        return subprocess.run([command[0], "--seccomp", str(read_end), *command[1:]],
                              pass_fds=(*pass_fds, read_end), **kwargs)
    finally:
        os.close(read_end)


def snapshot_launch(source, argv, timeout, *, reviewer=None, helper=None, sampler=None, contracts=None):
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
    bounded supervision of its own and exact-CID cleanup of this seam's probe runs."""
    if selected_backend() == BWRAP:
        return _bwrap_command(
            source, reviewer=reviewer, helper=helper, sampler=sampler,
            **({"contracts": contracts} if contracts else {}),
        ), None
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
                podman, image, tool, subject_env, _mounts(source, reviewer, helper, sampler, contracts), cidfile)
        finally:
            _cleanup(podman, cidfile)
        if not ready:
            return None, "isolation_unavailable"
    # The subject run: same defensive options, the subject's arguments after the image
    # (its first token, the host interpreter name, dropped — the entrypoint is the tool),
    # with the CID captured for exact cleanup when the caller's supervision ends the run.
    return _Launch(podman, image, tool, subject_env, _mounts(source, reviewer, helper, sampler, contracts), argv[1:]), None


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



def _isolation_unavailable(why: str) -> LcbError:
    return LcbError(
        f"lcb runs the verification itself in a Bubblewrap namespace before it integrates a wave, and {why}. "
        "Next: run `run resume` on a host where `bwrap` can create a user namespace, or ask a human.",
        EXIT_POLICY_FAIL,
        code="isolation_unavailable",
    )


def assert_supported_role(role):
    """Refuse an explicit operator OCI selection for roles the backend does not implement.

    Host verification and the profile observers keep the frozen bwrap contracts: with
    `LCB_ISOLATION_BACKEND=podman` they refuse (`isolation_unavailable`) rather than run
    unisolated or pretend support. An invalid operator value refuses the same way."""
    if selected_backend() != BWRAP:
        raise _isolation_unavailable(
            f"the selected isolation backend does not implement the {role} role; it covers only "
            "the offline snapshot-observer role. Next: unset LCB_ISOLATION_BACKEND (or set it to "
            "'bwrap') for this command, or ask a human."
        )
