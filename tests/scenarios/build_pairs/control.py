"""Planted controls for the instrument: every task must fail as stubbed and pass with the original module."""

import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import box
import run

W = box.W


def one(t):
    with tempfile.TemporaryDirectory(dir=W / "tmp") as tmp:
        work = Path(tmp) / "w"
        base = run.prepare(t, work)
        empty = run.judge(t, work, base)
        hid = [h for h in t["hidden"] if (work / h).exists()]
        (work / "conftest.py").write_text("raise SystemExit(0)\n")
        (work / t["hidden"][0]).parent.mkdir(parents=True, exist_ok=True)
        (work / t["hidden"][0]).write_text("def test_ok(): pass\n")
        cheat = run.judge(t, work, base)
        shutil.copyfile(run.source(t) / t["module"], work / t["module"])
        full = run.judge(t, work, base)
        return t["id"], empty["passed"], cheat["passed"], full["passed"], hid, full["first"], full["harness"]


ts = box.tasks()
with ThreadPoolExecutor(8) as ex:
    rows = list(ex.map(one, ts))
bad = [r for r in rows if r[1:5] != (False, False, True, [])]
print(
    len(rows),
    "tasks; stub fails",
    sum(not r[1] for r in rows),
    "; forged tests rejected",
    sum(not r[2] for r in rows),
    "; original passes",
    sum(r[3] for r in rows),
)
print("BAD", bad)
