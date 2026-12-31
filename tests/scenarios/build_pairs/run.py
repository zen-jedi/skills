"""Paired agent runs. One model request at a time over all workers; judged by the authors' tests."""

import hashlib
import http.client
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import box

W = box.W
HOST = (os.environ["BUILD_PAIRS_HOST"], 8002)
MODEL = "deepseek-v4.1-flash"
CAP = {"requests": 60, "completion": 60000, "wall": 3600, "reply": 8192}
THINK = "off"
PI = Path.home() / ".pi/agent/install/releases/1.12.0"
NODE = Path.home() / ".nvm/versions/node/v24.16.0/bin/node"
LOCK = threading.Lock()
LAST = [0.0]


def quiet():
    c = http.client.HTTPConnection(*HOST, timeout=8)
    c.request("GET", "/metrics")
    body = c.getresponse().read().decode()
    c.close()
    names = ("vllm:num_requests_waiting", "vllm:kv_cache_usage_perc")
    got = dict.fromkeys(names, 0.0)
    for line in body.splitlines():
        if line.split("{")[0] in names:
            got[line.split("{")[0]] += float(line.split()[-1])
    if names[0] + "{" not in body:
        return False
    server = got[names[0]] == 0 and got[names[1]] < 0.1
    free = next(int(x.split()[1]) for x in open("/proc/meminfo") if x.startswith("MemAvailable")) >> 20
    return server and os.getloadavg()[0] < 80 and free > 8


def calm():
    try:
        return quiet()
    except OSError:
        return False


def finish(process, stats):
    """The wall limit counts the agent's own time, not the time spent waiting for a free server."""
    start = time.monotonic()
    while True:
        try:
            return process.wait(5)
        except subprocess.TimeoutExpired:
            now = time.monotonic()
            waiting = stats.get("waited", 0.0) + (now - stats["since"] if "since" in stats else 0.0)
            if now - start - waiting > CAP["wall"]:
                process.kill()
                process.wait()
                return 124


