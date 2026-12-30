"""Part B: `lcb project build` with its own checks and retries beside plain Pi with tools, one contract, three formats."""

import http.client
import http.server
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import box
import indep
import run

W = box.W
LCB = W / "lcb"
PY = "/usr/bin/python3"
PLAIN = "Read project/contract.json and implement the command line program it specifies in this repository. The storage format is {fmt}: {hint}. An internal blank line in an import rejects the batch; a trailing newline is valid. The owner approved the contract. Do not change project/contract.json or tests/test_records.py. Work without asking questions, because nobody can answer. There is no network. `python3 -B -m unittest discover -s tests` runs the first test. You are done when the program meets the whole contract."
HINT = {
    "json": "a UTF-8 JSON array of records",
    "jsonl": "one UTF-8 JSON object per line",
    "sqlite": "SQLite with table records, TEXT columns id and value",
}


def ask(text, seed, stats, thinking):
    """One turn through the same single-request relay as the agent runs."""
    d = Path(tempfile.mkdtemp(prefix="b", dir=W / "tmp"))
    srv = run.relay(d / "s", seed, stats)
    try:
        import socket

        c = http.client.HTTPConnection("x", timeout=1900)
        c.sock = socket.socket(socket.AF_UNIX)
        c.sock.connect(str(d / "s"))
        body = {
            "messages": [{"role": "user", "content": text}],
            "temperature": 1.0,
            "top_p": 1.0,
            "reasoning_effort": "none" if thinking == "off" else thinking,
        }
        c.request("POST", "/v1/chat/completions", json.dumps(body), {"Content-Type": "application/json"})
        r = c.getresponse()
        raw = r.read().decode()
        if r.status != 200:
            return None, raw[:300]
        out, fin = "", None
        for line in raw.splitlines():
            if line.startswith("data: {"):
                for ch in json.loads(line[6:]).get("choices", []):
                    out += (ch.get("delta") or {}).get("content") or ""
                    fin = ch.get("finish_reason") or fin
        return out, fin
    finally:
        srv.shutdown()
        srv.server_close()
        shutil.rmtree(d)


