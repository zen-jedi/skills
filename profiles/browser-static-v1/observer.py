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


def engine_spec():
    """Resolve the qualified pinned engine from trusted installation config, or None.

    The config is a JSON object {"path": "/abs/chrome", "sha256": "<64 hex>"} owned by the installation
    (root-owned, outside the user tree). The executable must exist, be a regular file, not a symlink, and
    hash to the pinned digest; only then does it count as a trusted engine. Nothing is downloaded and no
    PATH lookup is trusted.
    """
    import hashlib
    import json as _json
    from pathlib import Path

    try:
        config = Path(ENGINE_CONFIG)
        if config.is_symlink() or not config.is_file():
            return None
        raw = config.read_bytes()
        if len(raw) > 4096:
            return None
        data = _json.loads(raw)
        path = Path(data["path"])
        if path.is_symlink() or not path.is_file() or not path.stat().st_size:
            return None
        import re

        if not re.fullmatch(r"[0-9a-f]{64}", data["sha256"]):
            return None
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != data["sha256"]:
            return None
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return {"path": path, "sha256": data["sha256"]}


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
