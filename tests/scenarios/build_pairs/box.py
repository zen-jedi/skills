"""Shared sandbox: no network, no home, system packages hidden."""

import json
import lzma
import os
import subprocess
from pathlib import Path

W = Path(os.environ["BUILD_PAIRS_WORK"])  # repositories, run folders and the pytest packages


def tasks(number=None):
    """Registered tasks with the authors' test ids, which are kept compressed because there are thousands."""
    here = Path(__file__).parent
    ids = json.loads(lzma.decompress((here / "test_ids.json.xz").read_bytes()))
    every = json.loads((here / "tasks.json").read_text())
    return [{**t, **ids[t["id"]]} for t in every if number in (None, t["round"])]


def argv(repo, extra=(), env=()):
    base = [
        "bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/bin",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--symlink",
        "usr/sbin",
        "/sbin",
        "--tmpfs",
        "/usr/lib/python3/dist-packages",
        "--tmpfs",
        "/usr/local",
        "--tmpfs",
        "/usr/src",
        "--tmpfs",
        "/usr/share/python-wheels",
        "--ro-bind",
        "/etc/ld.so.cache",
        "/etc/ld.so.cache",
        "--ro-bind",
        "/etc/passwd",
        "/etc/passwd",
        "--ro-bind",
        "/etc/alternatives",
        "/etc/alternatives",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/tmp/home",
        "--ro-bind",
        str(W / "site"),
        "/opt/site",
        "--bind",
        str(repo),
        "/work",
        "--chdir",
        "/work",
        "--clearenv",
        "--setenv",
        "PATH",
        "/opt/bin:/usr/bin:/bin",
        "--setenv",
        "HOME",
        "/tmp/home",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--setenv",
        "PYTHONPATH",
        "/opt/site:/work:/work/src",
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "PYTHONHASHSEED",
        "0",
    ]
    for key, value in env:
        base += ["--setenv", key, value]
    return base + list(extra)


def run(repo, cmd, seconds, extra=(), env=(), stdin=None):
    full = argv(repo, extra, env) + ["--", "/usr/bin/prlimit", "--as=6000000000", "--nproc=4096", "--core=0"] + cmd
    try:
        p = subprocess.run(full, capture_output=True, text=True, timeout=seconds, input=stdin, errors="replace")
        return p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired as exc:
        return 124, str(exc.stdout or ""), "timeout"


REPORT = """
import json,sys,pytest
class P:
    def __init__(s): s.r={}
    def pytest_runtest_logreport(s,report):
        k=report.nodeid
        if report.failed: s.r[k]='failed'
        elif report.when=='call' and report.passed: s.r.setdefault(k,'passed')
    def pytest_collectreport(s,report):
        if report.failed: s.r['COLLECT:'+report.nodeid]='failed'
p=P()
code=pytest.main(['-q','-p','no:cacheprovider','-o','addopts=','-o','xfail_strict=false','--continue-on-collection-errors','-W','ignore',*sys.argv[1:]],plugins=[p])
sys.__stdout__.write('\\n@@'+json.dumps(p.r)+'\\n')
"""


def tests(repo, files, seconds=60):
    code, out, err = run(repo, ["/usr/bin/python3", "-c", REPORT, *files], seconds)
    for line in reversed(out.splitlines()):
        if line.startswith("@@"):
            return json.loads(line[2:])
    return {"HARNESS": f"{code}: {(err or out)[-300:]}"}