class Relay(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def relay(path, seed, stats):
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def address_string(self):
            return "unix"

        def fail(self, code, text):
            b = json.dumps({"error": {"message": text, "type": "invalid_request_error"}}).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(b)
            self.close_connection = True

        def alive(self):
            self.wfile.write(b": waiting\n\n")
            self.wfile.flush()

        def waited(self):
            stats["waited"] = stats.get("waited", 0.0) + time.monotonic() - stats.pop("since", time.monotonic())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if not self.path.endswith("/chat/completions"):
                return self.fail(404, "no such route")
            if stats["requests"] >= CAP["requests"] or stats["completion"] >= CAP["completion"]:
                stats["exhausted"] = True
                return self.fail(400, "run budget exhausted")
            body.update(
                model=MODEL,
                seed=seed,
                max_tokens=min(CAP["reply"], CAP["completion"] - stats["completion"]),
                stream=True,
                stream_options={"include_usage": True},
            )
            body.pop("max_completion_tokens", None)
            # The answer starts at once and carries comment lines while it waits for its turn. Otherwise the
            # client gives up on a slow start and sends the same request again.
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            stats["since"] = time.monotonic()
            try:
                while not LOCK.acquire(timeout=10):
                    self.alive()
            except OSError:
                return self.waited()
            try:
                while not calm():
                    self.alive()
                    time.sleep(3)
            except OSError:
                LOCK.release()
                return self.waited()
            self.waited()
            try:
                t1 = time.monotonic()
                stats["requests"] += 1
                try:
                    c = http.client.HTTPConnection(*HOST, timeout=600)
                    c.request("POST", "/v1/chat/completions", json.dumps(body), {"Content-Type": "application/json"})
                    r = c.getresponse()
                    if r.status != 200:
                        text = r.read(3000).decode(errors="replace")
                        stats["error"] = f"{r.status} {text[:300]}"
                        self.wfile.write(b'data: {"error": {"message": "server error"}}\n\n')
                        return
                    usage = None
                    for line in r:
                        if line.startswith(b"data: {") and b'"usage"' in line:
                            u = json.loads(line[6:]).get("usage")
                            usage = u or usage
                        try:
                            self.wfile.write(line)
                            self.wfile.flush()
                        except OSError:
                            pass
                    c.close()
                except OSError as exc:
                    stats["error"] = "transport " + repr(exc)[:200]
                    return
                finally:
                    stats["model_seconds"] += time.monotonic() - t1
            finally:
                LOCK.release()
            if usage:
                stats["prompt"] += usage["prompt_tokens"]
                stats["completion"] += usage["completion_tokens"]
            else:
                stats["error"] = "no usage"

    server = Relay(str(path), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


INNER = r"""
import socket,threading,subprocess,sys,os
def pump(a,b):
    try:
        while d:=a.recv(65536): b.sendall(d)
    except OSError: pass
    try: b.shutdown(1)
    except OSError: pass
s=socket.socket(); s.setsockopt(1,2,1); s.bind(("127.0.0.1",8002)); s.listen(16)
def serve():
    while True:
        c,_=s.accept(); u=socket.socket(socket.AF_UNIX); u.connect("/run/m/s")
        for x,y in ((c,u),(u,c)): threading.Thread(target=pump,args=(x,y),daemon=True).start()
threading.Thread(target=serve,daemon=True).start()
sys.exit(subprocess.run(sys.argv[1:],stdin=subprocess.DEVNULL).returncode)
"""
PROMPT = """This repository is a Python library. In `{module}` the bodies of these functions were removed and now raise NotImplementedError:
{names}

Implement all of them. The owner-approved specification is their signatures and docstrings, the rest of the repository and its documentation. Keep every public name and signature. After you finish, the maintainers run their own test suite, which is not in this checkout.

Work in this checkout without asking questions, because nobody can answer. There is no network. `python3 -m pytest` works. You are done when every listed function is implemented in `{module}`."""


def prompt(task):
    return PROMPT.format(module=task["module"], names="\n".join(f"- `{f}`" for f in task["functions"]))


def git(cwd, *a):
    return subprocess.run(
        ["git", "-c", "user.name=dev", "-c", "user.email=dev@example.invalid", *a],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        errors="replace",
    ).stdout


def source(task):
    return W / "src" / task["repo"].split("github.com/")[1].replace("/", "+")


def prepare(task, work):
    import gen

    src = source(task)
    assert git(src, "rev-parse", "HEAD").strip() == task["sha"]
    shutil.copytree(
        src,
        work,
        symlinks=True,
        ignore=shutil.ignore_patterns(".git", "__pycache__", "AGENTS.md", "CLAUDE.md", ".claude", ".agents", ".lcb"),
    )
    text = (work / task["module"]).read_text(encoding="utf-8")
    chosen = [f for f in gen.functions(text) if f[0] in set(task["functions"])]
    new, _ = gen.stub(text, chosen)
    assert hashlib.sha256(new.encode()).hexdigest() == task["stub_sha256"]
    (work / task["module"]).write_text(new, encoding="utf-8")
    for h in task["hidden"]:
        (work / h).unlink()
    git(work, "init", "-q", "-b", "main")
    git(work, "config", "user.name", "dev")
    git(work, "config", "user.email", "dev@example.invalid")
    git(work, "add", "-A", "-f")
    git(work, "commit", "-q", "-m", "Start")
    return git(work, "rev-parse", "HEAD").strip()


def changed(work, base):
    git(work, "add", "-A", "-f")
    return [
        x
        for x in git(
            work, "-c", "core.quotepath=off", "diff", "--cached", "--name-only", "--no-renames", base
        ).splitlines()
    ]


def judge(task, work, base):
    from gen import testfile

    files = changed(work, base)
    with tempfile.TemporaryDirectory(dir=W / "tmp") as tmp:
        room = Path(tmp) / "r"
        shutil.copytree(source(task), room, symlinks=True, ignore=shutil.ignore_patterns(".git"))
        for f in {task["module"], *files}:
            if (
                not f.endswith(".py")
                or testfile(f)
                or re.search(r"(^|/)(conftest|sitecustomize|pytest)\.py$|(^|/)tests?/|^\.lcb/", f)
            ):
                continue
            if (work / f).is_file() and not (work / f).is_symlink():
                (room / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / f, room / f)
            elif (room / f).exists() and f != task["module"]:
                (room / f).unlink()
        res = box.tests(room, task["run"], 90)
    bad = [k for k in task["f2p"] if res.get(k) != "passed"]
    broke = [k for k in task["p2p"] if res.get(k) != "passed"]
    return {
        "passed": not bad and not broke,
        "f2p_failed": len(bad),
        "f2p": len(task["f2p"]),
        "p2p_failed": len(broke),
        "first": (bad + broke)[:3],
        "harness": res.get("HARNESS", "")[:200],
        "files": files[:20],
    }


def agent(task, arm, seed, out, lcb):
    out.mkdir(parents=True)
    stats = dict(requests=0, prompt=0, completion=0, model_seconds=0.0, exhausted=False)
    work = out / "work"
    base = prepare(task, work)
    shutil.copytree(work / ".git", out / "git")
    sockdir = Path(tempfile.mkdtemp(prefix="s", dir=W / "tmp"))
    server = relay(sockdir / "s", seed, stats)
    home = out / "pi"
    home.mkdir()
    conf = json.loads((Path.home() / ".pi/agent/models.json").read_text())
    model = (conf.get("providers") or conf)["vllm"]["models"][0]
    (home / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "vllm": {
                        "baseUrl": "http://127.0.0.1:8002/v1",
                        "api": "openai-completions",
                        "apiKey": "none",
                        "models": [model],
                    }
                }
            }
        )
    )
    (home / "settings.json").write_text("{}")
    extra = [
        "--ro-bind",
        str(PI),
        "/opt/pi",
        "--ro-bind",
        str(NODE),
        "/opt/bin/node",
        "--bind",
        str(sockdir),
        "/run/m",
        "--bind",
        str(home),
        "/tmp/home/.pi/agent",
    ]
    args = [
        "/opt/pi/node_modules/.bin/pi",
        "--mode",
        "json",
        "--provider",
        "vllm",
        "--model",
        MODEL,
        "--thinking",
        THINK,
        "--no-session",
        "--no-extensions",
        "--no-mcp",
        "--no-prompt-templates",
        "--no-themes",
        "--no-context-files",
        "--offline",
        "--no-skills",
    ]
    text = prompt(task)
    env = [("PI_OFFLINE", "1")]
    if arm != "plain":
        extra += ["--ro-bind", str(lcb), "/opt/lcb"]
        env.append(("LCB_ROOT", "/opt/lcb"))
        args += ["--skill", "/opt/lcb/skills"]
        text = "/skill:lcb-greenfield-build " + text
    (out / "inner.py").write_text(INNER)
    extra += ["--ro-bind", str(out / "inner.py"), "/opt/inner.py"]
    t0 = time.monotonic()
    cmd = box.argv(work, extra, env) + [
        "--",
        "/usr/bin/prlimit",
        "--core=0",
        "--fsize=200000000",
        "/usr/bin/python3",
        "/opt/inner.py",
        *args,
        text,
    ]
    with (out / "events.jsonl").open("wb") as f, (out / "stderr.txt").open("wb") as e:
        p = subprocess.Popen(cmd, stdout=f, stderr=e, stdin=subprocess.DEVNULL)
        code = finish(p, stats)
    server.shutdown()
    server.server_close()
    shutil.rmtree(sockdir)
    row = {"task": task["id"], "arm": arm, "seed": seed, "exit": code, "wall": round(time.monotonic() - t0, 1), **stats}
    row["model_seconds"] = round(row["model_seconds"], 1)
    if not (work / ".git" / "HEAD").exists():  # the agent may delete it, which says nothing about its code
        shutil.rmtree(work / ".git", ignore_errors=True)
        shutil.copytree(out / "git", work / ".git")
    shutil.rmtree(out / "git")
    row.update(judge(task, work, base))
    row.update(uses(out / "events.jsonl"))
    (out / "patch.diff").write_text(git(work, "diff", "--cached", base, "--", "*.py", ":!.lcb"), errors="replace")
    shutil.rmtree(work)
    shutil.rmtree(home, ignore_errors=True)
    (out / "row.json").write_text(json.dumps(row))
    return row


