"""browser-static-v1 observer: the pinned checker's sampler and the ONE engine trust contract.

The host-side `capture/parse_status/observe` sampler below is the pinned observer the checker runs.
The engine trust contract (root ownership/modes/path components, dedicated layout, bounded config
read, bounded streaming executable hash, resource allowlist) lives in `engine_contract.py`: one
shared implementation imported here by path (host side, next to this file) and vendored next to the
driver for the in-namespace public route. The constants this module names are the contract's
parameters, so the trusted in-namespace mount (`ENGINE_MOUNT`, present only inside the observer's
namespace) and the public host path resolved from `ENGINE_CONFIG` are verified by the same code
before either is executed.
"""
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
    from lib.isolation import popen_bwrap

    with tempfile.TemporaryFile() as status:
        fd = status.fileno()
        command = [*namespace, "--bind", os.fspath(state), "/state", "--chdir", "/state",
                   "--json-status-fd", str(fd), "--", "/usr/bin/python3", "-I", "-S", "-B", *argv]
        try:
            with popen_bwrap(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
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
# The only installation layout a resolved engine may come from, and the resource/helper files a
# Chromium-family executable needs next to itself (resolved relative to the executable's own
# directory, never from a host search path): the crashpad helper and the en-US locale pack, each
# named individually. The allowlist is closed: a name not in it is never bound.
ENGINE_ROOTS = ("/opt/google/chrome",)
ENGINE_RESOURCES = ("chrome_crashpad_handler", "chrome_100_percent.pak", "chrome_200_percent.pak",
                    "resources.pak", "icudtl.dat", "v8_context_snapshot.bin", "locales/en-US.pak")
ENGINE_TREE_MOUNT = "/engine"
ENGINE_CONFIG_LIMIT = 4096
ENGINE_STREAM_CHUNK = 1 << 20

CONTRACT_FILE = "engine_contract.py"
_CONTRACT = None


def contract():
    """Load the ONE shared engine contract once, from authenticated bytes only.

    When this module is imported from the pinned profile file, the contract is the file next to
    `__file__`. When the pinned observer bytes are exec()ed into a namespace (the host route
    `project_cli._browser_engine` uses), there is no `__file__`: the authenticated contract SOURCE
    must be injected into that namespace by the loader (as CONTRACT_SOURCE, from the same pinned
    contents the observer bytes came from) and is compiled here. The contract is NEVER resolved
    from an arbitrary working directory: a missing `__file__` without CONTRACT_SOURCE is the typed
    engine_unavailable, not a lookup relative to cwd.
    """
    global _CONTRACT
    if _CONTRACT is None:
        import importlib.util
        source = globals().get("__file__")
        if source:
            path = os.path.join(os.path.dirname(os.path.abspath(source)), globals()["CONTRACT_FILE"])
            spec = importlib.util.spec_from_file_location("lcb_browser_engine_contract", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        else:
            code = globals().get("CONTRACT_SOURCE")
            if not isinstance(code, (bytes, str)):
                raise ValueError("engine_contract_unavailable")
            import types
            module = types.ModuleType("lcb_browser_engine_contract")
            exec(compile(code if isinstance(code, str) else bytes(code), "<engine_contract>", "exec"),
                 module.__dict__)
        _CONTRACT = module
    return _CONTRACT


def _parameters():
    """This profile's parameters for the shared contract (the tests patch these module globals)."""
    return {"ENGINE_CONFIG": globals()["ENGINE_CONFIG"], "ENGINE_ROOTS": globals()["ENGINE_ROOTS"],
            "ENGINE_RESOURCES": globals()["ENGINE_RESOURCES"],
            "ENGINE_CONFIG_LIMIT": globals()["ENGINE_CONFIG_LIMIT"],
            "ENGINE_STREAM_CHUNK": globals()["ENGINE_STREAM_CHUNK"]}


def engine_spec():
    """(spec, reason) with the full published trust contract, from the shared implementation."""
    return contract().engine_spec(_parameters())


def engine_resources(spec):
    """The bounded named read-only resource allowlist, from the shared implementation."""
    return contract().engine_resources(spec, _parameters())


def verify_engine(spec):
    """The engine's own reported identity (Chromium family), from the shared implementation."""
    return contract().verify_engine(spec)


def _trusted_lstat(target):
    return contract()._trusted_lstat(target)


def _trusted_file(target, reason_prefix, executable=False):
    return contract()._trusted_file(target, reason_prefix, executable)


def _trusted_directory(target, reason_prefix):
    return contract()._trusted_directory(target, reason_prefix)


def _unresolved_components(target):
    return contract()._unresolved_components(target)
