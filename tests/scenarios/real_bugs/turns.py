"""Model turns: one vote per R1 packet, and a plain agent on the same trees. One model request at a time."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "build_pairs"))
import box
import packets
import run

W = packets.W
run.calm = lambda quiet=run.quiet: os.getloadavg()[0] < 48 and _ok(quiet)
PLAIN = """This repository is a Python project. Look for a functional bug in its own code (not in its tests): a place where \
existing behaviour is wrong. Nobody knows in advance whether there is one.

Work without asking questions, because nobody can answer. There is no network. `python3` and `python3 -m pytest` work. \
Do not change the project's files. Report at most 3 bugs, only those you are sure about, in the file \
/work/FINDINGS.json, as a JSON list:
[{"file": "path/to/module.py", "function": "name", "proof": "python code"}]
`proof` is a complete Python script that runs from the repository root. It must exit with an error (a failed assert is \
fine) while the bug is present and finish cleanly once the bug is fixed. If you find no bug, write []. You have \
about 50 steps; write the file before they run out. You are done when the file exists."""


def _ok(quiet):
    try:
        return quiet()
    except OSError:
        return False


def sandbox(work, extra=(), env=()):
    """The sandbox of the build comparison, but with the system packages that R1 sees as well."""
    argv = box.argv(work, extra, env)
    at = argv.index("/usr/lib/python3/dist-packages")
    return [*argv[: at - 1], *argv[at + 1 :], "--"]


def sandboxed(work, cmd, seconds):
    limits = ["/usr/bin/prlimit", "--as=8000000000", "--core=0"]
    try:
        return subprocess.run([*sandbox(work), *limits, *cmd], capture_output=True, timeout=seconds).returncode
    except subprocess.TimeoutExpired:
        return 124


def client(out, work, text, seed, temperature, tools):
    """One isolated Pi process behind the relay of the build comparison."""
    stats = dict(requests=0, prompt=0, completion=0, model_seconds=0.0, exhausted=False)
    sock = Path(tempfile.mkdtemp(prefix="s", dir=W / "tmp"))
    server = run.relay(sock / "s", seed, stats)
    home = out / "pi"
    home.mkdir(parents=True)
    conf = json.loads((Path.home() / ".pi/agent/models.json").read_text())
    model = {**(conf.get("providers") or conf)["vllm"]["models"][0]}
    model["samplingParams"] = {"temperature": temperature, "top_p": 1.0}
    local = {"baseUrl": "http://127.0.0.1:8002/v1", "api": "openai-completions", "apiKey": "none", "models": [model]}
    (home / "models.json").write_text(json.dumps({"providers": {"vllm": local}}))
    (home / "settings.json").write_text("{}")
    (out / "inner.py").write_text(run.INNER)
    (out / "prompt.txt").write_text(text)
    extra = ["--ro-bind", str(run.PI), "/opt/pi", "--ro-bind", str(run.NODE), "/opt/bin/node", "--bind", str(sock)]
    extra += ["/run/m", "--bind", str(home), "/tmp/home/.pi/agent", "--ro-bind", str(out / "inner.py"), "/opt/inner.py"]
    argv = sandbox(work, extra, [("PI_OFFLINE", "1")])
    args = ["/opt/pi/node_modules/.bin/pi", "--mode", "json", "--provider", "vllm", "--model", run.MODEL]
    args += ["--thinking", "off", "--no-session", "--no-extensions", "--no-mcp", "--no-prompt-templates", "--no-themes"]
    args += ["--no-context-files", "--offline", "--no-skills", *([] if tools else ["--no-tools"])]
    limits = ["/usr/bin/prlimit", "--core=0", "--fsize=200000000", "/usr/bin/python3", "/opt/inner.py"]
    start = time.monotonic()
    # A hungry script of the agent is killed inside its own group and cannot take the machine down.
    group = ["systemd-run", "--user", "--scope", "-q", "--collect", "-p", "MemoryMax=8G", "-p", "MemorySwapMax=0"]
    group += ["-p", "OOMPolicy=continue", "--slice", "lcbagents.slice"]
    with (out / "events.jsonl").open("wb") as f, (out / "stderr.txt").open("wb") as e:
        p = subprocess.Popen([*group, *argv, *limits, *args, text], stdout=f, stderr=e, stdin=subprocess.DEVNULL)
        code = run.finish(p, stats)
    server.shutdown()
    server.server_close()
    shutil.rmtree(sock)
    shutil.rmtree(home, ignore_errors=True)
    final = ""
    for line in (out / "events.jsonl").open(errors="replace"):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "message_end" and e.get("message", {}).get("role") == "assistant":
            final = "\n".join(c.get("text", "") for c in e["message"]["content"] if c.get("type") == "text") or final
    return {"exit": code, "wall": round(time.monotonic() - start, 1), "final": final, **stats}


def once(out, go):
    """Only server and transport errors are repeated, never an answer."""
    if (out / "row.json").exists():
        return json.loads((out / "row.json").read_text())
    for _ in range(3):
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        row = go(out)
        if row["requests"] and not row.get("error"):
            break
    (out / "row.json").write_text(json.dumps(row))
    return row


def vote(job):
    cid, tree, seed = job
    envelope = packets.packet(cid, tree)["envelope"]
    out = W / "votes" / f"{cid}.{tree}.{seed}"

    def go(out):
        work = out / "work"
        work.mkdir()
        row = {"id": cid, "tree": tree, "seed": seed}
        row.update(client(out, work, envelope["prompt"], seed, 0.2, False))
        (out / "packet.json").write_text(json.dumps(envelope))
        (out / "reply.txt").write_text(row["final"])
        cmd = ["/usr/bin/python3", str(packets.ENGINE / "scripts/lcb.py"), "review", "expand"]
        cmd += ["--packet", str(out / "packet.json"), "--reply", str(out / "reply.txt")]
        p = subprocess.run(cmd, capture_output=True, text=True, cwd=packets.room(cid, tree), env=packets.ENV)
        row["expanded"] = json.loads(json.loads(p.stdout)["text"]) if p.returncode == 0 else None
        row["refused"] = None if p.returncode == 0 else (p.stderr or p.stdout)[-300:]
        return row

    if not envelope:
        return {"id": cid, "tree": tree, "seed": seed, "expanded": None, "refused": "no packet", "requests": 0}
    return once(out, go)


def plain(job):
    cid, tree, seed = job

    def go(out):
        work = out / "work"
        shutil.copytree(packets.repo(cid, tree), work, symlinks=True)
        row = {"id": cid, "tree": tree, "seed": seed, **client(out, work, PLAIN, seed, 1.0, True)}
        path = work / "FINDINGS.json"
        row["report"] = path.read_text(errors="replace")[:60000] if path.is_file() and not path.is_symlink() else None
        shutil.rmtree(work)
        return row

    return once(W / "plain" / f"{cid}.{tree}", go)


if __name__ == "__main__":
    kind, ids, workers = sys.argv[1], json.loads(Path(sys.argv[2]).read_text()), int(sys.argv[3])
    (W / "site").mkdir(exist_ok=True)
    if kind == "vote":
        run.CAP.update(requests=1, completion=2048, reply=2048, wall=180)
        jobs = [(i, t, s) for s in (20270101, 20270102) for i in ids for t in packets.TREES]
    else:
        run.CAP.update(requests=60, completion=30000, reply=4096, wall=900)
        jobs = [(i, t, 20270101) for i in ids for t in ("fault", "fixed")]
    jobs.sort(key=lambda j: hashlib.sha256(repr(j).encode()).hexdigest())
    with ThreadPoolExecutor(workers) as ex:
        for r in ex.map(vote if kind == "vote" else plain, jobs):
            keys = ("id", "tree", "seed", "requests", "completion", "wall", "exhausted", "error", "refused")
            print(json.dumps({k: r.get(k) for k in keys}), flush=True)
