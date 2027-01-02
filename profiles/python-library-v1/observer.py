"""Host-side sampler for one driver invocation of a service profile, with a bounded stdout pipe."""
import json
import os
import selectors
import subprocess
import tempfile
import time

LIMIT = 65536
# The driver bounds readiness (20 s) and each exchange (10 s) itself; this outer bound only stops a hung driver.
# Running past it is infrastructure_error (exit 5), never a red check.
DEADLINE = 60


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
