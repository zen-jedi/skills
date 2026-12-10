"""http-sqlite-v1 driver: one observed exchange with a crash-only HTTP + SQLite service.

Usage (cwd is the service's state directory):
  driver.py ENTRY request METHOD PATH [JSON_BODY]   start the service, wait for /health, send one request,
                                                    then SIGKILL it; prints {"status": int, "body": JSON|null}
  driver.py ENTRY schema                            prints {"user_version": int, "tables": [...]} of app.sqlite3

The service is started as `python3 -I -S -B ENTRY serve PORT` on 127.0.0.1 and must keep its data in
`app.sqlite3` in its working directory. Every step ends in a hard kill, so only committed state survives to
the next step. A service that never answers `GET /health` with 200 is reported as {"ready": false, ...}.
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
LAUNCH = ("import pathlib,runpy,sys; sys.argv.pop(0); sys.path.insert(0,str(pathlib.Path(sys.argv[0]).parent)); "
          "runpy.run_path(sys.argv[0],run_name='__main__')")


def emit(value):
    sys.stdout.write(json.dumps(value, sort_keys=True, separators=(",", ":")))
    sys.stdout.flush()
    return 0


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def exchange(port, method, path, body=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=EXCHANGE_SECONDS)
    try:
        headers = {"Content-Type": "application/json"} if body is not None else {}
        conn.request(method, path, body=body, headers=headers)
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def decode(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return {"non_json_sha256": hashlib.sha256(raw).hexdigest()}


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
                if exchange(port, "GET", "/health")[0] == 200:
                    break
            except (OSError, http.client.HTTPException):
                pass
            if time.monotonic() >= deadline:
                return emit({"ready": False, "reason": "health_timeout"})
            time.sleep(0.05)
        try:
            status, raw = exchange(port, method, path, body)
        except (OSError, http.client.HTTPException):
            return emit({"ready": True, "reason": "no_response"})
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
    return emit({"user_version": version, "tables": tables})


def main(argv):
    if len(argv) >= 4 and argv[1] == "request" and len(argv) <= 5:
        return request(argv[0], argv[2], argv[3], argv[4].encode() if len(argv) == 5 else None)
    if len(argv) == 2 and argv[1] == "schema":
        return schema()
    sys.stderr.write("usage: driver.py ENTRY request METHOD PATH [BODY] | ENTRY schema\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
