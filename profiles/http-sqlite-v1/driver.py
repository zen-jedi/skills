"""http-sqlite-v1 driver: one observed exchange with a crash-only HTTP + SQLite service.

Usage (cwd is the service's state directory):
  driver.py ENTRY request METHOD PATH [JSON_BODY]   start the service, wait for /health, send one request,
                                                    then SIGKILL it; prints {"status": int, "body": JSON|null}
  driver.py ENTRY schema                            prints {"user_version": int, "tables": [...]} of app.sqlite3;
                                                    a table list that would make the printed line longer than
                                                    TABLES_LIMIT bytes is printed as {"oversized_sha256": ...}

The service is started as `python3 -I -S -B ENTRY serve PORT` on 127.0.0.1 and must keep its data in
`app.sqlite3` in its working directory. Every step ends in a hard kill, so only committed state survives to
the next step. A service that never answers `GET /health` with 200 is reported as {"ready": false, ...}.
Each exchange has a wall-clock bound and a read cap, and a body whose JSON form exceeds BODY_LIMIT is printed as
its digest, so a slow, endless or huge response is a red value, never a stall or the output limit of the outer
observer. The body cap is half the observer limit so that a project spec, itself capped at 64 KiB, can hold
any body that prints in full; a digest stands for every larger one.
"""
import hashlib
import http.client
import json
import os
import signal
import socket
import sqlite3
import subprocess
import sys
import time

READY_SECONDS = 20
EXCHANGE_SECONDS = 10
READ_LIMIT = 1 << 20  # response bytes read per exchange
# Only this file is bound into the namespace, so observer.py's LIMIT is restated here; a unit test pins them equal.
OBSERVER_LIMIT = 65536  # stdout bytes the observer accepts; one byte more is output_limit (exit 5)
BODY_LIMIT = 32768  # bytes of the body's compact JSON form; one byte more prints the digest of the raw body
# emit writes the line with no newline and nothing else reaches stdout, so this cap is OBSERVER_LIMIT exactly.
TABLES_LIMIT = 65536  # bytes of the whole printed `schema` line; one byte more prints the list's digest
LAUNCH = ("import pathlib,runpy,sys; sys.argv.pop(0); sys.path.insert(0,str(pathlib.Path(sys.argv[0]).parent)); "
          "runpy.run_path(sys.argv[0],run_name='__main__')")


def line(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def emit(value):
    sys.stdout.write(line(value))
    sys.stdout.flush()
    return 0


def capped(record, key, limit, source):
    """record, or record with record[key] as the digest of source when the line emit would write exceeds limit."""
    # json.dumps escapes non-ASCII, so the UTF-8 length is exactly the number of bytes emit writes.
    if len(line(record).encode()) > limit:
        return {**record, key: {"oversized_sha256": hashlib.sha256(source).hexdigest()}}
    return record


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Deadline(Exception):
    """The exchange ran past its wall-clock bound."""


class TooLarge(Exception):
    """The response is longer than READ_LIMIT."""


def _expire(signum, frame):
    raise Deadline()


def exchange(port, method, path, body=None, seconds=EXCHANGE_SECONDS):
    # The socket timeout bounds each operation; SIGALRM bounds the whole exchange, so a dripping body is cut off.
    seconds = max(0.001, seconds)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=seconds)
    signal.signal(signal.SIGALRM, _expire)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        raw = bytearray()
        while True:
            chunk = resp.read(min(65536, READ_LIMIT + 1 - len(raw)))
            if not chunk:
                break
            raw.extend(chunk)
            if len(raw) > READ_LIMIT:
                raise TooLarge()
        return resp.status, bytes(raw)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        conn.close()


def _reject_constant(name):
    # json.loads accepts NaN and ±Infinity by default; they are not JSON, so a body holding one is
    # non-JSON bytes and must print its digest, never a bare NaN the strict checker rejects.
    raise ValueError(name)


def decode(raw):
    if not raw:
        return None
    try:
        value = json.loads(raw, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        return {"non_json_sha256": hashlib.sha256(raw).hexdigest()}
    if len(line(value)) > BODY_LIMIT:
        return {"oversized_sha256": hashlib.sha256(raw).hexdigest()}
    return value


def request(entry, method, path, body):
    port = free_port()
    proc = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", LAUNCH, entry, "serve", str(port)],
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + READY_SECONDS
        while True:
            if proc.poll() is not None:
                return emit({"ready": False, "reason": "exited"})
            try:
                seconds = min(EXCHANGE_SECONDS, deadline - time.monotonic())
                if exchange(port, "GET", "/health", seconds=seconds)[0] == 200:
                    break
            except (OSError, http.client.HTTPException, Deadline, TooLarge):
                pass
            if time.monotonic() >= deadline:
                return emit({"ready": False, "reason": "health_timeout"})
            time.sleep(0.05)
        try:
            status, raw = exchange(port, method, path, body)
        except Deadline:
            return emit({"ready": True, "reason": "exchange_timeout"})
        except TooLarge:
            return emit({"ready": True, "reason": "response_too_large"})
        except (OSError, http.client.HTTPException):
            return emit({"ready": True, "reason": "no_response"})
        # A body of at most BODY_LIMIT bytes and a 3-digit status always fit within OBSERVER_LIMIT.
        return emit({"status": status, "body": decode(raw)})
    finally:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGKILL)
        proc.wait()


def schema():
    if not os.path.isfile("app.sqlite3"):
        return emit({"database": "missing"})
    conn = sqlite3.connect("file:app.sqlite3?mode=ro", uri=True)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        tables = sorted(r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'"))
    finally:
        conn.close()
    # Many or long table names must stay a red value, never the observer's output limit (exit 5).
    listed = line(tables).encode()
    return emit(capped({"user_version": version, "tables": tables}, "tables", TABLES_LIMIT, listed))


def main(argv):
    if len(argv) >= 4 and argv[1] == "request" and len(argv) <= 5:
        return request(argv[0], argv[2], argv[3], argv[4].encode() if len(argv) == 5 else None)
    if len(argv) == 2 and argv[1] == "schema":
        return schema()
    sys.stderr.write("usage: driver.py ENTRY request METHOD PATH [BODY] | ENTRY schema\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
