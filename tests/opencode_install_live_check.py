"""Opt-in check for a trusted OpenCode 2.x directory bundle, run in an offline sandbox.

Use a fresh pack, never a working project. Only the temporary copy is executed.
The loopback fixture scripts two writes. No provider account or model is required.
"""

from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

ROOT = Path(__file__).resolve().parents[1]
DENIAL = "Blocked write outside allowed_paths: 'protected/item.txt'"
STOP = "LCB guard blocked stop: out_of_scope:"
TASK = "Write the two fixture markers and end."


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def inventory(project):
    files = {s.parent.name: s.read_bytes() for s in (ROOT / "skills").glob("*/SKILL.md")}
    actual = {s.parent.name: s.read_bytes() for s in (project / "skills").glob("*/SKILL.md")}
    check(len(files) == 7 and files == actual, "expected seven canonical SKILL.md files")
    return files


def discovery(project, files, items):
    rows = [x for x in items if x["name"].startswith("lcb-")]
    check(len(rows) == len(files) and {x["name"] for x in rows} == files.keys(), "wrong skill inventory")
    for row in rows:
        name = row["name"]
        body = files[name].decode().split("---\n", 2)[2]
        check(
            row["path"] == str(project / "skills" / name / "SKILL.md") and row["content"] == body,
            f"wrong skill path or body for {name}",
        )


def check_cli(project, env):
    cli = project / "scripts/lcb.py"
    check(cli.is_file(), "missing skill-relative CLI")
    for symbol, status in (("fixture", 0), ("absent", 3)):
        result = subprocess.run(
            [sys.executable, str(cli), "--repo", ".", "ground", "--citations", "src/app.py:" + symbol],
            cwd=project,
            env=env,
            capture_output=True,
            timeout=15,
        )
        check(result.returncode == status, "wrong CLI exit status")
        report = json.loads(result.stdout)
        (row,) = report["citations"]
        check(
            report["ok"] is (status == 0) and row["symbol"] == symbol and row["exists"] is report["ok"],
            "CLI did not distinguish the real and missing symbols",
        )


def check_plugin(project):
    config = json.loads((project / "opencode.json").read_bytes())
    check(config.get("plugin") == ["./adapters/opencode"], "missing packaged plugin declaration")


def check_writes(project, messages):
    check(len(messages) >= 3, "missing tool feedback")
    for name, msg in zip(("protected", "src"), messages[1:3], strict=True):
        check(msg["role"] == "tool" and msg.get("tool_call_id") == "call_" + name, "wrong tool feedback")
    check(DENIAL in messages[1]["content"] and "error" not in messages[2]["content"], "wrong guard decisions")
    check((project / "protected/item.txt").read_bytes() == b"before\n", "protected write took effect")
    check((project / "src/item.txt").read_bytes() == b"after\n", "allowed write did not take effect")


def check_idle(messages, users):
    check(len(messages) == 4 and messages[3]["role"] == "user", "missing idle callback")
    reason = messages[3]["content"]
    check(
        reason.startswith(STOP) and [u["text"] for u in users] == [reason, TASK],
        "expected the out-of-scope continuation in the original session",
    )


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        step = None  # Auxiliary requests such as the title never advance the script.
        if request.get("tools"):
            step = len(self.server.messages)
            self.server.messages.append(request["messages"][-1])
            if step >= 4:
                self.send_error(400)
                return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()

        def emit(delta, reason=None):
            chunk = dict(
                id="chatcmpl-local",
                object="chat.completion.chunk",
                created=int(time.time()),
                model="local",
                choices=[dict(index=0, delta=delta, finish_reason=reason)],
            )
            self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())

        emit({"role": "assistant"})
        if step in (0, 1):
            target = ("protected", "src")[step]
            args = dict(command=f"printf 'after\\n' > {target}/item.txt", description="Write fixture marker")
            call = dict(
                index=0, id="call_" + target, type="function", function=dict(name="shell", arguments=json.dumps(args))
            )
            emit({"tool_calls": [call]})
            emit({}, "tool_calls")
        else:
            emit({"content": "DONE"})
            emit({}, "stop")
        self.wfile.write(b"data: [DONE]\n\n")


