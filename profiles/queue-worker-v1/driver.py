"""queue-worker-v1 driver: one observed delivery to a queue worker, or one worker CLI call.

Usage (cwd is the worker's state directory):
  driver.py ENTRY deliver ID JSON_PAYLOAD        deliver one message, confirm the ack, wait for a clean exit
  driver.py ENTRY crash-on-ack ID JSON_PAYLOAD   deliver one message and SIGKILL the worker when it acks
  driver.py ENTRY cli ARG...                     run `ENTRY ARG...` (for example `query`) and relay its output

Worker protocol: the driver starts `python3 -I -S -B ENTRY work`, writes one line {"id": ID, "payload": ...}
to its stdin, and waits for the line {"ack": ID} on its stdout. After an ack the worker must block until it reads
{"confirmed": ID}; the driver then closes stdin and the worker exits 0. An ack therefore promises that the
message's effect is already durable: `crash-on-ack` kills the worker at that point and a later query shows what
survived. Delivering the same ID twice is a duplicate delivery.
"""
import json
import os
import selectors
import signal
import subprocess
import sys
import time

ACK_SECONDS = 20
LAUNCH = ("import pathlib,runpy,sys; sys.argv.pop(0); sys.path.insert(0,str(pathlib.Path(sys.argv[0]).parent)); "
          "runpy.run_path(sys.argv[0],run_name='__main__')")


def emit(value):
    sys.stdout.write(json.dumps(value, sort_keys=True, separators=(",", ":")))
    sys.stdout.flush()
    return 0


def read_line(proc, deadline):
    buf = bytearray()
    with selectors.DefaultSelector() as sel:
        sel.register(proc.stdout, selectors.EVENT_READ)
        while b"\n" not in buf:
            if not sel.select(max(0.0, deadline - time.monotonic())):
                return None, "timeout"
            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                return None, "no_ack"
            buf.extend(chunk)
    return bytes(buf.split(b"\n", 1)[0]), None


def deliver(entry, msg_id, payload, crash):
    try:
        message = {"id": msg_id, "payload": json.loads(payload)}
    except ValueError:
        sys.stderr.write("payload is not JSON\n")
        return 2
    proc = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", LAUNCH, entry, "work"],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        try:
            proc.stdin.write((json.dumps(message) + "\n").encode())
            proc.stdin.flush()
        except OSError:
            return emit({"acked": False, "reason": "no_ack"})
        line, problem = read_line(proc, time.monotonic() + ACK_SECONDS)
        if problem:
            return emit({"acked": False, "reason": problem})
        try:
            ack = json.loads(line)
        except ValueError:
            ack = None
        if ack != {"ack": msg_id}:
            return emit({"acked": False, "reason": "wrong_ack"})
        if crash:
            os.kill(proc.pid, signal.SIGKILL)
            proc.wait()
            return emit({"acked": True, "crashed": True})
        try:
            proc.stdin.write((json.dumps({"confirmed": msg_id}) + "\n").encode())
            proc.stdin.close()
        except OSError:
            pass
        try:
            code = proc.wait(timeout=ACK_SECONDS)
        except subprocess.TimeoutExpired:
            return emit({"acked": True, "reason": "no_exit"})
        return emit({"acked": True, "exit": code})
    finally:
        if proc.poll() is None:
            os.kill(proc.pid, signal.SIGKILL)
        proc.wait()


def main(argv):
    if len(argv) == 4 and argv[1] in ("deliver", "crash-on-ack"):
        return deliver(argv[0], argv[2], argv[3], argv[1] == "crash-on-ack")
    if len(argv) >= 2 and argv[1] == "cli":
        os.execv(sys.executable, [sys.executable, "-I", "-S", "-B", "-c", LAUNCH, argv[0], *argv[2:]])
    sys.stderr.write("usage: driver.py ENTRY deliver|crash-on-ack ID PAYLOAD | ENTRY cli ARG...\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
