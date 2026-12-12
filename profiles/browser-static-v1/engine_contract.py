"""The ONE browser engine trust contract (browser-static-v1).

Exactly one implementation of root ownership/modes/path components, dedicated layout allowlist,
bounded config read and bounded streaming executable hash. It is shared by:
- the pinned observer (`observer.py`, host side, imports it next to itself);
- the vendored public driver (`driver.py`, imports it next to itself — `project_seed` vendors this
  file as `lcb_profile_engine_contract.py` next to `lcb_profile_driver.py`).

The public entry point is `resolve()`: the trusted in-namespace mount (present only inside the
observer's bwrap namespace, at `/engine/chrome`) and the public host path (resolved from
`/etc/lcb/browser-engine.json`) are distinguished by WHO names the file, never by trusting the same
path string twice: the in-namespace mount is honored only when the observer already verified and
ro-bound it (the mount exists solely inside that namespace), and a host path is executed only after
this contract verified it end to end. Failures are (None, reason) with a stable typed reason.

Published trust contract, enforced before any execution:
- the config is an absolute, non-symlink, root-owned regular file, not group/other-writable, at
  most `ENGINE_CONFIG_LIMIT` bytes (bounded read: at most limit+1 bytes are ever read), holding
  {"path": "/abs/chrome", "sha256": "<64 hex>"};
- every path component of the config and of the engine path is an absolute, non-symlink,
  root-owned directory that is not group/other-writable;
- the engine is a non-symlink, root-owned, root-only-writable executable regular file whose
  streaming SHA-256 (read in `ENGINE_STREAM_CHUNK` chunks, at most st_size bytes) matches the pin;
- the engine's installation directory is one of the supported trusted official layouts.
"""
import hashlib
import json as _json
import re
import stat as _stat
import subprocess

HEX64 = re.compile(r"[0-9a-f]{64}")


def _lstat(target):
    """The single injection point the tests use to simulate root ownership on an unprivileged host."""
    try:
        return target.lstat()
    except (OSError, ValueError):
        return None


def _trusted_file(target, reason_prefix, executable=False, lstat=None):
    """Fail-closed (None, reason) unless `target` is an absolute, non-symlink, root-owned,
    root-only-writable regular file (executable when asked); never trusted on a hash alone."""
    if not target.is_absolute():
        return None, f"{reason_prefix}_not_absolute"
    st = (lstat or _lstat)(target)
    if st is None:
        return None, f"{reason_prefix}_missing"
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


def _trusted_directory(target, reason_prefix, lstat=None):
    """Fail-closed unless `target` is an absolute, non-symlink, root-owned, root-only-writable directory."""
    if not target.is_absolute():
        return None, f"{reason_prefix}_not_absolute"
    st = (lstat or _lstat)(target)
    if st is None:
        return None, f"{reason_prefix}_missing"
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
    """The concrete parent path components of an absolute `target` (each checked for symlinks)."""
    parts = []
    current = target.parent
    for _ in range(64):
        if current == current.parent:
            break
        parts.append(current)
        current = current.parent
    return parts


def _bounded_read(path, limit, lstat=None):
    """Read at most limit+1 bytes: the byte past the limit proves an oversized file, never a full read."""
    st = (lstat or _lstat)(path)
    if st is None:
        return None, "engine_config_missing"
    with open(path, "rb") as stream:
        raw = stream.read(limit + 1)
    return raw, None if len(raw) <= limit else "engine_config_too_large"


def _streaming_digest(path, chunk, limit, lstat=None):
    """SHA-256 of at most `limit` bytes read in `chunk`-byte chunks; never the whole file in memory."""
    digest = hashlib.sha256()
    read = 0
    with open(path, "rb") as stream:
        while read < limit:
            block = stream.read(min(chunk, limit - read))
            if not block:
                break
            read += len(block)
            digest.update(block)
    return digest.hexdigest(), read


