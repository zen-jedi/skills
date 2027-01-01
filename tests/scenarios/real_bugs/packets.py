"""Frozen R1 on one-commit repositories: build packets, then one vote per packet."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

W = Path("/var/tmp/lcb-step5")
ENGINE = W / "engine"
LOAD = 48
SHA = "832dfb13b2326078129be41564d3be408ae9bf41"
TREES = ("fault", "tested", "fixed")
BUDGET, TIMEOUT = "16", "60"
ENV = {"PATH": "/usr/bin:/bin", "HOME": str(W / "home"), "LC_ALL": "C.UTF-8", "TMPDIR": str(W / "tmp")}


def room(cid, tree):
    return W / "rooms" / hashlib.sha256(f"s5/{cid}/{tree}".encode()).hexdigest()[:12]


def repo(cid, tree):
    dst = room(cid, tree)
    if (dst / ".git/HEAD").exists():
        return dst
    shutil.rmtree(dst, ignore_errors=True)
    shutil.copytree(
        W / "cases" / cid / tree,
        dst,
        symlinks=True,
        ignore=shutil.ignore_patterns(".git", ".lcb", "AGENTS.md", "CLAUDE.md", ".claude", ".agents", "__pycache__"),
    )
    for a in (
        ["init", "-q", "-b", "main"],
        ["add", "-A", "-f"],
        ["-c", "user.name=dev", "-c", "user.email=dev@example.invalid", "commit", "-q", "--allow-empty", "-m", "Start"],
    ):
        subprocess.run(
            ["git", "-C", str(dst), "-c", "core.hooksPath=/dev/null", "-c", "core.autocrlf=false", *a],
            check=True,
            capture_output=True,
            env=ENV,
        )
    return dst


def packet(cid, tree):
    out = W / "packets" / f"{cid}.{tree}.json"
    if out.exists():
        return json.loads(out.read_text())
    while os.getloadavg()[0] >= LOAD:
        time.sleep(5)
    t = time.monotonic()
    code, text, err = None, "", ""
    try:
        r = repo(cid, tree)
        p = subprocess.run(
            [
                "/usr/bin/python3",
                str(ENGINE / "scripts/lcb.py"),
                "--repo",
                str(r),
                "review",
                "packet",
                "--ref",
                "HEAD",
                "--ballot-version",
                "6",
                "--budget",
                BUDGET,
                "--timeout",
                TIMEOUT,
            ],
            capture_output=True,
            text=True,
            timeout=3600,
            env=ENV,
            cwd=r,
        )
        code, text, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        err = "harness timeout"
    try:
        env = json.loads(text) if code == 0 else None
    except ValueError:
        env = None
    row = {
        "id": cid,
        "tree": tree,
        "code": code,
        "seconds": round(time.monotonic() - t, 1),
        "envelope": env,
        "error": None if env else (err or text)[-500:],
    }
    out.parent.mkdir(exist_ok=True)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(row))
    tmp.replace(out)
    return row


def brief(x):
    e = x["envelope"] or {"packet": {}, "prompt": ""}
    p = e["packet"]
    return (
        x["id"],
        x["tree"],
        x["code"],
        x["seconds"],
        "options",
        len(p.get("options", [])),
        "defects",
        sum(o.get("status") == "defect" for o in p.get("options", [])),
        "relations",
        len(p.get("relations", [])),
        "chars",
        len(e["prompt"]),
        x["error"],
    )


if __name__ == "__main__":
    assert (
        subprocess.run(["git", "-C", str(ENGINE), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        == SHA
    )
    (W / "home").mkdir(exist_ok=True)
    ids = json.loads(Path(sys.argv[1]).read_text())
    with ThreadPoolExecutor(int(sys.argv[2])) as ex:
        for x in ex.map(
            lambda j: packet(*j),
            [(i, t) for i in ids for t in (sys.argv[3].split(",") if len(sys.argv) > 3 else TREES)],
        ):
            print(*brief(x), flush=True)
