"""browser-static-v1 page server: serve the bound read-only snapshot entry over loopback, one page.

Bound into the namespace at /serve.py by the observer together with the pinned driver; serves only the
entrypoint file (the snapshot is read-only, so the page cannot change what was loaded), with a fixed
Content-Type and no directory listing, and answers only while the driver's step runs.
"""
import http.server
import socketserver
import sys


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path not in ("/", "/index.html"):
            self.send_error(404)
            return
        try:
            with open(ENTRY, "rb") as stream:
                data = stream.read(READ_CAP + 1)
        except OSError:
            self.send_error(404)
            return
        if len(data) > READ_CAP:
            self.send_error(413)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class Server(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """Threaded (http.server docs: normal browsers hold connections open before requesting)."""

    allow_reuse_address = True
    daemon_threads = True


READ_CAP = 1 << 20
ENTRY = sys.argv[1] if len(sys.argv) > 2 else ""
Server(("127.0.0.1", int(sys.argv[2])), Handler).serve_forever()
