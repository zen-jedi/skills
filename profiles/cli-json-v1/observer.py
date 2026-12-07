"""Host-side sampler for one invocation, with a bounded stdout pipe."""
import json
import os
import selectors
import subprocess
import tempfile
import time

LIMIT = 65536


def capture(proc):
    raw = bytearray()
    deadline = time.monotonic() + 5
    with selectors.DefaultSelector() as selector:
        selector.register(proc.stdout, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                return {"error": "timeout"}
            chunk = os.read(proc.stdout.fileno(), min(16384, LIMIT + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > LIMIT:
                return {"error": "output_limit"}
    proc.wait(timeout=max(0, deadline - time.monotonic()))
    return {"raw": bytes(raw)}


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
        try:
            finished = [json.loads(line) for line in status][-1]["exit-code"]
        except (IndexError, KeyError, ValueError, TypeError):
            return {"error": "isolation_unavailable"}
        if type(finished) is not int or not 0 <= finished < 126 or proc.returncode != finished:
            return {"error": "abnormal_exit"}
        return {"exit": finished, **sample}
