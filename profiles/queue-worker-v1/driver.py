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

Bounds: the ack line must arrive within ACK_SECONDS and LINE_LIMIT bytes; a `cli` call must finish within
EXCHANGE_SECONDS and print at most OUTPUT_LIMIT bytes, else it prints {"cli": false, "reason": ...}. A worker that
breaks a bound is a red value, never a stall of the outer observer.
"""
import json
import os
import selectors
import signal
import subprocess
import sys
import time

ACK_SECONDS = 20
EXCHANGE_SECONDS = 10
LINE_LIMIT = 65536  # bytes of the ack line
OUTPUT_LIMIT = 65536  # relayed `cli` stdout bytes, the observer's own limit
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
            if len(buf) > LINE_LIMIT:
                return None, "line_too_long"
            remaining = deadline - time.monotonic()
            # Checked before every read, so a worker that keeps sending bytes still meets the deadline.
            if remaining <= 0 or not sel.select(remaining):
                return None, "timeout"
            chunk = os.read(proc.stdout.fileno(), 4096)
            if not chunk:
                return None, "no_ack"
            buf.extend(chunk)
    line = bytes(buf.split(b"\n", 1)[0])
    return (None, "line_too_long") if len(line) > LINE_LIMIT else (line, None)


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


def cli(entry, args):
    proc = subprocess.Popen([sys.executable, "-I", "-S", "-B", "-c", LAUNCH, entry, *args],
                            stdout=subprocess.PIPE, start_new_session=True)
    deadline = time.monotonic() + EXCHANGE_SECONDS
    raw = bytearray()
    problem = None
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0 or not sel.select(remaining):
                    problem = "timeout"
                    break
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    break
                raw.extend(chunk)
                if len(raw) > OUTPUT_LIMIT:
                    problem = "output_limit"
                    break
        if problem is None:
            try:
                code = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                problem = "timeout"
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        proc.wait()
        proc.stdout.close()
    if problem is None and not 0 <= code <= 125:
        problem = "killed" if code < 0 else "exit_out_of_range"
    if problem:
        return emit({"cli": False, "reason": problem})
    sys.stdout.buffer.write(raw)
    sys.stdout.flush()
    return code


def main(argv):
    if len(argv) == 4 and argv[1] in ("deliver", "crash-on-ack"):
        return deliver(argv[0], argv[2], argv[3], argv[1] == "crash-on-ack")
    if len(argv) >= 2 and argv[1] == "cli":
        return cli(argv[0], argv[2:])
    sys.stderr.write("usage: driver.py ENTRY deliver|crash-on-ack ID PAYLOAD | ENTRY cli ARG...\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
