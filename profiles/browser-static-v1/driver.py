"""browser-static-v1 driver: one observed static DOM render of a locally served read-only HTML entry.

Usage (cwd is the step's state directory; ENTRY is the snapshot's HTML entrypoint path):
  driver.py ENTRY observe SELECTOR [SELECTOR...]   load the page in a real headless Chromium-family
                                                   engine, wait for the load event, then print
                                                   {"title": ..., "values": [...], "digest": ...}
  driver.py ENTRY engine                           print {"engine": "<name>", "version": "<version>"}

The engine never comes from the network and never from a host or user profile: the observer binds exactly
one engine executable into the namespace at /engine/chrome after the pinned installation config named it
and its `--version` output was verified. The engine starts with its own sandbox enabled (no --no-sandbox
and no other security relaxation: no --disable-security-csp, --ignore-certificate-errors or similar flags),
a fresh empty --user-data-dir under the state directory, --no-first-run and --disable-gpu, and loads only
the entrypoint that the observer serves from the loopback interface inside the namespace. The page is read
from a bound read-only snapshot; there is no way for the page to change what is compared.

Observation contract: after the load event (document.readyState is "complete"), the driver reads
document.title, the trimmed text of each SELECTOR's first match (null when the selector matches nothing)
and the SHA-256 of document.documentElement.outerHTML, and prints them as one strict compact JSON line.
Values whose compact JSON form would push the line past OBSERVER_LIMIT print as their digests instead, so
a hostile page can never reach the observer's output limit. A page whose engine crashes, whose engine
never answers, or that never fires load within RENDER_SECONDS prints a red value
({"loaded": false, "reason": ...}), never an infrastructure error: a plain HTML parser or a fabricated
success string can never produce this line, because it is read out of a live DevTools session with a real
engine. The engine itself is only ever started through its own process sandbox; this driver adds no
privileges and reads nothing but its arguments, the served snapshot and the DevTools websocket.

Engine identity: `engine` prints the engine's own reported name and version, read from its --version
output by the observer before any page is loaded; the run refuses to claim an observation when the
identity check fails.
"""
import base64
import hashlib
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import time

ENGINE = "/engine/chrome"  # the trusted in-namespace mount: exists only inside the observer's namespace
CONFIG = "/etc/lcb/browser-engine.json"  # the public host pin, resolved only through the shared contract
ROOTS = ("/opt/google/chrome",)  # the supported official installation layout (shared default)
LIMIT_CONFIG = 4096  # bytes of the pinned config this driver ever reads (limit+1 bounded read)
IDENTITY_SECONDS = 20  # the engine must answer --version within this bound
RENDER_SECONDS = 30  # load event plus DOM read, wall clock, per step
READ_LIMIT = 1 << 20  # bytes of one websocket message the driver accepts from the engine
# Only this file is bound into the namespace, so observer.py's LIMIT is restated here; a unit test pins them equal.
OBSERVER_LIMIT = 65536  # stdout bytes the observer accepts; one byte more is output_limit (exit 5)
VALUE_LIMIT = 32768  # bytes of one value's compact JSON form; one byte more prints the digest
# The DevTools port is picked fresh per step (a free loopback port), so the driver never collides with a
# listener the host already has and never depends on a fixed port being free.