def _config(path, limit, lstat=None):
    """({"path", "sha256"}, None) or (None, reason) for the trusted, bounded config read."""
    from pathlib import Path

    config = Path(path)
    st, reason = _trusted_file(config, "engine_config", lstat=lstat)
    if st is None:
        return None, reason
    for component in _unresolved_components(config):
        _, reason = _trusted_directory(component, "engine_config_parent", lstat=lstat)
        if reason:
            return None, reason
    raw, reason = _bounded_read(config, limit, lstat=lstat)
    if reason:
        return None, reason
    try:
        data = _json.loads(raw)
    except (ValueError, RecursionError):
        return None, "engine_config_shape"
    if not isinstance(data, dict) or not isinstance(data.get("sha256"), str):
        return None, "engine_config_shape"
    if not HEX64.fullmatch(data["sha256"]) or not isinstance(data.get("path"), str):
        return None, "engine_config_shape"
    return data, None


def engine_spec(parameters, lstat=None):
    """({"path", "sha256"}, None) or (None, reason): the full published trust contract, fail closed.

    The engine never comes from the network, a host/user profile or a PATH lookup, and no hash
    alone makes a file trusted: ownership, modes, layout and digest are all verified first.
    """
    from pathlib import Path

    try:
        data, reason = _config(parameters["ENGINE_CONFIG"], parameters.get("ENGINE_CONFIG_LIMIT", 4096),
                               lstat=lstat)
        if data is None:
            return None, reason
        path = Path(data["path"])
        st, reason = _trusted_file(path, "engine", executable=True, lstat=lstat)
        if st is None:
            return None, reason
        for component in _unresolved_components(path):
            _, reason = _trusted_directory(component, "engine_parent", lstat=lstat)
            if reason:
                return None, reason
        if str(path.parent) not in parameters["ENGINE_ROOTS"]:
            return None, "engine_layout_unsupported"
        digest, _ = _streaming_digest(path, parameters.get("ENGINE_STREAM_CHUNK", 1 << 20), st.st_size,
                                      lstat=lstat)
        if digest != data["sha256"]:
            return None, "engine_digest_mismatch"
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None, "engine_config_error"
    return {"path": path, "sha256": data["sha256"]}, None


def engine_resources(spec, parameters, lstat=None):
    """The bounded, read-only, named resource/helper allowlist, or (None, reason).

    Only files named in `ENGINE_RESOURCES` that exist in the engine's supported root-owned
    installation directory are ever bound — never the parent directory and never an arbitrary
    layout. A missing resource is simply not bound (the engine states its own requirements); a
    suspicious one (symlink, non-regular, not root-owned, group/other-writable) fails closed.
    """
    directory = spec["path"].parent
    resources = []
    for name in parameters["ENGINE_RESOURCES"]:
        target = directory / name
        st = (lstat or _lstat)(target)
        if st is None:
            continue
        st, reason = _trusted_file(target, "engine_resource", lstat=lstat)
        if reason:
            # Keep the published reason shape (e.g. engine_resource_symlink:resources.pak).
            return None, f"{reason}:{name}"
        # A nested resource (e.g. locales/en-US.pak) also needs its intermediate directories
        # under the installation root to be absolute, non-symlink, root-owned and root-only-writable
        # — the same trust the engine executable's own path components get, so an untrusted
        # subdirectory can never smuggle a resource into the read-only /engine tree.
        for component in _unresolved_components(target):
            if component == directory:
                break  # the installation root itself was already verified with the engine path
            _, reason = _trusted_directory(component, "engine_resource_parent", lstat=lstat)
            if reason:
                return None, f"{reason}:{name}"
        resources.append(target)
    return resources, None


def verify_engine(spec, lstat=None):
    """The engine's own reported identity before any page is loaded; None when it cannot prove one."""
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


def resolve(engine_mount, parameters, lstat=None):
    """(path, source, reason): the ONE resolution entry point.

    `engine_mount` is the trusted in-namespace mount (e.g. /engine/chrome) that exists ONLY inside
    the observer's namespace, where the observer already verified the engine and ro-bound it; when
    it is present as an executable file it is used and reported as source "mount". Otherwise the
    public host path is resolved from the pinned config through the full shared trust contract and
    reported as source "host"; a failed check returns (None, None, reason) — the typed
    engine_unavailable, never a red or green verdict and never a fallback parser.
    """
    import os

    if engine_mount and os.path.isfile(engine_mount) and os.access(engine_mount, os.X_OK):
        return engine_mount, "mount", None
    spec, reason = engine_spec(parameters, lstat=lstat)
    if spec is None:
        return None, None, reason
    return str(spec["path"]), "host", None
