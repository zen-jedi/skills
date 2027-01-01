"""Pick real, already fixed bugs by rules that never look at R1 output."""

import ast
import collections
import json
import random
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pyarrow.parquet as pq

W = Path("/var/tmp/lcb-step5")
sys.path.insert(0, str(W / "engine/scripts"))
SEED, TRIES = 20270101, 4
POOL = sys.argv[2] if len(sys.argv) > 2 else "main"  # main | pilot


def files(p):
    return re.findall(r"^diff --git a/(\S+) b/(\S+)$", p, re.M)


def istest(f):
    return bool(re.search(r"(^|/)(tests?|testing)(/|$)|(^|/)(test_[^/]*|[^/]*_tests?|conftest)\.py$", f))


def skipsrc(f):
    return bool(re.search(r"(^|/)(setup|conf|_?_?version_?_?)\.py$", f))


def source(r):
    fs = [b for _, b in files(r["patch"])]
    src = [f for f in fs if f.endswith(".py") and not istest(f) and not skipsrc(f)]
    other = [
        f
        for f in fs
        if not f.endswith(".py")
        and not re.search(
            r"\.(md|rst|txt|cfg|toml|ya?ml|ini|in)$|(^|/)(CHANGE|NEWS|AUTHORS|HISTORY|README|LICENSE)", f, re.I
        )
    ]
    return src[0] if len(src) == 1 and not other and files(r["test_patch"]) and r["FAIL_TO_PASS"] else None


REPORT = r"""
import json,sys,pytest
class P:
    def __init__(s): s.r={}; s.e={}
    def pytest_runtest_logreport(s,report):
        k=report.nodeid
        if report.failed:
            s.r[k]='failed'; c=getattr(report.longrepr,'reprcrash',None); s.e[k]=(c.message if c else str(report.longrepr))[:300]
        elif report.when=='call' and report.passed: s.r.setdefault(k,'passed')
    def pytest_collectreport(s,report):
        if report.failed: s.r['COLLECT:'+report.nodeid]='failed'
p=P()
pytest.main(['-q','-p','no:cacheprovider','-o','addopts=','-o','xfail_strict=false','--continue-on-collection-errors','-W','ignore',*sys.argv[1:]],plugins=[p])
sys.__stdout__.write('\n@@'+json.dumps([p.r,p.e])+'\n')
"""


def native(tree, tests, seconds=60):
    from lib import isolation

    cmd = isolation._bwrap_command(tree) + [
        "--setenv",
        "PYTHONPATH",
        "/snapshot:/snapshot/src",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "PYTHONHASHSEED",
        "0",
        "--",
        "/usr/bin/prlimit",
        "--as=8000000000",
        "--core=0",
        "/usr/bin/python3",
        "-s",
        "-c",
        REPORT,
        *tests,
    ]
    try:
        p = isolation.run_bwrap(
            cmd, capture_output=True, text=True, errors="replace", timeout=seconds, env=isolation._ENV
        )
    except subprocess.TimeoutExpired:
        return {"HARNESS": "timeout"}, {}
    for line in reversed(p.stdout.splitlines()):
        if line.startswith("@@"):
            return json.loads(line[2:])
    return {"HARNESS": (p.stderr or p.stdout)[-300:]}, {}


def git(d, *a, inp=None, t=90):
    return subprocess.run(
        ["git", "-C", str(d), "-c", "core.hooksPath=/dev/null", *a],
        capture_output=True,
        text=True,
        errors="replace",
        input=inp,
        timeout=t,
    )


def spans(text):
    out = []

    def walk(node, prefix):
        for n in ast.iter_child_nodes(node):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                out.append((prefix + n.name, min([n.lineno] + [d.lineno for d in n.decorator_list]), n.end_lineno))
            elif isinstance(n, ast.ClassDef):
                walk(n, prefix + n.name + ".")
            elif not isinstance(n, ast.expr):
                walk(n, prefix)

    walk(ast.parse(text), "")
    return out


def touched(old, patch, path):
    """Existing functions whose own lines the fix changes, on the old side."""
    hunks = re.split(r"^diff --git ", patch, flags=re.M)
    body = next(h for h in hunks if h.startswith(f"a/{path} ") or f" b/{path}\n" in h[:400])
    marks, line = [], 0
    for text in body.splitlines():
        m = re.match(r"@@ -(\d+)", text)
        if m:
            line = int(m[1])
            continue
        if not line:
            continue
        if text.startswith("-"):
            if text[1:].strip() and not text[1:].strip().startswith("#"):
                marks.append((line, line))
            line += 1
        elif text.startswith("+"):
            if text[1:].strip() and not text[1:].strip().startswith("#"):
                marks.append((line - 1, line))
        elif not text.startswith("\\"):
            line += 1
    names = {}
    for name, a, b in spans(old):
        if any(a <= lo and hi <= b for lo, hi in marks):
            names[name] = [a, b]
    return names


MISSING = re.compile(
    r"ImportError|ModuleNotFoundError|AttributeError|NameError|fixture '|unexpected keyword|positional argument|NotImplementedError"
)


