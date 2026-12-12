"""Host-side sampler for one driver invocation of a service profile, with a bounded stdout pipe."""
import json
import os
import selectors
import subprocess
import tempfile
import time

LIMIT = 65536
# The driver bounds the render (30 s) and the engine identity check (20 s) itself; this outer bound only
# stops a hung driver. Running past it is infrastructure_error (exit 5), never a red check. A browser
# engine starts slower than a pure-Python service, so the bound is the service bound plus engine start.
DEADLINE = 90


def capture(proc):
    raw = bytearray()
    deadline = time.monotonic() + DEADLINE
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = max(0.0, deadline - time.monotonic())
            if not selector.select(remaining):
                return {"error": "timeout"}
            chunk = os.read(proc.stdout.fileno(), min(16384, LIMIT + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > LIMIT:
                return {"error": "output_limit"}
            if time.monotonic() >= deadline:
                # Allow an already-arrived EOF at the deadline to finish without extending the timeout.
                if not selector.select(0):
                    return {"error": "timeout"}
                if os.read(proc.stdout.fileno(), 1):
                    return {"error": "timeout"}
                break
    proc.wait(timeout=max(0.0, deadline - time.monotonic()))
    return {"raw": bytes(raw)}


def parse_status(lines, returncode):
    try:
        records = [json.loads(line) for line in lines if line.strip()]
    except ValueError:
        return {"error": "isolation_unavailable"}
    if not records or not all(isinstance(rec, dict) for rec in records):
        return {"error": "isolation_unavailable"}
    last = records[-1]
    if "exit-code" not in last:
        return {"error": "abnormal_exit" if any("child-pid" in rec for rec in records) else "isolation_unavailable"}
    finished = last["exit-code"]
    if type(finished) is not int or not 0 <= finished < 126 or returncode != finished:
        return {"error": "abnormal_exit"}
    return {"exit": finished}


def observe(namespace, state, argv):
    with tempfile.TemporaryFile() as status:
        fd = status.fileno()
        command = [*namespace, "--bind", os.fspath(state), "/state", "--chdir", "/state",
                   "--json-status-fd", str(fd), "--", "/usr/bin/python3", "-I", "-S", "-B", *argv]
        try:
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  pass_fds=(fd,), env={"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LC_ALL": "C.UTF-8"}) as proc:
                try:
                    sample = capture(proc)
                finally:
                    if proc.poll() is None:
                        proc.kill()
        except subprocess.TimeoutExpired:
            return {"error": "timeout"}
        except OSError:
            return {"error": "runner_unavailable"}
        if "error" in sample:
            return sample
        status.seek(0)
        parsed = parse_status(status, proc.returncode)
        if "error" in parsed:
            return parsed
        return {**parsed, **sample}


# --- engine contract (host side, runs in the control interpreter, never subject code) -------------------------

ENGINE_CONFIG = "/etc/lcb/browser-engine.json"
ENGINE_MOUNT = "/engine/chrome"
# The only installation layouts a resolved engine may be bound from, and the resource files a
# Chromium-family executable needs next to itself (resolved relative to the executable's own directory,
# not from any host search path). The allowlist is closed: a name not in it is never bound.
ENGINE_ROOTS = ("/opt/google/chrome",)
ENGINE_RESOURCES = ("chrome_100_percent.pak", "chrome_200_percent.pak", "resources.pak", "icudtl.dat",
                    "v8_context_snapshot.bin")
ENGINE_TREE_MOUNT = "/engine"


def _trust_lstat(target):
    """(owner_is_root, mode, is_regular) for `target`, or None when it cannot even be lstat-ed.

    Follows the caller's decision: the entry itself must not be a symlink, and each directory
    component of the path must not be a symlink either. This is the single injection point the
    tests use to simulate a privileged root-owned installation on an unprivileged host.
    """
    try:
        return target.lstat()
    except (OSError, ValueError):
        return None


def _trusted_file(target, reason_prefix, executable=False):
    """Fail-closed (None, reason) unless `target` is an absolute, non-symlink, root-owned,
    root-only-writable regular file (executable when asked). Every check is on the published trust
    contract; nothing is trusted because a hash alone matched."""
    if not target.is_absolute():
        return None, f"{reason_prefix}_not_absolute"
    st = _trust_lstat(target)
    if st is None:
        return None, f"{reason_prefix}_missing"
    import stat as _stat

    if _stat.S_ISLNK(st.st_mode):
        return None, f"{reason_prefix}_symlink"
    if not _stat.S_ISREG(st.st_mode):
        return None, f"{reason_prefix}_not_regular"
    if st.st_uid != 0:
        return None, f"{reason_prefix}_not_root_owned"
    if st.st_mode & 0o022:
        return None, f"{reason_prefix}_writable"
    if executable and not st.st_mode & 0o111:
        return None, f"{reason_prefix}_not_executable"
    if st.st_size == 0:
        return None, f"{reason_prefix}_empty"
    return st, None


def _trusted_directory(target, reason_prefix):
    """Fail-closed unless `target` is an absolute, non-symlink, root-owned, root-only-writable directory."""
    if not target.is_absolute():
        return None, f"{reason_prefix}_not_absolute"
    st = _trust_lstat(target)
    if st is None:
        return None, f"{reason_prefix}_missing"
    import stat as _stat

    if _stat.S_ISLNK(st.st_mode):
        return None, f"{reason_prefix}_symlink"
    if not _stat.S_ISDIR(st.st_mode):
        return None, f"{reason_prefix}_not_directory"
    if st.st_uid != 0:
        return None, f"{reason_prefix}_not_root_owned"
    if st.st_mode & 0o022:
        return None, f"{reason_prefix}_writable"
    return st, None


def _unresolved_components(target):
    """The concrete parent path components of an absolute `target`, refusing any symlinked component."""
    parts = []
    current = target.parent
    for _ in range(64):
        if current == current.parent:
            break
        parts.append(current)
        current = current.parent
    return parts


def engine_spec():
    """Resolve the qualified pinned engine from trusted installation config, or (None, reason).

    The published trust contract is now what the code enforces, before any execution:
    - the config `/etc/lcb/browser-engine.json` is an absolute, non-symlink, root-owned regular
      file, not group/other-writable, at most 4096 bytes, holding {"path": "/abs/chrome",
      "sha256": "<64 hex>"};
    - every path component of the config and of the engine path is an absolute, non-symlink,
      root-owned directory that is not group/other-writable (an unanchored or writable parent
      directory can never host a trusted engine);
    - the engine is a non-symlink, root-owned, root-only-writable executable regular file whose
      SHA-256 matches the pin;
    - the engine's installation directory is one of the supported trusted official layouts
      (`ENGINE_ROOTS`, e.g. `/opt/google/chrome`).

    Nothing is downloaded, no PATH lookup is trusted, and any failed check returns None (the
    typed `engine_unavailable`, never a red or green verdict) together with the reason.
    """
    import hashlib
    import json as _json
    from pathlib import Path

    try:
        config = Path(ENGINE_CONFIG)
        st, reason = _trusted_file(config, "engine_config")
        if st is None:
            return None, reason
        for component in _unresolved_components(config):
            _, reason = _trusted_directory(component, "engine_config_parent")
            if reason:
                return None, reason
        raw = config.read_bytes()
        if len(raw) > 4096:
            return None, "engine_config_too_large"
        data = _json.loads(raw)
        if not isinstance(data, dict):
            return None, "engine_config_shape"
        path = Path(data["path"])
        if not isinstance(data["sha256"], str):
            return None, "engine_config_shape"
        import re

        if not re.fullmatch(r"[0-9a-f]{64}", data["sha256"]):
            return None, "engine_config_shape"
        st, reason = _trusted_file(path, "engine", executable=True)
        if st is None:
            return None, reason
        for component in _unresolved_components(path):
            _, reason = _trusted_directory(component, "engine_parent")
            if reason:
                return None, reason
        if str(path.parent) not in ENGINE_ROOTS:
            return None, "engine_layout_unsupported"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != data["sha256"]:
            return None, "engine_digest_mismatch"
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None, "engine_config_error"
    return {"path": path, "sha256": data["sha256"]}, None


def verify_engine(spec):
    """Ask the engine for its identity before any page is loaded; None when it cannot prove one."""
    import re
    import subprocess

    try:
        out = subprocess.run([str(spec["path"]), "--version"], capture_output=True, timeout=20,
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    text = out.stdout.decode("utf-8", "replace")
    match = re.search(r"(Chrom[eIUM]|Edge|Brave)[ /]?([0-9][0-9.]*)", text)
    if not match:
        return None
    return {"name": match.group(1), "version": match.group(2)}


def engine_resources(spec):
    """The bounded, read-only, dedicated resource allowlist for a resolved engine spec, or (None, reason).

    Only the named files that exist in the engine's supported root-owned installation directory are
    bound, never the parent directory itself and never an arbitrary layout: each is required to be a
    non-symlink, root-owned regular file that is not group/other-writable. A missing resource is
    simply not bound (the engine knows which it needs); a suspicious one fails closed.
    """
    directory = spec["path"].parent
    resources = []
    for name in ENGINE_RESOURCES:
        target = directory / name
        st = _trust_lstat(target)
        if st is None:
            continue  # an absent resource is not bound; the engine states its own requirements
        import stat as _stat

        if _stat.S_ISLNK(st.st_mode):
            return None, f"engine_resource_symlink:{name}"
        if not _stat.S_ISREG(st.st_mode):
            return None, f"engine_resource_not_regular:{name}"
        if st.st_uid != 0:
            return None, f"engine_resource_not_root_owned:{name}"
        if st.st_mode & 0o022:
            return None, f"engine_resource_writable:{name}"
        resources.append(target)
    return resources, None