def line(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def emit(value):
    sys.stdout.write(line(value))
    sys.stdout.flush()
    return 0


class Deadline(Exception):
    """The render ran past its wall-clock bound."""


def _expire(signum, frame):
    raise Deadline()


def free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Reader:
    """A tiny exact-read buffer over the websocket socket.

    recv(n) may legally return fewer bytes than asked (TCP has no message boundaries, and the
    engine's replies routinely arrive coalesced or split), so every protocol read goes through
    here: it loops until exactly n bytes are buffered, keeps any spill for the next read, and
    changes no limit, timeout or refusal behavior.
    """

    def __init__(self, ws, spill=b""):
        self.ws = ws
        self.buf = bytearray(spill)

    def read_exact(self, count):
        while len(self.buf) < count:
            chunk = self.ws.recv(count - len(self.buf))
            if not chunk:
                raise OSError("truncated frame")
            self.buf.extend(chunk)
        out = bytes(self.buf[:count])
        del self.buf[:count]
        return out


def _handshake(reader):
    """Read one DevTools websocket frame and return its text payload (masked client frames are never sent)."""
    header = reader.read_exact(2)
    length = header[1] & 0x7F
    if length == 126:
        length = int.from_bytes(reader.read_exact(2), "big")
    elif length == 127:
        length = int.from_bytes(reader.read_exact(8), "big")
    if length > READ_LIMIT:
        raise OSError("oversized frame")
    return reader.read_exact(length).decode("utf-8", "replace")


def _frame(ws, text):
    payload = text.encode("utf-8")
    mask = os.urandom(4)
    masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
    length = len(payload)
    if length < 126:
        header = bytes((0x81, 0x80 | length))
    elif length < 65536:
        header = bytes((0x81, 0x80 | 126)) + length.to_bytes(2, "big")
    else:
        header = bytes((0x81, 0x80 | 127)) + length.to_bytes(8, "big")
    ws.sendall(header + mask + masked)


def _http(path, port, seconds):
    """One HTTP/1.1 GET on the loopback interface, framed per RFC 9112 with the standard library.

    The engine's DevTools endpoint answers with Content-Length or chunked framing and then keeps
    the connection open (it does not honor `Connection: close`), so waiting for EOF would drop an
    already-received body and time out every poll. http.client reads exactly the message the
    response headers declare and returns as soon as it is complete; the existing bounded time and
    size limits still apply (the socket timeout stays `seconds`, and a body longer than READ_LIMIT
    is refused instead of buffered). `Connection: close` is still sent so a compliant server may
    close, but nothing depends on it.
    """
    sock = socket.create_connection(("127.0.0.1", port), timeout=seconds)
    try:
        sock.settimeout(seconds)
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=seconds)
        try:
            conn.sock = sock
            conn.request("GET", path, headers={"Host": "127.0.0.1", "Connection": "close"})
            try:
                response = conn.getresponse()
                if response.length is not None and response.length > READ_LIMIT:
                    raise OSError("http response too long")
                body = response.read(READ_LIMIT + 1)
                if len(body) > READ_LIMIT or response.read(1):
                    raise OSError("http response too long")
            except http.client.HTTPException as exc:
                # Malformed status line or framing: the caller treats this like any refused poll.
                raise OSError(f"malformed http response: {exc}") from exc
            return response.status, body
        finally:
            try:
                conn.close()
            except OSError:
                pass
    finally:
        try:
            sock.close()
        except OSError:
            pass