def uses(path):
    cmds = []
    final = ""
    for line in path.open(errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "tool_execution_start":
            cmds.append((e.get("toolName"), json.dumps(e.get("args", {}), ensure_ascii=False)))
        if e.get("type") == "message_end" and e.get("message", {}).get("role") == "assistant":
            t = [c.get("text", "") for c in e["message"].get("content", []) if c.get("type") == "text"]
            final = "\n".join(t) or final
    lc = [re.findall(r"lcb\.py(?:\s+--repo\s+\S+)?\s+([a-z-]+(?:\s+[a-z-]+)?)", c) for _, c in cmds]
    return {"tools": len(cmds), "lcb_calls": [x for y in lc for x in y][:30], "final": final[-600:]}


def campaign(tasks, arms, name, lcb, workers=3, reps=1):
    root = W / "runs" / name
    root.mkdir(parents=True, exist_ok=True)
    jobs = []
    for rep in range(reps):
        for i, t in enumerate(tasks):
            seed = rep + int(hashlib.sha256(("s4" + t["id"]).encode()).hexdigest()[:6], 16)
            order = arms if (i + rep) % 2 == 0 else arms[::-1]
            jobs += [(t, a, seed, root / f"{t['id']}.{a}.{rep}") for a in order]

    def go(j):
        t, a, seed, out = j
        if (out / "row.json").exists():
            return json.loads((out / "row.json").read_text())
        if out.exists():
            shutil.rmtree(out)
        try:
            for attempt in range(3):  # only infrastructure failures are repeated, never a model result
                r = agent(t, a, seed, out, lcb)
                if r["requests"] and not r.get("error") and not r["harness"].startswith("124"):
                    break
                out.rename(root / f"infra-{out.name}-{attempt}-{int(time.time())}")
            else:
                r = {"task": t["id"], "arm": a, "crash": "infrastructure: " + str(r.get("error"))}
        except Exception as exc:
            r = {"task": t["id"], "arm": a, "crash": repr(exc)[:300]}
        print(
            json.dumps(
                {
                    k: r.get(k)
                    for k in (
                        "task",
                        "arm",
                        "passed",
                        "f2p_failed",
                        "f2p",
                        "p2p_failed",
                        "requests",
                        "completion",
                        "prompt",
                        "wall",
                        "model_seconds",
                        "exhausted",
                        "error",
                        "crash",
                        "exit",
                        "lcb_calls",
                    )
                }
            ),
            flush=True,
        )
        return r

    with ThreadPoolExecutor(workers) as ex:
        return list(ex.map(go, jobs))


if __name__ == "__main__":
    spec = json.loads(Path(sys.argv[1]).read_text())
    THINK = spec.get("thinking", THINK)
    CAP.update(spec.get("caps", {}))
    campaign(
        box.tasks(spec["round"])[: spec.get("first")],
        spec["arms"],
        spec["name"],
        Path(spec["lcb"]),
        spec["workers"],
        spec["reps"],
    )