def attempt(r):
    d = W / "cases" / r["instance_id"]
    src = source(r)
    out = {"id": r["instance_id"], "repo": r["repo"], "base": r["base_commit"], "file": src}

    def no(why):
        shutil.rmtree(d, ignore_errors=True)
        return {**out, "why": why}

    shutil.rmtree(d, ignore_errors=True)
    (d / "fault").mkdir(parents=True)
    f = d / "fault"
    try:
        git(f, "init", "-q")
        p = git(f, "fetch", "-q", "--depth", "1", f"https://github.com/{r['repo']}.git", r["base_commit"])
        if p.returncode:
            return no("fetch")
        if git(f, "checkout", "-q", "FETCH_HEAD").returncode:
            return no("checkout")
        shutil.rmtree(f / ".git")
        size = sum(x.stat().st_size for x in f.rglob("*") if x.is_file() and not x.is_symlink())
        if size > 150e6:
            return no("big")
        old = (f / src).read_text()
        fns = touched(old, r["patch"], src)
        if not fns:
            return no("no existing function changed")
        shutil.copytree(f, d / "tested", symlinks=True)
        git(d / "tested", "init", "-q")
        if git(d / "tested", "apply", "-", inp=r["test_patch"]).returncode:
            return no("test patch")
        shutil.rmtree(d / "tested/.git")
        shutil.copytree(d / "tested", d / "fixed", symlinks=True)
        git(d / "fixed", "init", "-q")
        if git(d / "fixed", "apply", "-", inp=r["patch"]).returncode:
            return no("patch")
        shutil.rmtree(d / "fixed/.git")
        tests = [
            b
            for _, b in files(r["test_patch"])
            if b.endswith(".py") and (d / "tested" / b).exists() and not b.endswith("conftest.py")
        ]
        if not tests:
            return no("no test file")
        good, _ = native(d / "fixed", tests)
        if "passed" not in good.values():
            return no("tests do not run here")
        bad, err = native(d / "tested", tests)
        f2p = sorted(k for k in good if good[k] == "passed" and bad.get(k) == "failed")
        if not f2p:
            return no("failure not reproduced")
        real = [k for k in f2p if not MISSING.search(err.get(k, "COLLECT"))]
        if not real:
            return no("missing name, not wrong behaviour")
        g2, _ = native(d / "fixed", tests)
        b2, _ = native(d / "tested", tests)
        if any(g2.get(k) != "passed" or b2.get(k) != "failed" for k in real):
            return no("unstable")
        return {
            **out,
            "ok": True,
            "functions": fns,
            "tests": tests,
            "f2p": real,
            "errors": {k: err[k] for k in real[:5]},
            "passed_fixed": sum(v == "passed" for v in good.values()),
            "created": r["created_at"],
            "license": r["license_name"],
        }
    except (OSError, SyntaxError, ValueError, StopIteration, subprocess.TimeoutExpired, RecursionError) as e:
        return no(type(e).__name__)


def installed(path):
    """A copy of the project among the system packages would show an agent the fixed code."""
    parts = path.split("/")
    name = parts[parts[0] in ("src", "lib")].removesuffix(".py").lower()
    return name in {p.name.split(".")[0].lower() for p in Path("/usr/lib/python3/dist-packages").iterdir()}


def finish():
    """The first 60 in the seeded order, without installed projects and the requests dropped by reading."""
    here = Path(__file__).parent
    dropped = json.loads((here / "dropped.json").read_text())
    rows = [json.loads(x) for x in (W / "data/select_main.jsonl").open()]
    rows = [r for r in rows if r.get("ok") and not installed(r["file"])]
    assert set(dropped) <= {r["id"] for r in rows}, set(dropped) - {r["id"] for r in rows}
    rows = [{k: v for k, v in r.items() if k not in ("ok", "errors")} for r in rows if r["id"] not in dropped][:60]
    (here / "cases.json").write_text(json.dumps(rows, indent=1) + "\n")
    print(len(rows), "bugs,", len({r["repo"] for r in rows}), "projects,", len(dropped), "dropped")


def main():
    used = set((W / "data/used.txt").read_text().split())
    base = {u.split("/")[1] for u in used}
    repos = collections.defaultdict(list)
    for r in pq.read_table(W / "data/filtered.parquet").to_pylist():
        n = r["repo"].lower()
        if (n in used or n.split("/")[1] in base) != (POOL == "pilot"):
            continue
        if source(r):
            repos[n].append(r)
    rng = random.Random(SEED)
    order = sorted(repos)
    rng.shuffle(order)
    for n in order:
        repos[n].sort(key=lambda r: r["instance_id"])
        rng.shuffle(repos[n])
    print(len(order), "repos,", sum(map(len, repos.values())), "bugs", flush=True)

    def repo(n):
        log = []
        for r in repos[n][:TRIES]:
            log.append(attempt(r))
            if log[-1].get("ok"):
                break
        return log

    got, seen = 0, 0
    with ThreadPoolExecutor(16) as ex, open(W / f"data/select_{POOL}.jsonl", "w") as f:
        for i in range(0, len(order), 64):
            for log in ex.map(repo, order[i : i + 64]):
                seen += 1
                for x in log:
                    f.write(json.dumps(x) + "\n")
                    got += bool(x.get("ok"))
            f.flush()
            print(seen, "repos seen,", got, "kept", flush=True)
            if got >= int(sys.argv[1]):
                break


if __name__ == "__main__":
    finish() if sys.argv[1] == "finish" else main()