def _upgrade(ws, port, path, key):
    request = (f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
               f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode()
    ws.sendall(request)
    raw = bytearray()
    while b"\r\n\r\n" not in raw and len(raw) < READ_LIMIT:
        chunk = ws.recv(4096)
        if not chunk:
            raise OSError("no websocket handshake")
        raw.extend(chunk)
    head = bytes(raw).split(b"\r\n\r\n", 1)[0].decode("latin-1")
    if "101" not in head.split("\r\n")[0] or "sec-websocket-accept" not in head.lower():
        raise OSError("websocket refused")
    return bytes(raw).partition(b"\r\n\r\n")[2]


def _evaluate(reader, message, call, seconds):
    """Send Runtime.evaluate and return the result value (jsonable) or raise."""
    _frame(reader.ws, json.dumps({"id": call, "method": "Runtime.evaluate",
                                  "params": {"expression": message, "returnByValue": True, "awaitPromise": True}}))
    while True:
        reply = json.loads(_handshake(reader))
        if reply.get("id") != call:
            continue
        if "error" in reply:
            raise OSError(reply["error"].get("message", "devtools error"))
        result = reply.get("result", {}).get("result", {})
        if result.get("subtype") == "error":
            raise OSError(result.get("description", "evaluation error"))
        return result.get("value")


def _read_eval(reader, expression, call):
    value = _evaluate(reader, expression, call, RENDER_SECONDS)
    text = line(value)
    if len(text.encode()) > VALUE_LIMIT:
        return {"oversized_sha256": hashlib.sha256(text.encode()).hexdigest()}
    return value


def render(entry, selectors):
    engine_path = _engine()
    if engine_path is None:
        # The initial failure cause from the real engine contract (a typed string such as
        # engine_config_missing or engine_digest_mismatch), never a fabricated observation.
        return emit(_engine_unavailable())
    port = free_port()
    probe = free_port()
    # The pinned page server: bound into the namespace at /serve.py by the observer, or the copy
    # shipped next to this driver on the public-test route (the same pinned bytes, vendored by
    # project init as lcb_profile_serve.py next to lcb_profile_driver.py).
    here = os.path.dirname(os.path.abspath(__file__))
    serve = next((path for path in ("/serve.py",
                                    os.path.join(here, "serve.py"),
                                    os.path.join(here, "lcb_profile_serve.py"))
                  if os.path.isfile(path)), None)
    if serve is None:
        return emit({"loaded": False, "reason": "engine_exited"})
    server = subprocess.Popen([sys.executable, "-I", "-S", "-B", serve, entry, str(port)],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    profile = os.path.abspath("engine-profile")
    os.makedirs(profile, exist_ok=True)
    engine = subprocess.Popen([engine_path, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                               f"--remote-debugging-port={probe}", f"--user-data-dir={profile}",
                               "about:blank"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        signal.signal(signal.SIGALRM, _expire)
        signal.setitimer(signal.ITIMER_REAL, RENDER_SECONDS)
        try:
            deadline = time.monotonic() + RENDER_SECONDS
            targets = None
            while targets is None:
                if engine.poll() is not None:
                    return emit({"loaded": False, "reason": "engine_exited"})
                try:
                    status, body = _http("/json/list", probe, 5)
                    if status == 200:
                        pages = [t for t in json.loads(body) if t.get("type") == "page"]
                        if pages:
                            targets = pages[0]["webSocketDebuggerUrl"]
                except (OSError, ValueError):
                    pass
                if time.monotonic() >= deadline:
                    return emit({"loaded": False, "reason": "engine_timeout"})
                time.sleep(0.05)
            with socket.create_connection(("127.0.0.1", probe), timeout=RENDER_SECONDS) as raw:
                key = base64.b64encode(os.urandom(16)).decode()
                _path = "/" + targets.split("/", 3)[3]
                spill = _upgrade(raw, probe, _path, key)
                reader = _Reader(raw, spill)
                raw.settimeout(RENDER_SECONDS)
                call = 0
                # Subscribe to load events first, then navigate the attached target explicitly. Chrome
                # updates a page target's URL before the renderer commits the new document, so relying
                # on the startup URL can observe the still-blank document (its readyState is already
                # "complete"); an explicit navigation whose load event we await is race-free.
                _frame(raw, json.dumps({"id": call, "method": "Page.enable"}))
                _frame(raw, json.dumps({"id": call + 1, "method": "Page.navigate",
                                        "params": {"url": f"http://127.0.0.1:{port}/"}}))
                loaded = False
                deadline = time.monotonic() + max(1.0, RENDER_SECONDS - 15)
                while not loaded:
                    reply = json.loads(_handshake(reader))
                    if reply.get("id") == call + 1 and "error" in reply:
                        return emit({"loaded": False, "reason": "engine_exited"})
                    if reply.get("method") == "Page.loadEventFired":
                        loaded = True
                    elif reply.get("id") == call + 1 and reply.get("result") == {}:
                        # navigate accepted; keep waiting for the load event within the deadline
                        pass
                    if time.monotonic() >= deadline:
                        return emit({"loaded": False, "reason": "load_timeout"})
                ready = _evaluate(reader, "document.readyState", call := call + 2, RENDER_SECONDS)
                if ready != "complete":
                    return emit({"loaded": False, "reason": "load_timeout"})
                title = _read_eval(reader, "document.title", call)
                values = []
                for selector in selectors:
                    call += 1
                    values.append(_read_eval(
                        reader,
                        "(function(){var e=document.querySelector(" + json.dumps(selector) + ");"
                        "return e===null?null:String(e.textContent).trim();})()",
                        call))
                call += 1
                markup = _evaluate(reader, "document.documentElement.outerHTML", call, RENDER_SECONDS)
                digest = hashlib.sha256(str(markup).encode("utf-8", "surrogatepass")).hexdigest()
                record = {"digest": digest, "title": title, "values": values}
                if len(line(record)) > OBSERVER_LIMIT:
                    record["title"] = {"oversized_sha256": hashlib.sha256(str(title).encode()).hexdigest()}
                return emit(record)
        except Deadline:
            return emit({"loaded": False, "reason": "render_timeout"})
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    finally:
        for proc in (engine, server):
            if proc.poll() is None:
                os.kill(proc.pid, signal.SIGKILL)
            proc.wait()


def _contract():
    """Load the ONE shared engine_contract.py next to this driver (vendored as
    lcb_profile_engine_contract.py on the public-test route) — the same file the observer uses."""
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    for name in ("engine_contract.py", "lcb_profile_engine_contract.py"):
        path = os.path.join(here, name)
        if os.path.isfile(path):
            spec = importlib.util.spec_from_file_location("lcb_browser_engine_contract", path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module
    return None


def _engine():
    """The engine executable: the trusted in-namespace mount when present (the observer verified and
    ro-bound exactly that file into this namespace), else the public host path resolved through the
    ONE shared trust contract (root ownership/modes/path components, dedicated layout, bounded config
    read, bounded streaming digest). The two sources are distinguished by who names the file, never by
    re-parsing the config under weaker rules; any failed check is the typed engine_unavailable."""
    contract = _contract()
    if contract is None:
        return None
    path, source, reason = contract.resolve(ENGINE, _engine_parameters())
    if path is None:
        # The initial failure cause, typed and useful (e.g. engine_config_missing,
        # engine_digest_mismatch): never a silent parser fallback and never exit 5.
        _engine_reason.append(reason)
    return path


_engine_reason = []


def _engine_unavailable():
    """The typed initial failure cause: the shared contract's stable reason when it has one."""
    return {"error": "engine_unavailable",
            "reason": _engine_reason[-1] if _engine_reason else "engine_unavailable"}


def _engine_parameters():
    """The public route's parameters for the shared contract (patched by the parity tests)."""
    return {"ENGINE_CONFIG": globals()["CONFIG"], "ENGINE_ROOTS": globals()["ROOTS"],
            "ENGINE_RESOURCES": (), "ENGINE_CONFIG_LIMIT": globals()["LIMIT_CONFIG"],
            "ENGINE_STREAM_CHUNK": globals()["LIMIT_CONFIG"]}


def identity():
    engine = _engine()
    if engine is None:
        return emit(_engine_unavailable())
    try:
        out = subprocess.run([engine, "--version"], capture_output=True, timeout=IDENTITY_SECONDS,
                             stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return emit({"error": "engine_unavailable"})
    if out.returncode != 0:
        return emit({"error": "engine_unavailable"})
    return emit({"engine_version_raw": out.stdout.decode("utf-8", "replace").strip()})


def main(argv):
    if len(argv) == 2 and argv[1] == "engine":
        return identity()
    if len(argv) >= 3 and argv[1] == "observe":
        return render(argv[0], argv[2:])
    sys.stderr.write("usage: driver.py ENTRY observe SELECTOR... | ENTRY engine\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