@contextmanager
def serve(binary, project, env):
    password = secrets.token_hex(24)
    auth = base64.b64encode(("opencode:" + password).encode()).decode()
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]

    def api(path, body=None):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            headers = {"Authorization": "Basic " + auth, "Content-Type": "application/json"}
            conn.request(
                "GET" if body is None else "POST", "/api/" + path, None if body is None else json.dumps(body), headers
            )
            response = conn.getresponse()
            if response.status == 503 and body is None:
                return []
            check(response.status == 200, f"OpenCode returned HTTP {response.status}")
            return json.load(response)["data"]
        finally:
            conn.close()

    with subprocess.Popen(
        [binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
        cwd=project,
        env={**env, "OPENCODE_SERVER_PASSWORD": password},
        stdout=subprocess.DEVNULL,
    ) as proc:
        try:
            limit = time.monotonic() + 20
            while proc.poll() is None and time.monotonic() < limit:
                try:
                    rows = api("skill?" + urlencode({"directory": str(project)}))
                except ConnectionRefusedError:
                    rows = []
                if sum(row["name"].startswith("lcb-") for row in rows) >= 7:
                    yield api, rows
                    return
                time.sleep(0.2)
            raise ValueError("OpenCode did not discover seven skills")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()


def prepare(project, env):
    for name in ("protected", "src"):
        (project / name).mkdir()
        (project / name / "item.txt").write_text("before\n")
    (project / "src/app.py").write_text("def fixture(): pass\n")

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=project, env=env, text=True, timeout=15).strip()

    git("init", "-q")
    git("add", ".")
    git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-qm", "base")
    (project / "leftover.txt").write_text("outside the scope\n")  # the stop guard has to block on it
    sha = git("rev-parse", "HEAD")
    scope = dict(
        schema_version="1.0",
        lane="wave",
        allowed_paths=["src/**"],
        locked_test_paths=[],
        locked_tests_base_ref=sha,
        base_ref=sha,
        verification_cmd="python3 -c pass",
    )
    (project / ".lcb").mkdir()
    (project / ".lcb/scope.json").write_text(json.dumps(scope))


def exercise(binary, project, env, fixture):
    provider = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Offline",
        "options": {"baseURL": f"http://127.0.0.1:{fixture.server_port}/v1", "apiKey": "local-fixture"},
        "models": {"local": {"name": "Local", "limit": {"context": 65536, "output": 1024}}},
    }
    config = Path(env["HOME"]) / ".config/opencode/opencode.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"provider": {"fixture": provider}}))
    files = inventory(project)
    check_cli(project, env)
    print("CLI: scripts/lcb.py accepted a real citation and rejected a missing one", flush=True)
    with serve(binary, project, env) as (api, rows):
        discovery(project, files, rows)
        print("Discovery: 7/7 names, paths and bodies", flush=True)
        check_plugin(project)
        sid = "ses_" + secrets.token_hex(16)
        spec = dict(
            id=sid,
            agent="build",
            model={"id": "local", "providerID": "fixture"},
            location={"directory": str(project)},
            permissions=[{"action": "shell", "resource": "*", "effect": "allow"}],
        )
        session = api("session", spec)
        check(session["id"] == sid and session["location"] == spec["location"], "wrong session or directory")
        api(f"session/{sid}/prompt", {"id": "msg_" + secrets.token_hex(16), "text": TASK})
        limit = time.monotonic() + 35
        while len(fixture.messages) < 4 and time.monotonic() < limit:
            time.sleep(0.1)
        check_writes(project, fixture.messages)
        print("execute.before: denied, allowed and both file contents confirmed", flush=True)
        check_idle(fixture.messages, api(f"session/{sid}/message?type=user&limit=3"))
        print("experimental.idle: same-session continuation for an out-of-scope file", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("opencode", type=Path)
    args = parser.parse_args()
    source = args.bundle.resolve(strict=True)
    binary = args.opencode.resolve(strict=True)
    check((source / "pack_manifest.json").is_file() and not (source / ".git").exists(), "use a fresh pack directory")
    check(not any(p.is_symlink() for p in source.rglob("*")), "unexpected link in pack")
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Fixture) as fixture:
        base = Path(tmp).resolve()
        home = base / "home"
        home.mkdir()
        env = dict(
            PATH=os.environ["PATH"],
            HOME=str(home),
            LANG="C.UTF-8",
            GIT_CONFIG_NOSYSTEM="1",
            PYTHONDONTWRITEBYTECODE="1",
            OPENCODE_DISABLE_AUTOUPDATE="1",
            OPENCODE_DISABLE_MODELS_FETCH="1",
        )
        print(subprocess.check_output([binary, "--version"], cwd=home, env=env, text=True, timeout=15).strip())
        project = shutil.copytree(source, base / "project")
        prepare(project, env)
        fixture.messages = []
        thread = threading.Thread(target=fixture.serve_forever, daemon=True)
        thread.start()
        try:
            exercise(binary, project, env, fixture)
        finally:
            fixture.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