def host(seed, stats, thinking):
    """The session API that `project build` talks to. The adapter pins the label glm-5.3; the model behind it is deepseek."""
    S = {}

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, data):
            b = json.dumps({"data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            parts = self.path.split("?")[0].split("/")[3:]
            if not parts:
                S.setdefault(body["id"], {"info": body, "msgs": []})
                return self.send(S[body["id"]]["info"])
            s = S[parts[0]]
            if not s["msgs"]:
                s["msgs"] = [{"id": body["id"], "type": "user", "text": body["text"]}]

                def work():
                    text, fin = ask(body["text"], seed + len(S), stats, thinking)
                    m = s["info"]["model"]
                    if text is None:
                        s["msgs"] += [{"id": "i", "type": "idle", "outcome": "failed", "error": fin}]
                    else:
                        s["msgs"] += [
                            {
                                "id": "a" + body["id"],
                                "type": "assistant",
                                "model": m,
                                "finish": fin,
                                "content": [{"type": "text", "text": text}],
                                "tokens": {},
                            },
                            {"id": "i", "type": "idle", "outcome": "succeeded"},
                        ]

                threading.Thread(target=work, daemon=True).start()
            self.send({"id": body["id"], "sessionID": parts[0]})

        def do_GET(self):
            sid = self.path.split("?")[0].split("/")[3]
            msgs = S[sid]["msgs"]
            self.send([m for m in msgs if m["type"] == "user"] if "type=user" in self.path else msgs[::-1])

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def cli(*a, **k):
    return subprocess.run(
        [PY, "-B", str(LCB / "scripts/lcb.py"), *a],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin", "HOME": str(W / "tmp"), "LANG": "C.UTF-8"},
        **k,
    )


def cell(arm, fmt, seed, out, thinking):
    out.mkdir(parents=True)
    stats = dict(requests=0, prompt=0, completion=0, model_seconds=0.0, exhausted=False)
    brief = out / "brief.json"
    brief.write_text(json.dumps({"profile": "records-cli-v1", "storage_format": fmt}))
    repo = out / "work"
    repo.mkdir()
    t0 = time.monotonic()
    note = ""
    if arm == "lcb":
        srv = host(seed, stats, thinking)
        for _ in range(12):
            p = cli(
                "--repo",
                str(repo),
                "project",
                "build",
                "--server",
                f"http://127.0.0.1:{srv.server_port}",
                "--brief",
                str(brief),
                "--wait-seconds",
                "600",
                timeout=3000,
            )
            if "wait_timeout" not in p.stdout + p.stderr:
                break
        srv.shutdown()
        (out / "build.json").write_text(p.stdout + p.stderr)
        try:
            d = json.loads(p.stdout)
            r = d.get("run", {})
            note = d.get("status") or d.get("code")
            tries = {
                k: [a["status"] + ":" + str(a.get("reason")) for a in v["attempts"]]
                for k, v in r.get("completed", {}).items()
            }
            c = r.get("claim")
            tries.update(
                {c["task"] + "*": [a["status"] + ":" + str(a.get("reason")) for a in c["attempts"]]} if c else {}
            )
        except Exception:
            tries = {}
            note = f"exit {p.returncode}"
    else:
        cli("--repo", str(repo), "project", "init", "--brief", str(brief))
        tries = {}
        note = pi(repo, PLAIN.format(fmt=fmt, hint=HINT[fmt]), seed, stats, out, thinking)
        run.git(repo, "add", "-A")
        run.git(repo, "commit", "-q", "--allow-empty", "-m", "Work")
    env = dict(os.environ, MATRIX_PACKAGE=str(LCB))
    wall = time.monotonic() - t0
    j = subprocess.run(
        [PY, "-B", str(Path(__file__).resolve().parents[1] / "release_matrix/judge.py"), fmt, str(seed), "full"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=200,
    )
    try:
        rep = json.loads(j.stdout)
    except ValueError:
        rep = {"error": (j.stderr or j.stdout)[-300:], "checks": {}}
    row = {
        "arm": arm,
        "fmt": fmt,
        "seed": seed,
        "passed": bool(rep["checks"]) and all(rep["checks"].values()),
        "checks": rep["checks"],
        "judge_error": rep.get("error"),
        "second": indep.check(repo, fmt, seed + 5000),
        "note": note,
        "tries": tries,
        "wall": round(wall, 1),
        **stats,
    }
    (out / "row.json").write_text(json.dumps(row))
    return row


def pi(repo, text, seed, stats, out, thinking):
    d = Path(tempfile.mkdtemp(prefix="s", dir=W / "tmp"))
    srv = run.relay(d / "s", seed, stats)
    home = out / "pi"
    home.mkdir()
    conf = json.loads((Path.home() / ".pi/agent/models.json").read_text())
    m = (conf.get("providers") or conf)["vllm"]["models"][0]
    (home / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "vllm": {
                        "baseUrl": "http://127.0.0.1:8002/v1",
                        "api": "openai-completions",
                        "apiKey": "none",
                        "models": [m],
                    }
                }
            }
        )
    )
    (home / "settings.json").write_text("{}")
    (out / "inner.py").write_text(run.INNER)
    extra = [
        "--ro-bind",
        str(run.PI),
        "/opt/pi",
        "--ro-bind",
        str(run.NODE),
        "/opt/bin/node",
        "--bind",
        str(d),
        "/run/m",
        "--bind",
        str(home),
        "/tmp/home/.pi/agent",
        "--ro-bind",
        str(out / "inner.py"),
        "/opt/inner.py",
    ]
    args = [
        "/opt/pi/node_modules/.bin/pi",
        "--mode",
        "json",
        "--provider",
        "vllm",
        "--model",
        run.MODEL,
        "--thinking",
        thinking,
        "--no-session",
        "--no-extensions",
        "--no-mcp",
        "--no-prompt-templates",
        "--no-themes",
        "--no-context-files",
        "--offline",
        "--no-skills",
    ]
    with (out / "events.jsonl").open("wb") as f, (out / "stderr.txt").open("wb") as e:
        p = subprocess.Popen(
            box.argv(repo, extra, [("PI_OFFLINE", "1")]) + ["--", PY, "/opt/inner.py", *args, text],
            stdout=f,
            stderr=e,
            stdin=subprocess.DEVNULL,
        )
        try:
            code = p.wait(run.CAP["wall"])
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            code = 124
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(d)
    return f"exit {code}"


if __name__ == "__main__":
    spec = json.loads(Path(sys.argv[1]).read_text())
    run.CAP.update(spec["caps"])
    root = W / "runs" / spec["name"]
    jobs = []
    for i, s in enumerate(spec["seeds"]):
        for fmt in ("json", "jsonl", "sqlite"):
            jobs += [(a, fmt, s) for a in (("plain", "lcb") if i % 2 else ("lcb", "plain"))]

    def go(j):
        out = root / "-".join(map(str, j))
        if (out / "row.json").exists():
            return
        if out.exists():
            shutil.rmtree(out)
        try:
            r = cell(*j, out, spec["thinking"])
        except Exception as exc:
            r = {"arm": j[0], "fmt": j[1], "seed": j[2], "crash": repr(exc)[:300]}
        print(json.dumps(r), flush=True)

    with ThreadPoolExecutor(spec.get("workers", 3)) as ex:
        list(ex.map(go, jobs))
