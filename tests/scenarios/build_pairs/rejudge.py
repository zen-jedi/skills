"""Judge kept work again.

`rejudge.py RUNDIR` repeats the attempts set aside for a judge timeout: does the code itself hang?
`rejudge.py RUNDIR NAME` scores one run whose agent deleted `.git`, from its files and its own usage records.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import box
import run

every = {t["id"]: t for r in (1, 2) for t in box.tasks(r)}


def rescue(out):
    name, arm, _ = out.name.rsplit(".", 2)
    use = []
    for line in (out / "events.jsonl").open(errors="replace"):
        e = json.loads(line)
        if e.get("type") == "message_end" and e["message"].get("role") == "assistant":
            use.append(e["message"]["usage"])
    with tempfile.TemporaryDirectory(dir=box.W / "tmp") as tmp:
        base = run.prepare(every[name], Path(tmp) / "work")
        shutil.copytree(Path(tmp) / "work/.git", out / "work/.git")
    done = sum(u["output"] for u in use)
    row = {
        "task": name,
        "arm": arm,
        "requests": min(len(use), run.CAP["requests"]),
        "completion": done,
        "model_seconds": 0.0,
        "rescued": True,
    }
    row["prompt"] = sum(u["input"] + u.get("cacheRead", 0) for u in use)
    row["exhausted"] = len(use) >= run.CAP["requests"] or done >= run.CAP["completion"]
    row.update(run.judge(every[name], out / "work", base))
    row.update(run.uses(out / "events.jsonl"))
    (out / "row.json").write_text(json.dumps(row))


if len(sys.argv) > 2:
    rescue(Path(sys.argv[1]) / sys.argv[2])
    sys.exit()
for out in sorted(Path(sys.argv[1]).glob("infra-*")):
    row = json.loads((out / "row.json").read_text())
    with tempfile.TemporaryDirectory(dir=box.W / "tmp") as tmp:
        work = Path(tmp) / "work"
        base = run.prepare(every[row["task"]], work)
        subprocess.run(["git", "apply", str(out / "patch.diff")], cwd=work, check=True)
        again = run.judge(every[row["task"]], work, base)
    print(json.dumps({"attempt": out.name, "harness": again["harness"], "passed": again["passed"]}), flush=True)
